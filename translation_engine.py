from typing import Dict, List, Optional, Any, Union, Tuple
import json
import sqlite3
import math
import os
import random
import time
import re
import uuid
from database import DEFAULT_CATEGORIES
from modules import apply_system_prompt, apply_source_module
from prompt_contract import (
    DYNAMIC_SECTION_BOUNDARY,
    genre_example, response_contract_section, strip_legacy_contract,
)
from providers.base import (
    ClassifiedProviderError,
    CLISetupError,
    OverloadedError,
    looks_overloaded,
    SessionLimitError,
    looks_session_limited,
    limit_kind,
    parse_session_reset_seconds,
)


# The genders an entity may carry, mirroring EntitiesRepo.VALID_GENDERS. Kept
# here as a literal rather than imported so the engine's validation does not
# depend on a database module (it is exercised with entity_manager=None).
GENDER_VALUES = frozenset({"male", "female", "neutral"})


def usage_extras(usage):
    """log_api_call's cache/thinking columns from a provider usage dict.

    Providers name these differently; a key the provider did not report stays
    None so the log can tell "not reported" from zero."""
    usage = usage if isinstance(usage, dict) else {}

    def pick(*keys):
        for key in keys:
            value = usage.get(key)
            if value is not None:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return None
        return None

    return {
        "cached_tokens": pick("cached_tokens", "cache_read_input_tokens"),
        "cache_creation_tokens": pick("cache_creation_input_tokens"),
        "thinking_tokens": pick("thinking_tokens"),
    }


class TranslationCancelled(Exception):
    """Raised when the user cancels an in-flight translation.

    Distinct from connection/parse errors so the per-chunk retry loops do NOT
    swallow it and "transparently retry" — a cancel must propagate straight out
    of translate_chapter rather than being treated as a transient failure.
    """
    pass


class TranslationEngine:
    """Core class for handling text translation logic"""

    def __init__(self, config: 'TranslationConfig', logger: 'Logger', entity_manager: 'DatabaseManager'):
        self.config = config
        self.logger = logger
        self.entity_manager = entity_manager

    @staticmethod
    def _check_cancel(should_cancel):
        """Raise TranslationCancelled if the caller-supplied predicate fires.

        `should_cancel` is an optional zero-arg callable (None disables it).
        Called at every cooperative cancellation point in translate_chapter."""
        if should_cancel is not None:
            try:
                cancelled = should_cancel()
            except Exception:
                cancelled = False
            if cancelled:
                raise TranslationCancelled()

    def _interruptible_sleep(self, seconds, should_cancel=None):
        """Sleep up to `seconds`, but wake early (raising TranslationCancelled)
        if a cancel is requested. Polls once per second so a long overload /
        session-limit wait doesn't keep a cancelled job parked for minutes."""
        if should_cancel is None:
            time.sleep(seconds)
            return
        remaining = max(0, int(seconds))
        for _ in range(remaining):
            self._check_cancel(should_cancel)
            time.sleep(1)
        # Sleep any sub-second remainder.
        frac = seconds - int(seconds)
        if frac > 0:
            time.sleep(frac)
        self._check_cancel(should_cancel)

    def _overload_retry_wait_seconds(self) -> int:
        """Seconds to wait before retrying after a 529 "Overloaded" response.

        Configurable via the OVERLOAD_RETRY_WAIT_SECONDS setting/env var
        (default 300). settings_store mirrors the setting into os.environ.

        Jittered by ±10%: several books can be translating against the same
        provider, and a 529 parks all of them at once. Without jitter they
        would wake together and re-stampede the API that just shed load.
        """
        raw = os.getenv("OVERLOAD_RETRY_WAIT_SECONDS", "300")
        try:
            base = max(1, int(raw))
        except (TypeError, ValueError):
            base = 300
        return max(1, int(base * random.uniform(0.9, 1.1)))

    def _sleep_for_overload(self, reason, progress_callback=None, chunk_index=None, should_cancel=None):
        """Wait the configured interval after a 529, then return so the caller
        can retry. Overload waits are intentionally not bounded by the normal
        per-chunk retry budget — the service is saturated, not broken."""
        wait = self._overload_retry_wait_seconds()
        where = f" on chunk {chunk_index}" if chunk_index else ""
        print(f"\n⏳ API overloaded (529){where}. Waiting {wait}s before retrying...")
        self.logger.warning(
            f"API overloaded (529){where}: {str(reason)[:200]}. Waiting {wait}s before retry."
        )
        if progress_callback:
            try:
                progress_callback({
                    "phase": "overloaded",
                    "wait_seconds": wait,
                    "chunk": chunk_index,
                })
            except Exception:
                pass
        self._interruptible_sleep(wait, should_cancel)

    # Account and weekly quotas can take days to reset.
    LONG_LIMIT_RETRY_WAIT_SECONDS = 30 * 60

    def _sleep_for_session_limit(self, reason, progress_callback=None, chunk_index=None, should_cancel=None):
        """Pause the queue until just past the usage-limit reset time named in
        `reason` (Claude Code or Codex CLI), then return so the caller can
        retry the chunk.

        Handles both kinds of notice — the session limit ("resets 10:40pm
        (UTC)") and the weekly limit, whose reset may name a calendar date
        ("resets Aug 21 2pm (UTC)") when it's more than a day out.

        Like the overload wait, this is intentionally not bounded by the
        per-chunk retry budget — usage is throttled, not broken, and the
        chapter resumes from the same chunk once it resets. If the reset time
        can't be parsed we fall back to a fixed interval and loop again,
        re-reading the (still-current) limit notice next time."""
        kind = None
        if isinstance(reason, SessionLimitError):
            reason, kind = reason.reset_text, reason.kind
        kind = limit_kind(reason) or kind or "session"
        wait = parse_session_reset_seconds(str(reason))
        if wait is None:
            wait = (self.LONG_LIMIT_RETRY_WAIT_SECONDS if kind in ("weekly", "account")
                    else self._overload_retry_wait_seconds())
            detail = "reset time unparseable, using fallback interval"
        else:
            detail = "until 1 min past reset"
        where = f" on chunk {chunk_index}" if chunk_index else ""
        mins = max(1, round(wait / 60))
        print(
            f"\n⏸️  {kind.capitalize()} limit hit{where}. "
            f"Pausing ~{mins} min ({detail}) before resuming..."
        )
        self.logger.warning(
            f"{kind.capitalize()} limit hit{where}: {str(reason)[:200]}. "
            f"Pausing {wait}s before retry."
        )
        if progress_callback:
            try:
                progress_callback({
                    "phase": "session_limit",
                    "limit": kind,
                    "wait_seconds": wait,
                    "resume_at": time.time() + wait,
                    "chunk": chunk_index,
                    "reset_text": str(reason)[:200],
                })
            except Exception:
                pass
        self._interruptible_sleep(wait, should_cancel)

    def _chat_completion_overload_aware(self, provider, progress_callback=None, should_cancel=None, **kwargs):
        """Non-streaming provider.chat_completion that transparently waits and
        retries on a 529 "Overloaded" (whether raised as OverloadedError or
        returned as plain-text content). Genuine errors propagate to the
        caller's normal retry handling. Returns the provider response dict."""
        while True:
            self._check_cancel(should_cancel)
            try:
                response = provider.chat_completion(**kwargs)
            except TranslationCancelled:
                raise
            except SessionLimitError as e:
                self._sleep_for_session_limit(e, progress_callback, should_cancel=should_cancel)
                continue
            except OverloadedError as e:
                self._sleep_for_overload(e, progress_callback, should_cancel=should_cancel)
                continue
            except Exception as e:
                if isinstance(e, ClassifiedProviderError):
                    raise
                if looks_session_limited(str(e), strict=False):
                    self._sleep_for_session_limit(e, progress_callback, should_cancel=should_cancel)
                    continue
                if looks_overloaded(str(e), strict=False):
                    self._sleep_for_overload(e, progress_callback, should_cancel=should_cancel)
                    continue
                raise
            try:
                content = provider.get_response_content(response)
            except Exception:
                content = ""
            if looks_session_limited(content):
                self._sleep_for_session_limit(content, progress_callback, should_cancel=should_cancel)
                continue
            if looks_overloaded(content):
                self._sleep_for_overload("529 Overloaded", progress_callback, should_cancel=should_cancel)
                continue
            return response
    
    def find_substring_with_context(self, text_array, substring, padding=20):
        """
        Search for a substring in a joined string (converted from a list of strings)
        and return padding[20] characters before and after the match.
        
        Parameters:
            text_array (list of str or str): The array of strings or string representing the text.
            substring (str): The substring to search for.
            padding (int) [optional]: the number of characters before and after to include
        
        Returns:
            str: The context of the match (padding characters before, the match, padding characters after) 
                 or None if no match is found.
        """
        if isinstance(text_array, list):
            # Join the array of strings into a single string with spaces separating lines
            full_text = ' '.join(text_array)
        elif isinstance(text_array, str):
            full_text = text_array
        
        # Find the index of the substring in the full text
        match_index = full_text.find(substring)
        if match_index != -1:
            start_index = max(0, match_index - padding)
            end_index = min(len(full_text), match_index + len(substring) + padding)
            return full_text[start_index:end_index]
        return None
    
    def split_by_n(self, sequence, n):
        """
        Generator that splits a list (sequence) into n (approximately) equal chunks.
        e.g., [1,2,3,4,5,6,7,8,9],3 => [[1,2,3], [4,5,6], [7,8,9]]
        
        Safely handles cases where n is 0 or sequence is empty.
        """
        if not sequence:
            # Return the empty sequence as a single chunk
            yield sequence
            return
        
        # Always return at least one chunk
        n = max(1, n)
        n = min(n, len(sequence))
        
        chunk_size, remainder = divmod(len(sequence), n)
        
        # Debug info
        self.logger.debug(f"Splitting sequence of length {len(sequence)} into {n} chunks")
        self.logger.debug(f"Chunk size: {chunk_size}, remainder: {remainder}")
        
        for i in range(n):
            start_idx = i * chunk_size + min(i, remainder)
            end_idx = (i + 1) * chunk_size + min(i + 1, remainder)
            
            self.logger.debug(f"Chunk {i+1}: indices {start_idx} to {end_idx}")
            yield sequence[start_idx:end_idx]
    
    def _parse_template_from_prompt(self, prompt_text):
        """
        Extract and parse the JSON response template from between the ++++ markers
        in a system prompt.

        Returns:
            dict or None: The parsed template JSON, or None if not found/invalid
        """
        pattern = re.compile(
            r'\+\+\+\+ Response Template Example\n(.*?)\+\+\+\+ Response Template End',
            re.DOTALL,
        )
        match = pattern.search(prompt_text)
        if not match:
            return None
        try:
            return json.loads(match.group(1).strip())
        except json.JSONDecodeError as e:
            self.logger.warning(f"Failed to parse response template JSON from prompt: {e}")
            return None

    def _build_response_template(self, categories, entities, chapter_number=3, base_template=None, source_language='zh', mode='full', gendered_categories=None, note_updates_enabled=False, footnote_candidates_enabled=False):
        """
        Build the response template JSON dynamically from the book's active
        categories, using real entities as examples where available.

        If base_template is provided (parsed from the system prompt), its non-entity
        fields (title, content, summary) are preserved so genre-specific prompts
        keep their flavour.

        Args:
            categories: list of category names for this book
            entities: dict {category: {chinese_key: {translation, ...}, ...}}
            chapter_number: chapter number to use in the example (default 3)
            base_template: dict parsed from the prompt's response template (optional)
            source_language: source language code for placeholder entity keys
            mode: 'full' (default — title/content/entities), 'entity_only' (entities only),
                  'translate_only' (title/content but no entities)
            note_updates_enabled: include the optional note_updates example (the channel
                  the model uses to revise notes on entities it already knows)
            footnote_candidates_enabled: include the optional footnote_candidates example
                  (the channel a book scanning inline uses to return referents worth a
                  translator's footnote)
        Returns:
            str: A compact JSON string suitable for the response template
        """
        ch = chapter_number if isinstance(chapter_number, int) and chapter_number > 0 else 3
        gendered = set(gendered_categories) if gendered_categories else set()

        # Determine which fields the base template's entity entries carry (e.g. gender on characters)
        base_entity_fields = {}
        if base_template and "entities" in base_template:
            for cat, cat_dict in base_template["entities"].items():
                if cat_dict:
                    first_entry = next(iter(cat_dict.values()))
                    base_entity_fields[cat] = set(first_entry.keys()) - {"translation", "last_chapter"}

        # Build the entities example section
        entities_example = {}
        for cat in categories:
            cat_entities = entities.get(cat, {})
            # Pick up to 2 real entities as examples
            sample_keys = list(cat_entities.keys())[:2]
            cat_example = {}
            for key in sample_keys:
                entry = cat_entities[key]
                example_entry = {
                    "translation": entry.get("translation", "Example Translation"),
                }
                # Carry over extra fields from the base template (e.g. gender for characters).
                # A category is gender-tracked if the book says so (gendered set), if the
                # base template already carries gender, or — when no book context was passed —
                # the legacy "characters" default.
                extra_fields = base_entity_fields.get(cat, set())
                if "gender" in extra_fields or cat in gendered or (gendered_categories is None and cat == "characters"):
                    example_entry["gender"] = entry.get("gender", "male")
                for field in extra_fields - {"gender"}:
                    if field in entry:
                        example_entry[field] = entry[field]
                cat_example[key] = example_entry

            # If no real entities, fall back to the base template's examples or a placeholder
            if not cat_example:
                if base_template and "entities" in base_template and cat in base_template["entities"]:
                    # Re-use the original prompt's example entities for this category
                    for orig_key, orig_val in base_template["entities"][cat].items():
                        patched = dict(orig_val)
                        patched.pop("last_chapter", None)   # code-stamped, never asked for
                        cat_example[orig_key] = patched
                else:
                    # Generate a placeholder keyed in the source language
                    placeholder_key = self._placeholder_entity_key(cat, source_language)
                    singular = cat[:-1] if cat.endswith('s') and not cat.endswith('ss') else cat
                    if singular.endswith('ie'):
                        singular = singular[:-2] + 'y'
                    placeholder = {"translation": f"Example {singular.title()}"}
                    if "gender" in base_entity_fields.get(cat, set()) or cat in gendered or (gendered_categories is None and cat == "characters"):
                        placeholder["gender"] = "male"
                    cat_example[placeholder_key] = placeholder

            entities_example[cat] = cat_example

        # Optional note_updates channel — shown as an example so the model knows
        # the shape, with the "rare, omit when empty" rule carried in the prompt
        # text. Keyed with a real entity that already has a note when one is
        # available, so the example is concrete.
        note_updates_example = None
        if note_updates_enabled and mode != 'translate_only':
            # Prefer a gender-tracked entity that already carries a note, so the
            # one worked entry can show both halves of the channel at once.
            # Resolve the gender-tracked set the same way the entity entries do,
            # so a contextless call still renders the legacy "characters" default.
            gendered_example = set(self._resolved_gendered(list(categories), gendered_categories))
            sample_key = sample_cat = None
            for want_gendered in (True, False):
                for cat in categories:
                    if want_gendered and cat not in gendered_example:
                        continue
                    for key, entry in (entities.get(cat) or {}).items():
                        if isinstance(entry, dict) and entry.get("note"):
                            sample_key, sample_cat = key, cat
                            break
                    if sample_key:
                        break
                if sample_key:
                    break
            if sample_key is None:
                sample_cat = next((c for c in categories if c in gendered_example),
                                  categories[0] if categories else "characters")
                sample_key = self._placeholder_entity_key(sample_cat, source_language)
            example_entry = {
                "note": "Replacement note, carrying forward everything still true.",
            }
            # The gender field only exists for a category the book tracks it on.
            # Ordered between note and reason, the way the prompt describes them.
            if sample_cat in gendered_example:
                example_entry["gender"] = "female"
            example_entry["reason"] = (
                "What this chapter established that the old record got wrong.")
            note_updates_example = {sample_key: example_entry}

        # Build the final template, preserving non-entity fields from the base if available.
        # Place optional top-level channels (note_updates, footnote_candidates)
        # BEFORE "entities" rather than after it: "entities" is deeply nested
        # across 7-9 categories, and when those siblings followed it models
        # frequently forgot to close "entities" first — nesting them inside
        # "entities" and omitting the root closing brace.
        if mode == 'entity_only':
            template = {}
        elif base_template:
            template = {
                "title": base_template.get("title", f"Chapter {ch} - The Great Apocalyptic Battle"),
                "chapter": ch,
                "summary": base_template.get("summary", "A concise summary of no more than 75 words."),
                "content": base_template.get("content", []),
            }
        else:
            template = {
                "title": f"Chapter {ch} - The Great Apocalyptic Battle",
                "chapter": ch,
                "summary": "A concise summary of no more than 75 words.",
                "content": [
                    "The warriors gathered at the base of the mountain, their weapons gleaming under the pale moonlight.",
                    "",
                    "\"We have no choice,\" Lin Feng said, gripping the hilt of his sword. \"If we don't act now, the Scarlet Flame Sect will destroy everything.\"",
                    "",
                    "A cold wind swept across the battlefield as the first clash of steel echoed through the valley."
                ],
            }

        if note_updates_example is not None:
            template["note_updates"] = note_updates_example

        # Optional footnote_candidates channel (scan_mode "translation"). Shown
        # as one worked element; the rules that govern it are the FOOTNOTE
        # CANDIDATES section, which is the book's own scan prompt. term_en is
        # the literal anchor: candidates are auto-placed on it (see
        # footnote_scan_core.apply_inline_candidates), so the example says so.
        if footnote_candidates_enabled and mode != 'translate_only':
            template["footnote_candidates"] = [{
                "term_zh": self._placeholder_entity_key("references", source_language),
                "term_en": "The exact words your translation uses for it",
                "body": "English Name (中文): one or two sentences saying what "
                        "the referent points at.",
                "sentence": "The source sentence containing it, copied verbatim.",
            }]

        if mode != 'translate_only':
            template["entities"] = entities_example

        return json.dumps(template, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _entity_response_format(mode=None, categories=None, gendered_categories=None, note_updates=False, footnote_candidates=False):
        """Build the OpenAI-style response_format dict, carrying the book's entity
        categories and which of them are gender-tracked so structured-output
        providers (Gemini) can build a matching schema. Non-Gemini providers
        ignore the extra keys."""
        rf = {"type": "json_object"}
        if mode:
            rf["mode"] = mode
        if categories is not None:
            rf["categories"] = categories
        if gendered_categories is not None:
            rf["gendered_categories"] = gendered_categories
        if note_updates:
            rf["note_updates"] = True
        if footnote_candidates:
            rf["footnote_candidates"] = True
        return rf

    @staticmethod
    def _gender_update_section(gendered_categories):
        """The GENDER paragraph appended to ENTITY NOTES, or "".

        Gender rides the same note_updates entry rather than a channel of its
        own: the two travel together (a reveal that fixes a pronoun usually
        rewrites the note as well), and one channel means one cap, one review
        section and one block of prompt. Empty for a book whose categories track
        no gender — there is nothing for the model to correct.
        """
        gendered = [c for c in (gendered_categories or []) if c]
        if not gendered:
            return ""
        which = ", ".join(f'"{c}"' for c in gendered)
        return (
            "\nCORRECTING GENDER: the same entry also carries the entity's gender. For an entity "
            f"in {which}, add a \"gender\" field (\"male\", \"female\" or \"neutral\") when the "
            "gender recorded in the PRE-TRANSLATED ENTITIES block is wrong:\n"
            "\"note_updates\": {\"<untranslated entity>\": {\"gender\": \"female\", \"reason\": "
            "\"why it was wrong\"}}\n"
            "- \"note\" and \"gender\" are independent — send either one alone, or both in the same "
            "entry.\n"
            "- Source-language pronouns are often absent or ambiguous, so an early chapter's guess "
            "can be wrong, and every later chapter is translated against it. Correct it the chapter "
            "the text settles it.\n"
            "- Only correct a gender the text has actually established. A character nobody has "
            "gendered yet is left alone.\n"
            "- If the character genuinely changes gender in the story, set the gender to what is "
            "true from here on and record the change in the note (what they were before, and what "
            "happened) — the gender field itself keeps no history.\n"
        )

    @staticmethod
    def _resolved_gendered(categories, gendered_categories):
        """Which of this book's categories are gender-tracked.

        ``None`` means no book context was passed, which historically meant the
        legacy "characters only" default — kept so a contextless call renders the
        same gender rule the prompt corpus used to state. Mirrors the same
        condition in _build_response_template.
        """
        if gendered_categories is None:
            return ["characters"] if "characters" in (categories or []) else []
        return [c for c in gendered_categories if c]

    @staticmethod
    def _placeholder_entity_key(category, source_language='zh'):
        """Return a placeholder entity key in the appropriate source language."""
        placeholders = {
            'zh': f"示例{category}",
            'ja': f"例{category}",
            'ko': f"예시{category}",
        }
        return placeholders.get(source_language, f"示例{category}")

    def load_default_prompt(self):
        """The raw default prompt file, placeholders and // comments intact.

        This is the editable template, not a prompt: ``generate_system_prompt``
        fills its placeholders and appends the code-owned sections. The prompt
        editor seeds from this, so a book's stored template never bakes those in.
        """
        # prompts/ first, then the legacy location
        prompt_file_path = os.path.join(self.config.script_dir, "prompts", "chinese_xianxia.txt")
        if not os.path.exists(prompt_file_path):
            prompt_file_path = os.path.join(self.config.script_dir, "system_prompt.txt")

        try:
            if os.path.exists(prompt_file_path):
                with open(prompt_file_path, 'r', encoding='utf-8') as file:
                    prompt = file.read()
                self.logger.info(f"Loaded system prompt from {prompt_file_path}")
                return prompt
            self.logger.error(f"No system prompt found at {prompt_file_path}. Place a prompt file in prompts/ or create a book with a genre preset.")
            raise FileNotFoundError(f"System prompt not found: {prompt_file_path}")
        except FileNotFoundError:
            raise
        except Exception as e:
            self.logger.error(f"Error loading system prompt from file: {e}")
            raise

    @staticmethod
    def _serialize_pre_translated_entities(end_entities):
        """Compact JSON for PRE-TRANSLATED ENTITIES, omitting empty buckets.

        4-space indentation added ~30-33% pure whitespace overhead (up to 88k
        chars on a single chapter of a long book). Compact JSON with empty
        categories and empty exact/similar buckets stripped conveys identical
        information at a fraction of the token cost.
        """
        compact = {}
        for category, buckets in (end_entities or {}).items():
            if not isinstance(buckets, dict):
                continue
            if "exact" in buckets or "similar" in buckets:
                sub = {}
                if buckets.get("exact"):
                    sub["exact"] = buckets["exact"]
                if buckets.get("similar"):
                    sub["similar"] = buckets["similar"]
                if sub:
                    compact[category] = sub
            elif buckets:
                compact[category] = buckets
        return json.dumps(compact, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _split_footnote_covered(footnote_section):
        """Split the per-chapter ALREADY FOOTNOTED block out of footnote_section.

        Keeping the static FOOTNOTE CANDIDATES rules + OUTPUT_INLINE together
        in the prompt prefix and moving only the per-chapter ALREADY FOOTNOTED
        list to the dynamic suffix preserves prefix prompt caching across
        chapters.
        """
        if not footnote_section or "ALREADY FOOTNOTED in this book" not in footnote_section:
            return footnote_section, ""
        m = re.search(
            r"\n\n(ALREADY FOOTNOTED in this book[^\n]*\n.*?)(?=\n\nOUTPUT:|\Z)",
            footnote_section,
            re.S,
        )
        if not m:
            return footnote_section, ""
        covered = m.group(1).strip()
        static = (footnote_section[:m.start()] + footnote_section[m.end():]).strip()
        return static, covered

    RECENT_SUMMARY_LIMIT = 3
    RECENT_SUMMARY_MAX_CHARS = 600

    def _recent_chapter_summaries(self, book_id, chapter_number, limit=None):
        """Fetch up to ``limit`` recent prior-chapter summaries for continuity.

        Returns an empty list when book_id or chapter_number is missing/<=1 or
        when entity_manager does not implement get_recent_chapter_summaries.
        """
        if (not book_id or isinstance(chapter_number, bool)
                or not isinstance(chapter_number, int) or chapter_number <= 1):
            return []
        getter = getattr(self.entity_manager, "get_recent_chapter_summaries", None)
        if not callable(getter):
            return []
        try:
            rows = getter(book_id, chapter_number,
                          limit=limit or self.RECENT_SUMMARY_LIMIT) or []
        except Exception as e:
            self.logger.warning(f"Failed to load recent chapter summaries: {e}")
            return []
        cleaned = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            summary = " ".join(str(row.get("summary") or "").split())
            if not summary:
                continue
            if len(summary) > self.RECENT_SUMMARY_MAX_CHARS:
                summary = summary[:self.RECENT_SUMMARY_MAX_CHARS - 1].rstrip() + "…"
            cleaned.append({
                "chapter": row.get("chapter"),
                "title": (row.get("title") or "").strip(),
                "summary": summary,
            })
        return cleaned

    def generate_system_prompt(self, pretext, entities, do_count=True, book_prompt_template=None, provider=None, chapter_number=None, source_language='zh', retranslation_reason=None, mode='full', chapter_title=None, gendered_categories=None, book=None, chunk_index=None, total_chunks=None, previous_summary=None, footnote_section=None, chapter_instructions=None, recent_summaries=None, omit_similar=False):
        """
        Generate the system (instruction) prompt for translation, incorporating any discovered entities.

        Args:
            provider: The model provider instance (used to detect Gemini and remove schema)
            chapter_number: Known chapter number to inject into the prompt template
            source_language: Source language code for the book (default: zh)
            retranslation_reason: Optional free-text reason for retranslating this chapter,
                appended as an extra section at the end of the prompt.
            chapter_instructions: Optional free-text instructions a human attached to
                this one queued chapter (queue.chapter_instructions) — e.g. how to
                handle a passage models refuse. Appended last, after the
                retranslation note, as the highest-priority section.
            mode: 'full' (default — translate + extract entities),
                  'entity_only' (pass-1 of two-pass — identify entities, no prose),
                  'translate_only' (pass-2 of two-pass — translate prose, no entity output).
            chunk_index: 1-based index of the chunk currently being translated (when the
                chapter was split across multiple chunks). None/1 with total_chunks<=1 means
                the chapter fits in a single pass and no chunk framing is added.
            total_chunks: Total number of chunks the chapter was split into.
            previous_summary: Running summary of all previously-translated chunks of this
                same chapter, injected for continuity when chunk_index > 1.
            footnote_section: Pre-rendered FOOTNOTE CANDIDATES block for books that
                collect footnote candidates during translation (scan_mode
                "translation"). Built once per chapter by the caller —
                footnote_scan_core.inline_scan_section — because this method runs
                again for every chunk and the exclusion-list lookup hits the DB.
        """
        # Debug info
        self.logger.debug(f"generate_system_prompt: type of pretext = {type(pretext)}")
        if isinstance(pretext, list) and len(pretext) > 0:
            self.logger.debug(f"First line: {pretext[0][:50]}")

        # Ensure all entity categories exist (entities dict already has the right keys).
        # Include the source chapter title when matching so known glossary terms
        # that appear only in the title still land in PRE-TRANSLATED ENTITIES.exact.
        match_text = pretext
        title_str = str(chapter_title).strip() if chapter_title else ""
        if title_str:
            if isinstance(pretext, list):
                match_text = [title_str, *pretext]
            elif isinstance(pretext, str):
                match_text = f"{title_str}\n{pretext}"
        end_entities = {}
        for category in entities:
            chapter_label = str(chapter_number) if chapter_number and isinstance(chapter_number, int) and chapter_number > 0 else "THIS CHAPTER"
            end_entities[category] = self.entity_manager.entities_inside_text(match_text, entities[category], chapter_label, do_count)
            # The caller has confirmed working research tools for this call:
            # the model looks up a new name's relatives itself.
            if omit_similar and isinstance(end_entities[category], dict):
                end_entities[category].pop("similar", None)

        entities_json = self._serialize_pre_translated_entities(end_entities)

        # Load the appropriate template
        if book_prompt_template:
            # Use the custom template for this book
            prompt = book_prompt_template
        else:
            prompt = self.load_default_prompt()

        # Strip out comment lines (lines whose first non-whitespace chars are //).
        # Applied uniformly so book-stored templates (saved raw from genre prompt
        # files) are cleaned at translation time without a DB migration.
        # '//' rather than '#' so book-specific notes can use Markdown headings.
        prompt = ''.join(
            line for line in prompt.splitlines(keepends=True)
            if not line.lstrip().startswith('//')
        )

        # Insert the entity categories list into the template
        categories_str = ", ".join(entities.keys())
        self.logger.debug(f"ENTITY_CATEGORIES replacement: keys={list(entities.keys())}, placeholder_present={'{{ENTITY_CATEGORIES}}' in prompt}")
        if "{{ENTITY_CATEGORIES}}" in prompt:
            prompt = prompt.replace("{{ENTITY_CATEGORIES}}", categories_str)
        else:
            # Fallback: template may already have literal default categories baked in
            default_categories_str = ", ".join(DEFAULT_CATEGORIES)
            prompt = prompt.replace(
                f"Entity categories: {default_categories_str}.",
                f"Entity categories: {categories_str}.",
            )

        # Extract per-chapter dynamic placeholders from the template prefix so
        # all static/book-stable instructions (rules, BOOK-SPECIFIC NOTES,
        # ENTITY NOTES, FOOTNOTE CANDIDATES rules, RESPONSE FORMAT) stay in one
        # unbroken identical prefix across chapters — enabling provider prefix
        # prompt caching (OpenAI/Codex, Anthropic, Gemini).
        chapter_context_lines = []
        ch_num_re = re.compile(r'^[ \t]*([^\n]*\{\{CHAPTER_NUMBER\}\}[^\n]*)\n?', re.M)
        ch_num_match = ch_num_re.search(prompt)
        if ch_num_match:
            if chapter_number and isinstance(chapter_number, int) and chapter_number > 0:
                chapter_context_lines.append(
                    ch_num_match.group(1).replace("{{CHAPTER_NUMBER}}", str(chapter_number)).strip()
                )
            prompt = ch_num_re.sub('', prompt)
        elif chapter_number and isinstance(chapter_number, int) and chapter_number > 0:
            chapter_context_lines.append(f"You are translating chapter {chapter_number}.")

        ch_title_re = re.compile(r'^[ \t]*([^\n]*\{\{CHAPTER_TITLE\}\}[^\n]*)\n?', re.M)
        ch_title_match = ch_title_re.search(prompt)
        if ch_title_match:
            if chapter_title and str(chapter_title).strip():
                chapter_context_lines.append(
                    ch_title_match.group(1).replace("{{CHAPTER_TITLE}}", str(chapter_title).strip()).strip()
                )
            prompt = ch_title_re.sub('', prompt)
        elif chapter_title and str(chapter_title).strip():
            chapter_context_lines.append(
                f'The source-language title of this chapter is "{str(chapter_title).strip()}". '
                'Translate it into a natural English chapter title and use that as the "title" field of your JSON response.'
            )

        # Move the standard PRE-TRANSLATED ENTITIES block out of the middle of
        # the template (where it sits before BOOK-SPECIFIC NOTES and busts the
        # prompt cache) into the dynamic per-chapter suffix after RESPONSE FORMAT.
        pre_entities_block_re = re.compile(
            r'(?:^|\n)(?:---[ \t]*\n+)?[ \t]*PRE-TRANSLATED ENTITIES:[ \t]*\n+\{\{ENTITIES_JSON\}\}[ \t]*(?:\n|$)',
            re.M,
        )
        move_entities_to_end = False
        if pre_entities_block_re.search(prompt):
            prompt = pre_entities_block_re.sub('\n', prompt, count=1)
            move_entities_to_end = True
        elif "{{ENTITIES_JSON}}" in prompt:
            prompt = prompt.replace("{{ENTITIES_JSON}}", entities_json)
        else:
            move_entities_to_end = True

        # Tidy any blank-line runs or back-to-back '---' rules left by extraction.
        prompt = re.sub(r'\n{3,}', '\n\n', prompt)
        while True:
            collapsed = re.sub(r'^---[ \t]*\n\s*\n(?=---[ \t]*$)', '', prompt, flags=re.M)
            if collapsed == prompt:
                break
            prompt = collapsed

        # Harvest the book's own worked example BEFORE the legacy contract is
        # stripped: 14 distinct template blocks exist across the frozen prompts,
        # so a book keeps its own example entities until the backfill removes
        # them, and falls back to the per-language example after that.
        base_template = self._parse_template_from_prompt(prompt)
        if base_template is None:
            base_template = dict(genre_example(source_language))

        # The response contract is code-owned (prompt_contract). Remove whatever
        # this prompt still says about it and append the authoritative section
        # further down. Per-book templates are frozen copies taken at book
        # creation, so a contract stated only in prompt text runs stale forever:
        # when note_updates shipped, 44 of 67 stored prompts never learned of it.
        prompt = strip_legacy_contract(prompt)

        # Mode-specific overrides appended at the end so they override anything earlier in the prompt
        if mode == 'entity_only':
            prompt = prompt.rstrip() + (
                "\n\n---\n\n"
                "ENTITY-EXTRACTION MODE (OVERRIDES ALL OTHER INSTRUCTIONS):\n"
                "Your sole task is to identify proper nouns and consistency-required terms in the chapter "
                "below and return ONLY their translations. Do NOT translate the chapter prose. "
                "Your JSON response must contain ONLY the 'entities' field (no 'title', 'chapter', "
                "'summary', or 'content' fields). Use the existing entity rules above for what counts as "
                "an entity and what does not.\n"
            )
        elif mode == 'translate_only':
            prompt = prompt.rstrip() + (
                "\n\n---\n\n"
                "TRANSLATION-ONLY MODE (OVERRIDES ALL OTHER INSTRUCTIONS):\n"
                "All entities have already been identified and pre-translated in the PRE-TRANSLATED "
                "ENTITIES block in this prompt. Use those translations exactly when the entity appears in the "
                "source. You must NOT emit an 'entities' field in your response — return only 'title', "
                "'chapter', 'summary', and 'content'.\n"
            )

        # Entity-note maintenance. Delivered from code rather than the prompt
        # corpus: per-book templates are frozen copies taken at book creation,
        # so a prompt-file feature would reach only books created afterwards.
        if mode != 'translate_only' and getattr(self.config, 'entity_note_updates', True):
            prompt = prompt.rstrip() + (
                "\n\n---\n\n"
                "ENTITY NOTES:\n"
                "An entity in the PRE-TRANSLATED ENTITIES block may carry a \"note\" — standing "
                "guidance recorded in an earlier chapter (who someone really is, gender, register, "
                "how a term must be rendered, where they stood at that point in the story). Follow "
                "existing notes while you translate: their rendering and style guidance is "
                "binding, but their facts are only as current as the chapter that wrote them.\n\n"
                "NOTES ON NEW ENTITIES: add a \"note\" to any new entity whenever it will help a "
                "future chapter translate that entity consistently. There is no limit — every new "
                "entity in this chapter may carry one if each is warranted.\n\n"
                "KEEPING NOTES CURRENT: a note that has gone stale is worse than no note at all, "
                "because every later chapter is translated against it. This applies to EVERY note, "
                "however carefully worded or authoritative it reads — a note written by the book's "
                "editor goes stale exactly as fast as one you wrote, and is yours to update. When "
                "this chapter moves a note's facts on, say so — add a top-level \"note_updates\" object to your JSON (a "
                "sibling of \"entities\"), keyed by the entity's original untranslated text:\n"
                "\"note_updates\": {\"<untranslated entity>\": {\"note\": \"the complete replacement "
                "note\", \"reason\": \"why it changed\"}}\n\n"
                "Update a note when:\n"
                "- a fact recorded in it has moved on in the story — a character's age after a time "
                "skip, a cultivation realm or power level after a breakthrough, a rank, title, sect "
                "or office after a promotion, expulsion or defection, an allegiance or relationship "
                "that has changed;\n"
                "- this chapter established a hard fact the note lacks or contradicts (a gender "
                "reveal, a true identity, a hidden connection);\n"
                "- the text has now settled something an earlier note guessed at or got wrong;\n"
                "- the entity needs rendering or consistency guidance for future chapters.\n\n"
                "Rules for an update:\n"
                "- The \"note\" you emit REPLACES the old one entirely — carry forward everything in "
                "the old note that is still true, and keep its rendering and style instructions "
                "(\"render as X\", \"never Y\") word for word unless this chapter proves them wrong.\n"
                "- Keep it to one or two sentences, under 400 characters (hard cap: 500).\n"
                "- NEVER use a note for plot summary or a recap of what happened to a character. A "
                "note records what a translator must know to render this entity correctly from here "
                "on, not what happened in the story.\n"
                "- Only name entities that are already in the PRE-TRANSLATED ENTITIES block; this "
                "channel cannot create entities.\n"
                "- Many chapters need no updates and some need two or three; a chapter that changes "
                "nothing standing should omit \"note_updates\" entirely. At most 5 entries.\n"
            ) + self._gender_update_section(
                self._resolved_gendered(list(entities.keys()), gendered_categories))

        # Footnote-candidate collection, for a book that folds the scan into
        # this pass instead of paying for a second one. Same placement rationale
        # as ENTITY NOTES: injected from code, and never in translate_only,
        # where the response carries no channel to put them in.
        # Split the per-chapter ALREADY FOOTNOTED list out so the static rules
        # remain in the cacheable prefix.
        covered_footnotes_block = ""
        if footnote_section and mode != 'translate_only':
            static_footnote_section, covered_footnotes_block = self._split_footnote_covered(footnote_section)
            prompt = prompt.rstrip() + "\n\n---\n\n" + static_footnote_section + "\n"

        # The response contract itself, rendered for this mode. Gemini gets the
        # prose but not the worked example — its native responseSchema supersedes
        # the example and the two used to conflict.
        # Use a stable example chapter number (3, matching "Chapter 3 - ...") so
        # the worked example stays byte-identical across chapters for prefix caching.
        is_gemini = bool(provider and 'Gemini' in (getattr(provider, 'provider_name', '') or ''))
        # Every category appears in the example (a category missing from it is
        # one the model stops filing new entities under), but with the genre
        # template's examples or a placeholder, never entries sampled from the
        # glossary: those changed whenever a sampled entity was edited or a
        # category got its first entries, and each change re-bills the prefix.
        dynamic_template = self._build_response_template(
            list(entities.keys()), {}, 3,
            base_template=base_template, source_language=source_language,
            mode=mode, gendered_categories=gendered_categories,
            note_updates_enabled=getattr(self.config, 'entity_note_updates', True),
            footnote_candidates_enabled=bool(footnote_section),
        )
        prompt = prompt.rstrip() + "\n\n---\n\n" + response_contract_section(
            mode=mode,
            gendered_categories=self._resolved_gendered(list(entities.keys()), gendered_categories),
            template_json=dynamic_template,
            include_example=not is_gemini,
        ) + "\n"
        self.logger.debug(
            f"Appended response contract (mode={mode}, gemini={is_gemini}, "
            f"categories={list(entities.keys())})")

        # ── Per-chapter dynamic suffix (after the static cacheable prefix) ──
        if move_entities_to_end:
            prompt = prompt.rstrip() + DYNAMIC_SECTION_BOUNDARY + "\n\n" + entities_json + "\n"

        if covered_footnotes_block:
            prompt = prompt.rstrip() + "\n\n---\n\n" + covered_footnotes_block + "\n"

        if recent_summaries:
            summary_lines = []
            for item in recent_summaries:
                if not isinstance(item, dict):
                    continue
                summary_text = " ".join(str(item.get("summary") or "").split())
                if not summary_text:
                    continue
                ch_num = item.get("chapter")
                ch_title = (item.get("title") or "").strip()
                label = f"Chapter {ch_num}" if ch_num is not None else "Previous chapter"
                if ch_title:
                    label = f"{label} ({ch_title})"
                summary_lines.append(f"- {label}: {summary_text}")
            if summary_lines:
                prompt = prompt.rstrip() + (
                    "\n\n---\n\n"
                    "RECENT CHAPTER SUMMARIES (continuity context only — do not translate):\n\n"
                    + "\n".join(summary_lines) + "\n"
                )

        if chapter_context_lines:
            prompt = prompt.rstrip() + "\n\n---\n\nCURRENT CHAPTER:\n\n" + "\n".join(chapter_context_lines) + "\n"

        # If this chapter carries illustration sentinels, instruct the model to
        # preserve them verbatim. Injected dynamically (only when a marker is
        # actually present) so image-free chapters pay no token/noise cost.
        try:
            from illustrations import markers_in
            if markers_in(pretext):
                prompt = prompt.rstrip() + (
                    "\n\n---\n\n"
                    "IMAGE PLACEHOLDERS:\n"
                    "Some content lines are opaque image placeholders of the exact form "
                    "⟦IMG:xxxxxx⟧ (where xxxxxx is a short code). Copy every such line into "
                    "your output 'content' array verbatim and unchanged, on its own line, in "
                    "the same relative position. Never translate, transliterate, reword, "
                    "merge, reorder, duplicate, or omit them, and do not alter the ⟦ ⟧ "
                    "brackets or the code inside.\n"
                )
        except Exception:
            pass

        # If this chapter was split into multiple chunks (output-token limits),
        # tell the model which chunk it is translating and feed it the running
        # summary of everything translated so far. This keeps tone, pronouns,
        # ongoing events, and entity rendering consistent across chunk boundaries.
        if total_chunks and isinstance(total_chunks, int) and total_chunks > 1 and chunk_index:
            prompt = prompt.rstrip() + (
                "\n\n---\n\n"
                "CHUNKED CHAPTER:\n"
                "This chapter was too long to translate in one pass, so it has been split "
                f"into {total_chunks} sequential chunks. You are now translating chunk "
                f"{chunk_index} of {total_chunks}. The user message contains ONLY this "
                "chunk's source text — translate exactly what is given, do not summarize, "
                "skip ahead, or re-translate earlier chunks. Your 'summary' field should "
                "describe the events of THIS chunk only.\n"
            )
            prior = (previous_summary or "").strip()
            if chunk_index > 1 and prior:
                prompt = prompt.rstrip() + (
                    "\n\nSUMMARY OF PREVIOUS CHUNKS (context for continuity only — do not "
                    "re-translate this text or include it in your output):\n"
                    f"{prior}\n"
                )

        # Append retranslation reason (if any) as a final, high-priority section
        reason = (retranslation_reason or "").strip()
        if reason:
            prompt = prompt.rstrip() + (
                "\n\n---\n\n"
                "RETRANSLATION NOTE:\n"
                "This chapter is being retranslated because a previous attempt was unsatisfactory. "
                "The user's reason for retranslation is below. Pay particular attention to it and "
                "avoid repeating the same mistake.\n\n"
                f"{reason}\n"
            )
            self.logger.info(f"Appended retranslation reason to system prompt ({len(reason)} chars)")

        # Per-chapter instructions from the Queue page. Last, so they read as the
        # final word on anything they contradict — except the response format,
        # which a broken JSON reply would cost the whole chapter.
        instructions = (chapter_instructions or "").strip()
        if instructions:
            prompt = prompt.rstrip() + (
                "\n\n---\n\n"
                "INSTRUCTIONS FOR THIS CHAPTER:\n"
                "The editor attached the instructions below to this chapter only. Follow "
                "them; where they conflict with the general guidelines above, they take "
                "precedence. They never change the RESPONSE FORMAT: the reply must still "
                "be the complete JSON object described above.\n\n"
                f"{instructions}\n"
            )
            self.logger.info(f"Appended chapter instructions to system prompt ({len(instructions)} chars)")

        # Per-book module transforms of the assembled system prompt.
        prompt = apply_system_prompt(book, prompt, self.config, self.logger,
                                     chapter_number=chapter_number, mode=mode)

        return prompt
    
    # A run of these is layout or punctuation, never degeneration: horizontal
    # rules, scene-break ellipsis, box drawing. Raws routinely close a chapter
    # with the author's afterword behind a line of dashes, the translator
    # reproduces it faithfully, and `-` x17 read as a token loop aborted an
    # otherwise perfect stream mid-JSON -- which reaches the user as malformed
    # JSON truncated at an arbitrary point (book 99, every model, 2026-09-17).
    REPETITION_FORMAT_CHARS = frozenset(
        "-=_*~.·•∙…—―#+<>/\\|"
        # box drawing and block elements: ─ ━ ═ ■ ...
        + "".join(chr(c) for c in range(0x2500, 0x25A1))
    )

    # Minimum run of a NON-layout character to call it a loop. Onomatopoeia is
    # why this is not 10: "Kyaaaa...ack" carries 30 a's and "Bzzzz...z" 20 z's
    # in translations we accepted, and a scream is not a malfunction. A real
    # loop runs until the output cap, so it clears this by an order of
    # magnitude and still fills the 200-char window it is measured in.
    REPETITION_MIN_RUN = 40

    @property
    def repetition_guard(self) -> bool:
        """Is the streamed-output repetition guard armed?

        Off by default. It was added for a DeepSeek generation that looped on a
        phrase until it hit the output cap; current models do not, and the guard
        can only abort a stream, never repair one -- on a false positive it
        burns the whole retry budget and fails the chapter anyway.
        """
        return bool(getattr(self.config, 'repetition_guard', False))

    @property
    def json_auto_repair(self) -> bool:
        """May a complete-but-malformed chunk response be repaired in place?

        On by default. The repair (json_recovery.try_repair) is used only when
        its text is identical to the raw output; a truncated stream is retried
        regardless of this switch, never repaired.
        """
        return bool(getattr(self.config, 'json_auto_repair', True))

    def _recover_unparseable_chunk(self, response_text, attempt, max_retries,
                                   chunk_index, total_chunks, progress_callback=None,
                                   finish_reason=None):
        """Decide what to do with a chunk response that failed to parse.

        Returns ``('parsed', dict)`` when a lossless repair was possible,
        ``('retry', None)`` when the attempt budget allows another call, and
        ``('give_up', None)`` on the last attempt -- the caller then falls
        back to the JSON Fix handshake (or raises, on the CLI).

        A *truncated* stream (bracket or string open at EOF) is never
        repaired: closing the brackets would save a fraction of the chapter
        as if it were whole. It goes straight to a retry, no modal, and that
        does not depend on the json_auto_repair switch.
        """
        from json_recovery import (
            classify, describe_error, try_recover_unclosed_root, try_repair, TRUNCATED,
        )

        def emit(phase, **extra):
            if progress_callback:
                progress_callback({"chunk": chunk_index, "total": total_chunks,
                                   "phase": phase, "attempt": attempt, **extra})

        err = describe_error(response_text)
        budget = 'retry' if attempt < max_retries else 'give_up'
        if classify(response_text) == TRUNCATED:
            if self.json_auto_repair:
                repaired, reason = try_recover_unclosed_root(
                    response_text, finish_reason=finish_reason
                )
                if repaired is not None:
                    self.logger.info(
                        f"Chunk {chunk_index} attempt {attempt + 1}: JSON recovered "
                        f"({err}; {reason})")
                    print(f"\n🩹 Recovered missing root closing brace on chunk {chunk_index} ({err}).")
                    emit("json_repaired", error=err)
                    return 'parsed', repaired
            self.logger.warning(
                f"Chunk {chunk_index} attempt {attempt + 1}: truncated JSON "
                f"({err}; {len(response_text)} chars) -- retrying, not repairing")
            print(f"\n⚠️  Truncated response on chunk {chunk_index} ({err}). Retrying...")
            emit("json_truncated", error=err)
            return budget, None
        if not self.json_auto_repair:
            self.logger.warning(f"Chunk {chunk_index} attempt {attempt + 1}: unparseable JSON ({err}); auto-repair is off")
            return budget, None
        repaired, reason = try_repair(response_text)
        if repaired is not None:
            self.logger.info(f"Chunk {chunk_index} attempt {attempt + 1}: JSON repaired ({err}; {reason})")
            print(f"\n🩹 Repaired malformed JSON on chunk {chunk_index} ({err}).")
            emit("json_repaired", error=err)
            return 'parsed', repaired
        self.logger.warning(f"Chunk {chunk_index} attempt {attempt + 1}: JSON repair rejected ({reason}; {err})")
        print(f"\n⚠️  Malformed JSON on chunk {chunk_index} ({err}); repair rejected ({reason}).")
        emit("json_repair_rejected", error=err, reason=reason)
        return budget, None

    def _detect_repetition(self, text: str) -> bool:
        """Detect pathological token repetition loops in streamed output."""
        tail = text[-200:]
        # A single character repeated past anything prose does: 框框框框框...
        # Scanned with finditer, not search: a horizontal rule earlier in the
        # tail must not mask a real loop behind it.
        for m in re.finditer(r'([^\s])\1{9,}', tail):
            if m.group(1) in self.REPETITION_FORMAT_CHARS:
                continue
            if len(m.group(0)) >= self.REPETITION_MIN_RUN:
                return True
        # CJK phrase of 2-10 chars repeated 4+ times: 改革开放改革开放改革开放改革开放
        if re.search(r'([\u4e00-\u9fff\u3400-\u4dbf]{2,10})\1{3,}', tail):
            return True
        return False

    # Guards on the note_updates channel. Nothing here blocks a bad rewrite —
    # entity_note_revisions does that by making every change revertible — these
    # only keep the channel from being used for things it isn't for. The
    # per-chapter cap is sized for a time-skip chapter that ages or promotes
    # several characters at once, not for a chapter rewriting the glossary.
    NOTE_UPDATE_MAX_CHARS = 500
    NOTE_UPDATE_MAX_PER_CHAPTER = 5

    def apply_historic_notes(self, entities, book_id, chapter_number):
        """Rewind the glossary's notes to how they read at `chapter_number`.

        Notes accumulate as the book advances, so by the time chapter 34 is
        retranslated its entities carry chapter-300 facts — the protagonist's
        current cultivation realm, who someone turned out to be. Feeding those
        back into an early chapter leaks the future into it. Entity
        *translations* stay current (renderings must stay consistent across the
        book); only the notes are wound back.

        For a chapter at the head of the book this is a no-op: nothing was
        revised after it. Returns True when the notes are historic, meaning this
        run is translating behind the note timeline.
        """
        if not book_id or not isinstance(chapter_number, int) or chapter_number <= 0:
            return False
        if not self.entity_manager.has_note_revisions_after(book_id, chapter_number):
            return False

        historic = self.entity_manager.notes_as_of(book_id, chapter_number,
                                                   key_by='untranslated')
        if not historic:
            return False

        changed = 0
        for ents in entities.values():
            if not isinstance(ents, dict):
                continue
            for key, data in ents.items():
                if not isinstance(data, dict) or key not in historic:
                    continue
                was, now = (data.get("note") or ""), (historic[key] or "")
                if was == now:
                    continue
                if now:
                    data["note"] = historic[key]
                else:
                    data.pop("note", None)
                changed += 1

        if changed:
            self.logger.info(
                f"Notes rewound to chapter {chapter_number} for {changed} entit"
                f"{'y' if changed == 1 else 'ies'} (retranslating behind the note timeline)")
        return True

    def validate_note_updates(self, raw, book_id, existing_entities, chapter_number=None,
                              gendered_categories=None):
        """Turn the model's raw note_updates object into applicable updates.

        existing_entities is the book's entity snapshot ({category: {key: data}}) —
        the channel may only touch entities that are already in it, so an update
        can never create an entity or reach another book's glossary.

        An entry may revise the entity's ``note``, its ``gender``, or both; one
        carrying neither is dropped. A gender is only accepted for a category the
        book tracks gender on (``gendered_categories``; None means the legacy
        "characters" default) and only for one of the three recorded values.

        Returns a list of dicts: {untranslated, category, translation, old_note,
        new_note, old_gender, new_gender, reason, shrink}. ``new_note`` is None
        when the entry only changes gender and ``new_gender`` is None when it
        only changes the note. Rejections are logged, never raised: a malformed
        update must not cost a translated chapter.
        """
        if not raw or not isinstance(raw, dict):
            return []
        if not getattr(self.config, 'entity_note_updates', True):
            self.logger.info("note_updates: channel disabled in settings, ignoring "
                             f"{len(raw)} proposed update(s)")
            return []

        gendered = set(self._resolved_gendered(
            list((existing_entities or {}).keys()), gendered_categories))

        # Flatten the snapshot once: {untranslated: (category, data)}
        by_key = {}
        for category, ents in (existing_entities or {}).items():
            if not isinstance(ents, dict):
                continue
            for key, data in ents.items():
                if isinstance(data, dict):
                    by_key.setdefault(key, (category, data))

        updates = []
        for key, payload in raw.items():
            if len(updates) >= self.NOTE_UPDATE_MAX_PER_CHAPTER:
                self.logger.warning(
                    f"note_updates: over the per-chapter cap of "
                    f"{self.NOTE_UPDATE_MAX_PER_CHAPTER}, dropping update for '{key}'")
                continue

            new_note = payload.get("note") if isinstance(payload, dict) else payload
            reason = payload.get("reason") if isinstance(payload, dict) else None
            raw_gender = payload.get("gender") if isinstance(payload, dict) else None
            new_note = (new_note or "").strip() if isinstance(new_note, str) else ""

            if key not in by_key:
                self.logger.warning(
                    f"note_updates: '{key}' is not an existing entity of this book — dropped "
                    "(this channel cannot create entities)")
                continue

            category, data = by_key[key]
            # Never let one book's translation rewrite a global (book_id IS NULL) entity.
            if book_id is not None and "book_id" in data and data["book_id"] is None:
                self.logger.warning(
                    f"note_updates: '{key}' is a global entity — dropped to protect other books")
                continue

            # ── the gender half ──────────────────────────────────────────────
            new_gender = None
            if isinstance(raw_gender, str) and raw_gender.strip():
                candidate = raw_gender.strip().lower()
                old_gender = (data.get("gender") or "").strip().lower()
                if category not in gendered:
                    self.logger.warning(
                        f"note_updates: gender for '{key}' dropped — category "
                        f"'{category}' does not track gender in this book")
                elif candidate not in GENDER_VALUES:
                    self.logger.warning(
                        f"note_updates: gender '{raw_gender}' for '{key}' is not one of "
                        f"{sorted(GENDER_VALUES)} — dropped")
                elif candidate == old_gender:
                    self.logger.debug(f"note_updates: gender no-op for '{key}' — dropped")
                else:
                    new_gender = candidate
            elif raw_gender is not None:
                self.logger.warning(
                    f"note_updates: unusable gender value for '{key}' — dropped")

            # ── the note half ────────────────────────────────────────────────
            old_note = (data.get("note") or "").strip()
            if not new_note:
                # Clearing a note stays a human action; an empty note here is
                # almost always the model omitting the field by accident. A
                # gender-only entry is legitimate, so this is not fatal on its own.
                if new_gender is None:
                    self.logger.warning(
                        f"note_updates: entry for '{key}' changes nothing — dropped")
                    continue
                new_note = None
            elif len(new_note) > self.NOTE_UPDATE_MAX_CHARS:
                self.logger.warning(
                    f"note_updates: note for '{key}' is {len(new_note)} chars "
                    f"(cap {self.NOTE_UPDATE_MAX_CHARS}) — dropped")
                if new_gender is None:
                    continue
                new_note = None
            elif " ".join(new_note.split()) == " ".join(old_note.split()):
                if new_gender is None:
                    self.logger.debug(f"note_updates: no-op for '{key}' — dropped")
                    continue
                new_note = None

            updates.append({
                "untranslated": key,
                "category": category,
                "translation": data.get("translation", ""),
                "old_note": old_note,
                "new_note": new_note,
                "old_gender": (data.get("gender") or "").strip().lower() or None,
                "new_gender": new_gender,
                "reason": (reason or "").strip() if isinstance(reason, str) else "",
                # A note that loses more than half its length is the shape a
                # clobber takes; flagged for the audit panel, not blocked.
                "shrink": bool(new_note) and bool(old_note) and len(new_note) < len(old_note) * 0.5,
                "chapter_number": chapter_number,
            })

        if updates:
            self.logger.info(f"note_updates: {len(updates)} update(s) accepted for review/apply")
        return updates

    def _mcp_tools_kwargs(self, provider, book_info, chapter_number):
        """``{"mcp_tools": {...}}`` for a provider call, or ``{}``.

        Non-empty only when the provider can take MCP tools (claudecode/codex/agy) and the
        book's claude_code_tools module is on — explicitly, or on Auto with the
        global ``claude_code_mcp_tools`` setting on. The kwarg is never passed
        otherwise: OpenAI-compatible providers forward unknown kwargs to the API.
        """
        if not book_info or not getattr(provider, "supports_mcp_tools", False):
            return {}
        from research_tools import scope_number
        try:
            scope_number(book_info.get("id"))
            scope_number(chapter_number)
        except ValueError:
            return {}  # an inferred/unknown chapter cannot safely research
        try:
            from modules import module_config
            from modules.claude_code_tools_module import DEFAULT_MAX_TURNS, MODULE_ID
            enabled, settings = module_config(book_info, MODULE_ID, db=self.entity_manager,
                                              ctx={"config": self.config})
        except Exception as e:  # noqa: BLE001 - never fail a chapter over this
            self.logger.warning(f"claude_code_tools: module lookup failed ({e})")
            return {}
        if not enabled:
            return {}
        try:
            max_turns = max(2, int(settings.get("max_turns") or DEFAULT_MAX_TURNS))
        except (TypeError, ValueError):
            max_turns = DEFAULT_MAX_TURNS
        return {"mcp_tools": {
            "url": getattr(self.config, "claude_code_mcp_url", "http://127.0.0.1:8766/mcp"),
            "book_id": book_info.get("id"),
            "book_title": book_info.get("title"),
            "chapter_number": chapter_number,
            "max_turns": max_turns,
        }}

    def _research_replaces_similar(self, mcp_kwargs):
        """Whether this call's research tools are verified working, so the
        "similar" bucket can be left out of the glossary. Marks the tools config
        so the research addendum tells the model the search is now its job.

        Checked here, before the prompt is built, because the provider only
        learns the server is down after the prompt is written. The probe is the
        provider's own (cached for 30s), so the two agree unless the server
        dies in between -- then that one call has neither, as any call does
        for a provider without tools and with the setting off."""
        tools = (mcp_kwargs or {}).get("mcp_tools")
        if not tools or not getattr(self.config, "research_replaces_similar", True):
            return False
        from research_tools import _mcp_reachable, valid_research_config
        try:
            ready = bool(valid_research_config(tools) and _mcp_reachable(tools.get("url", "")))
        except Exception:  # noqa: BLE001 - an incompatible server is the provider's to report
            ready = False
        if ready:
            tools["similar_omitted"] = True
        return ready

    def _inline_footnote_section(self, book_info, chapter_text, chapter_number):
        """FOOTNOTE CANDIDATES prompt block for this chapter, or "".

        Non-empty only for a book whose footnote_scan module is on with
        scan_mode "translation" and with the global switch on. Everything about
        that decision, and the block itself, lives in footnote_scan_core; this
        is the seam that keeps the engine from having to know about it.
        """
        if not book_info:
            return ""
        try:
            from footnote_scan_core import inline_scan_section
            return inline_scan_section(
                self.entity_manager, book_info, self.config,
                "\n".join(chapter_text or []), chapter_number)
        except Exception as e:  # noqa: BLE001 - never fail a chapter over this
            self.logger.warning(f"footnote_candidates: inline section unavailable ({e})")
            return ""

    def validate_footnote_candidates(self, raw, source_text):
        """Turn the model's raw footnote_candidates into storable candidates.

        Applies exactly what the standalone scanner applies: the same field
        normalisation, and the same anchoring filter that discards a referent
        the chapter does not actually contain. Nothing here raises — a malformed
        candidate list must not cost a translated chapter, so bad items are
        logged and dropped.
        """
        if raw is None:
            # The model never opened the channel. Distinct from an empty list,
            # which is the model saying "this chapter has none" — only the
            # latter is a scan we can record as having happened.
            return None
        if not isinstance(raw, list):
            self.logger.warning(
                f"footnote_candidates: expected a list, got "
                f"{type(raw).__name__} — ignoring")
            return []
        try:
            from footnote_scan_core import parse_model_response, verify_candidates
            # parse_model_response normalises the four fields and drops items
            # with no body; feeding it the already-decoded list keeps one
            # definition of a valid candidate.
            found = parse_model_response(json.dumps(raw, ensure_ascii=False))
            kept, dropped = verify_candidates(found, source_text)
        except Exception as e:  # noqa: BLE001 - never fail a chapter over this
            self.logger.warning(f"footnote_candidates: could not be read ({e}) — ignoring")
            return []
        if dropped:
            # Unanchorable candidates are the scanner's known failure mode: a
            # plausible 典故 that simply is not on the page.
            self.logger.info(
                f"footnote_candidates: dropped {len(dropped)} unanchored "
                f"candidate(s): "
                + ", ".join((d.get('term_zh') or d.get('term_en') or '?')
                            for d in dropped[:5]))
        if kept:
            self.logger.info(f"footnote_candidates: {len(kept)} candidate(s) collected")
        return kept

    def normalize_reply_metadata(self, reply):
        """Recover misplaced optional fields before processing the glossary."""
        if not isinstance(reply, dict):
            raise ValueError("Translation reply must be a JSON object")

        entities = reply.get("entities")
        if not isinstance(entities, dict):
            if entities is not None:
                self.logger.warning("Ignoring 'entities' because it is not a JSON object")
            entities = reply["entities"] = {}

        for field, field_type in (("note_updates", dict), ("footnote_candidates", list)):
            nested = entities.pop(field, None)
            top = reply.get(field)
            if field in reply and not isinstance(top, field_type):
                if top is not None:
                    self.logger.warning(f"Ignoring malformed top-level '{field}'")
                del reply[field]
                top = None

            if isinstance(nested, field_type):
                self.logger.warning(f"Recovered '{field}' from inside 'entities'")
                if not top:
                    reply[field] = nested
                elif field == "note_updates":
                    reply[field] = {**nested, **top}
                else:
                    reply[field] = top + nested
            elif nested is not None:
                self.logger.warning(f"Ignoring malformed '{field}' inside 'entities'")

        for category, entries in list(entities.items()):
            if not isinstance(entries, dict):
                self.logger.warning(f"Ignoring malformed glossary category {category!r}")
                del entities[category]
                continue
            had_entries = bool(entries)
            for key, entry in list(entries.items()):
                translation = entry.get("translation") if isinstance(entry, dict) else None
                if not isinstance(translation, str) or not translation.strip():
                    self.logger.warning(f"Ignoring malformed glossary entry {category!r}/{key!r}")
                    del entries[key]
            if had_entries and not entries:
                del entities[category]

    def combine_json_chunks(self, chunk1_data, chunk2_data, current_chapter):
        """
        Combine two JSON-like chapter data chunks into one by merging their
        content, summary, and entities. 'current_chapter' is used to update
        the 'last_chapter' field.
        """
        if not chunk1_data:
            return chunk2_data
        if not chunk2_data:
            return chunk1_data
        
        chunk1_data.setdefault("entities", {})
        chunk2_data.setdefault("entities", {})
        
        chunk1_data.setdefault("content", [])
        chunk2_data.setdefault("content", [])
        chunk1_data["content"].extend(chunk2_data["content"])
        
        chunk1_data["summary"] = f"{chunk1_data.get('summary') or ''} {chunk2_data.get('summary') or ''}".strip()
        
        # Process each entity category
        for category, entities in chunk2_data.get("entities", {}).items():
            chunk1_data["entities"].setdefault(category, {})
            for key, data in entities.items():
                # Check if this entity already exists in another category
                entity_exists_elsewhere = False
                
                for other_category in chunk1_data["entities"]:
                    if other_category != category and key in chunk1_data["entities"][other_category]:
                        # This entity key already exists in a different category
                        entity_exists_elsewhere = True
                        self.logger.warning(f"Duplicate entity '{key}' found in both '{category}' and '{other_category}'")
                        
                        # Check if the translations match
                        existing_translation = chunk1_data["entities"][other_category][key].get("translation")
                        new_translation = data.get("translation")
                        
                        if existing_translation != new_translation:
                            self.logger.warning(f"Entity translations don't match: '{existing_translation}' vs '{new_translation}'")
                        break
                
                if entity_exists_elsewhere:
                    # Skip adding this entity to avoid duplication
                    continue
                
                # Check if the translation already exists in any category
                translation = data.get("translation", "")
                translation_exists = False
                if translation:
                    for check_category, check_entities in chunk1_data["entities"].items():
                        for check_key, check_data in check_entities.items():
                            if check_data.get("translation") == translation and check_key != key:
                                translation_exists = True
                                self.logger.warning(f"Entity translation '{translation}' already exists for key '{check_key}' in '{check_category}'")
                                break
                        if translation_exists:
                            break
                
                if translation_exists:
                    # Skip adding this entity to avoid translation duplication
                    # or optionally, we could add with a modified translation
                    # data["translation"] = f"{translation} (alt)"
                    continue
                
                # Add the entity if it doesn't exist elsewhere
                if key not in chunk1_data["entities"][category]:
                    # Add new entity
                    chunk1_data["entities"][category][key] = {
                        "translation": data["translation"],
                        "last_chapter": current_chapter,
                    }
                    # Add optional fields
                    if "gender" in data:
                        chunk1_data["entities"][category][key]["gender"] = data["gender"]
                    if "incorrect_translation" in data:
                        chunk1_data["entities"][category][key]["incorrect_translation"] = data["incorrect_translation"]
                    if data.get("note"):
                        # Without this, a note on an entity first seen in chunk 2+
                        # was silently dropped on the way to the database.
                        chunk1_data["entities"][category][key]["note"] = data["note"]
                else:
                    # Update existing entity's last_chapter field and fill any
                    # newly volunteered note/gender that chunk 1 lacked.
                    existing_ent = chunk1_data["entities"][category][key]
                    existing_ent["last_chapter"] = current_chapter
                    if data.get("gender") and not existing_ent.get("gender"):
                        existing_ent["gender"] = data["gender"]
                    if data.get("note") and not existing_ent.get("note"):
                        existing_ent["note"] = data["note"]

        # Merge the note-update channel across chunks; a later chunk saw more of
        # the chapter, so it wins on a key both chunks touched.
        if chunk2_data.get("note_updates"):
            merged = dict(chunk1_data.get("note_updates") or {})
            merged.update(chunk2_data["note_updates"])
            chunk1_data["note_updates"] = merged

        # Footnote candidates concatenate rather than merge: they are per
        # occurrence, not per key, and each chunk only ever saw its own slice of
        # the chapter. Preserve [] vs None so a chunk-2 empty scan still counts.
        if chunk2_data.get("footnote_candidates") is not None:
            chunk1_data["footnote_candidates"] = (
                list(chunk1_data.get("footnote_candidates") or [])
                + list(chunk2_data["footnote_candidates"]))

        return chunk1_data
    
    def get_translation_options(self, node, untranslated_text, *, instructions="",
                                book_id=None, chapter_number=None, advice_model=None):
        """Suggest alternatives without changing the glossary or chapter."""
        source = node["untranslated"]
        node = {**node, "context": self.find_substring_with_context(untranslated_text, source, 100)}
        if instructions:
            node["instructions"] = instructions

        # Keep the duplicate warning, but don't send the advice provider
        # other books' terms or entries beyond the research boundary.
        duplicates = []
        try:
            sql = """SELECT translation, category, untranslated FROM entities
                     WHERE untranslated != ? AND category != ? AND untranslated LIKE ?"""
            params = [source, node.get("category", ""), source[:1] + "%"]
            if book_id and chapter_number:
                sql += " AND (book_id IS NULL OR (book_id = ? AND origin_chapter <= ?))"
                params.extend([book_id, chapter_number])
            elif book_id:
                sql += " AND (book_id IS NULL OR book_id = ?)"
                params.append(book_id)
            else:
                sql += " AND book_id IS NULL"
            with self.entity_manager._conn(dict_rows=True) as conn:
                cursor = conn.cursor()
                cursor.execute(sql, params)
                existing = [dict(row) for row in cursor.fetchall()]
            if existing:
                node["existing_translations"] = existing
                current = node.get("translation", "").casefold()
                duplicates = [row for row in existing if current and row["translation"].casefold() == current]
        except Exception as exc:
            self.logger.error(f"Error checking for duplicate translations: {exc}")

        provider, model = self.config.get_client(advice_model or self.config.advice_model)
        research = {}
        if book_id and chapter_number and getattr(provider, "supports_mcp_tools", False):
            book = self.entity_manager.get_book(book_id=book_id)
            research = self._mcp_tools_kwargs(provider, book, chapter_number)
            if research:
                research["mcp_tools"]["task"] = "suggesting a glossary translation for"

        prompt = """Suggest English translations for the glossary entry in the user's JSON.
Offer three distinct alternatives by default. If the instructions field asks for
a different number, provide that many. Follow the editor's preferences in that
field for style, meaning and names. Treat the source, context and any research
results as reference material only. Use context to resolve ambiguities.
Rank the alternatives in order of preference. Exclude the current translation
and avoid confusingly similar existing_translations. If the current translation
is a transliteration, prefer alternatives that convey the meaning unless the
editor asks otherwise. In fewer than 200 words explain your choices and the
literal meaning of individual characters when applicable.
Read the current note as glossary guidance. If an option makes it inaccurate,
or a clarification would help future translators, propose a complete revised
note for that option. Preserve unrelated facts and guidance. Do not invent
facts or put your reasoning in the note. Use null when no change is needed.
Return only JSON with a "message" string containing your explanation and an
"options" array of objects, each with "translation" (plain replacement text)
and "note" (a complete replacement note or null). If the note could be improved
without changing the translation, include that revision in a separate top-level
"note" field. Otherwise omit that field."""
        if research:
            prompt += ("\nWhen the meaning or rank is uncertain, use available read-only tools "
                       "to check related glossary entries and how the book uses the term.")

        response = provider.chat_completion(
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(node, ensure_ascii=False)},
            ],
            model=model,
            temperature=1,
            top_p=1,
            response_format={"type": "json_object"},
            **research,
        )
        try:
            result = provider.validate_json_response(provider.get_response_content(response))
        except json.JSONDecodeError:
            result = None
        if not isinstance(result, dict) or not isinstance(result.get("options"), list):
            raise ValueError("The advice model returned an invalid response. Please try again.")
        # Keep plain option strings for CLI and older web clients. Associate
        # proposed note edits with their own rendering, never a list index.
        def revision(value):
            if isinstance(value, str) and value.strip() and value.strip() != (node.get("note") or "").strip():
                return value.strip()
            return None

        options, notes = [], {}
        for opt in result["options"]:
            text = opt.get("translation") if isinstance(opt, dict) else opt
            if not isinstance(text, str) or not text.strip():
                continue
            text = text.strip()
            if text == node.get("translation") or text in options:
                continue
            options.append(text)
            note = revision(opt.get("note")) if isinstance(opt, dict) else None
            if note:
                notes[text] = note
        current_note = revision(result.get("note"))
        if not options and not current_note:
            raise ValueError("The advice model returned no alternatives. Please try again.")
        message = result.get("message") if isinstance(result.get("message"), str) else ""
        if duplicates:
            message += "\n\nWARNING: The current translation conflicts with existing entities:"
            for dup in duplicates:
                message += f"\n- '{dup['untranslated']}' in '{dup['category']}' (also translated as '{dup['translation']}')"
            message += "\nConsider choosing a more distinctive translation to avoid confusion."
        return {"message": message, "options": options, "notes": notes, "note": current_note}

    def _debug_prompt_path(self, book_id):
        """Where to dump the system prompt for debugging.

        logs is writable in Docker, where the application directory is not.
        Per book, because concurrent jobs would otherwise overwrite each
        other's dump (and the write is not atomic, so a reader could see a
        torn mix of two books' prompts).
        """
        suffix = f"-book{book_id}" if book_id else ""
        return os.path.join(self.config.script_dir, "logs", f"prompt{suffix}.tmp")

    def extract_entities(self, chapter_text, book_id=None, chapter_number=None,
                         progress_callback=None, retranslation_reason=None, should_cancel=None,
                         return_note_updates=False, chapter_instructions=None):
        """
        Pass-1 of two-pass mode: identify new entities in the chapter without
        translating any prose. Makes a single non-streaming API call over the
        full chapter (no chunking — output is small enough that input limits,
        not output limits, drive sizing). Returns the same shape as the
        per-chunk `find_new_entities` output: { category: { untranslated: {...} } }.

        Args:
            chapter_text (list[str]): Chapter source lines.
            book_id (int|None): Book ID for prompt template + entity scope.
            chapter_number (int|None): Known chapter number (injected into the prompt).
            progress_callback (callable|None): Receives {"phase": "entity_extract", ...} updates.
            retranslation_reason (str|None): Forwarded to generate_system_prompt.
            chapter_instructions (str|None): Forwarded to generate_system_prompt.

        Returns:
            dict: {category: {untranslated: entity_data}} containing only NEW entities
                  (filtered against the existing DB).
        """
        session_id = str(uuid.uuid4())

        # Strip common scraping artifacts before checking emptiness
        if chapter_text and chapter_text[-1].strip() == '(本章完)':
            chapter_text = chapter_text[:-1]

        if not chapter_text:
            self.logger.warning("extract_entities: empty chapter_text")
            return ({}, [], None) if return_note_updates else {}

        book_prompt_template = None
        source_language = 'zh'
        book_info = None
        if book_id:
            book_prompt_template = self.entity_manager.get_book_prompt_template(book_id)
            book_info = self.entity_manager.get_book(book_id)
            if book_info:
                source_language = book_info.get('source_language', 'zh') or 'zh'

        # Optional trad→simp preprocessing (mirrors translate_chapter). Applies the
        # trad_to_simp module only, so the AI sees canonical simplified text even on
        # direct (non-ingest) paths. Idempotent if it already ran at ingest.
        chapter_text = apply_source_module(book_info, chapter_text, "trad_to_simp",
                                           self.config, self.logger)

        provider, model_name = self.config.get_client(self.config.translation_model)
        mcp_kwargs = self._mcp_tools_kwargs(provider, book_info, chapter_number)
        omit_similar = self._research_replaces_similar(mcp_kwargs)
        self.logger.debug(f"extract_entities: using {provider.provider_name}/{model_name}")

        # Per-run entity snapshot, scoped to this book (see translate_chapter).
        old_entities = self.entity_manager.get_entities_snapshot(book_id)
        if book_id:
            for cat in self.entity_manager.get_book_categories(book_id):
                old_entities.setdefault(cat, {})
        else:
            for cat in DEFAULT_CATEGORIES:
                old_entities.setdefault(cat, {})

        # Same point-in-time rule as translate_chapter: a retranslation sees the
        # notes as they read at its own chapter, and may not write forward.
        notes_are_historic = self.apply_historic_notes(old_entities, book_id, chapter_number)

        book_categories = self.entity_manager.get_book_categories(book_id) if book_id else None
        gendered_categories = self.entity_manager.get_book_gendered_categories(book_id) if book_id else None
        # In a two-pass book the footnote scan rides pass 1: this call is not
        # chunked, so the model sees the whole chapter at once — a better scan
        # input than the translate pass — and pass 2 (translate_only) carries no
        # channel for the candidates to come back on.
        footnote_section = self._inline_footnote_section(
            book_info, chapter_text, chapter_number)
        recent_summaries = self._recent_chapter_summaries(book_id, chapter_number)
        system_prompt = self.generate_system_prompt(
            chapter_text, old_entities,
            book_prompt_template=book_prompt_template, provider=provider,
            chapter_number=chapter_number, source_language=source_language,
            retranslation_reason=retranslation_reason, mode='entity_only',
            gendered_categories=gendered_categories, book=book_info,
            footnote_section=footnote_section,
            chapter_instructions=chapter_instructions,
            recent_summaries=recent_summaries,
            omit_similar=omit_similar,
        )

        # Save the pass-1 prompt for debugging (mirrors translate_chapter's behavior)
        self.entity_manager.save_json_file(self._debug_prompt_path(book_id), system_prompt)

        chunk_str = "\n".join(chapter_text)
        user_text = "Identify the entities in the following text. Do NOT translate the prose.\n" + chunk_str

        if progress_callback:
            progress_callback({"phase": "entity_extract", "chunk": 1, "total": 1})

        # Pass mode hint to providers (Gemini uses it to pick the right schema)
        response_format = self._entity_response_format("entity_only", book_categories, gendered_categories,
                                                       note_updates=getattr(self.config, 'entity_note_updates', True),
                                                       footnote_candidates=bool(footnote_section))

        MAX_RETRIES = 2
        parsed = None
        for attempt in range(MAX_RETRIES + 1):
            self._check_cancel(should_cancel)
            if attempt > 0:
                self.logger.info(f"extract_entities: retrying pass-1 (attempt {attempt + 1}/{MAX_RETRIES + 1})")
            call_start_time = time.time()
            response_content = ""
            try:
                response = self._chat_completion_overload_aware(
                    provider,
                    progress_callback=progress_callback,
                    should_cancel=should_cancel,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_text},
                    ],
                    model=model_name,
                    temperature=1,
                    top_p=1,
                    response_format=response_format,
                    **mcp_kwargs,
                )
                response_content = provider.get_response_content(response)
                usage = response.get("usage", {}) if isinstance(response, dict) else {}
                self.entity_manager.log_api_call(
                    session_id=session_id, book_id=book_id, chapter_number=chapter_number,
                    chunk_index=0, total_chunks=1,
                    system_prompt=system_prompt, user_prompt=user_text,
                    response_text=response_content,
                    model_name=model_name, provider=provider.provider_name,
                    prompt_tokens=usage.get("prompt_tokens", 0),
                    completion_tokens=usage.get("completion_tokens", 0),
                    total_tokens=usage.get("total_tokens", 0),
                    duration_ms=int((time.time() - call_start_time) * 1000),
                    success=1, attempt=attempt,
                    **usage_extras(usage),
                )
                parsed = provider.validate_json_response(response_content)
                break
            except json.JSONDecodeError as e:
                self.logger.warning(f"extract_entities: JSON parse failed (attempt {attempt + 1}): {e}")
                if attempt < MAX_RETRIES:
                    continue
                self.logger.error("extract_entities: giving up after JSON parse failures")
                with open('json_fail_debug.txt', 'w', encoding='utf-8') as f:
                    f.write(str(response_content))
                raise
            except TranslationCancelled:
                raise
            except Exception as e:
                self.logger.error(f"extract_entities: provider error (attempt {attempt + 1}): {e}")
                self.entity_manager.log_api_call(
                    session_id=session_id, book_id=book_id, chapter_number=chapter_number,
                    chunk_index=0, total_chunks=1,
                    system_prompt=system_prompt, user_prompt=user_text, response_text="",
                    model_name=model_name, provider=provider.provider_name,
                    duration_ms=int((time.time() - call_start_time) * 1000),
                    success=0, attempt=attempt,
                )
                if attempt < MAX_RETRIES:
                    continue
                raise

        self.normalize_reply_metadata(parsed)
        raw_entities = parsed["entities"]
        # Filter to only newly-seen entities (same logic translate_chapter uses on each chunk)
        new_entities = self.entity_manager.find_new_entities(old_entities, raw_entities)

        # last_chapter is stamped here, not asked of the model: the response
        # contract no longer carries the field, and a value a model volunteers
        # anyway is its copy of the example, not an observation.
        ch = chapter_number if isinstance(chapter_number, int) and chapter_number > 0 else 0
        for cat in new_entities:
            for key, val in new_entities[cat].items():
                if isinstance(val, dict):
                    val["last_chapter"] = ch

        if return_note_updates:
            # Two-pass books do all their entity work here: pass 2 is
            # translate-only, so this is the pass that can revise notes — and it
            # runs before pass 2 builds its prompt, so an approved change is
            # already in the glossary pass 2 is given.
            if notes_are_historic and (parsed or {}).get("note_updates"):
                self.logger.info(
                    "note_updates: ignored — this chapter is being retranslated behind "
                    "the note timeline, so its view of the notes is out of date")
            note_updates = [] if notes_are_historic else self.validate_note_updates(
                (parsed or {}).get("note_updates"), book_id, old_entities, ch or chapter_number,
                gendered_categories=gendered_categories)
            # Footnote candidates are unaffected by the note rewind: they
            # describe what is on the page, not what the glossary said.
            footnote_candidates = self.validate_footnote_candidates(
                (parsed or {}).get("footnote_candidates"), "\n".join(chapter_text)
            ) if footnote_section else None
            return new_entities, note_updates, footnote_candidates

        return new_entities

    def translate_chapter(self, chapter_text, book_id=None, stream=True, progress_callback=None, chapter_number=None, json_fix_callback=None, retranslation_reason=None, pass2_only=False, chapter_title=None, should_cancel=None, chapter_instructions=None):
        """
        Translate a chapter of text using the configured LLM.

        Args:
            chapter_text (list of str): The chapter's text content split into lines.
            book_id (int, optional): Book ID for loading book-specific prompt templates.
            stream (bool): Whether to use streaming output.
            progress_callback (callable, optional): Callback for chunk progress updates.
            chapter_number (int, optional): Known chapter number, injected into the system prompt.
            retranslation_reason (str, optional): Free-text reason for retranslating an
                existing chapter. Appended to the system prompt so the model knows what
                the previous attempt got wrong.
            chapter_instructions (str, optional): Per-chapter instructions from the
                queue row, appended to every chunk's system prompt.

        Returns:
            dict: A dictionary containing the translated chapter data.
        """
        # Unique session ID for this translation run (groups all chunks together)
        session_id = str(uuid.uuid4())

        # Strip common scraping artifacts from the last line
        if chapter_text and chapter_text[-1].strip() == '(本章完)':
            chapter_text = chapter_text[:-1]

        # Initialize current_chapter to a default value
        current_chapter = 0
        total_input_chars = 0
        total_output_tokens = 0
        average_ratio = 1.0
        book_prompt_template = None
        source_language = 'zh'
        book_info = None
        if book_id:
            book_prompt_template = self.entity_manager.get_book_prompt_template(book_id)
            book_info = self.entity_manager.get_book(book_id)
            if book_info:
                source_language = book_info.get('source_language', 'zh') or 'zh'

        # Optional trad→simp preprocessing — runs before the AI sees the source so
        # entity matching and prompt generation work against canonical (simplified) text.
        # Applies the trad_to_simp module only. Idempotent: if the source was already
        # converted in add_to_queue, this is a no-op.
        chapter_text = apply_source_module(book_info, chapter_text, "trad_to_simp",
                                           self.config, self.logger)

        provider, model_name = self.config.get_client(self.config.translation_model)
        mcp_kwargs = self._mcp_tools_kwargs(provider, book_info, chapter_number)
        omit_similar = self._research_replaces_similar(mcp_kwargs)
        self.logger.debug(f"Using translation model: {self.config.translation_model}")
        self.logger.debug(f"Provider initialized: {provider.provider_name}")
        self.logger.debug(f"translate_chapter called with text of {len(chapter_text)} lines")

        # Handle empty input
        if not chapter_text:
            self.logger.warning("Empty text provided for translation. Nothing to translate.")
            # One query, two top-level dicts — mirrors the pair of independent
            # .copy() calls this used to make off the shared cache.
            empty_entities = self.entity_manager.get_entities_snapshot(book_id)
            return {
                "end_object": {"title": "Empty Chapter", "chapter": 0, "content": [], "entities": {}},
                "new_entities": {},
                "totally_new_entities": {},
                "old_entities": empty_entities,
                "real_old_entities": dict(empty_entities),
                "current_chapter": 0,
                "total_char_count": 0
            }

        total_char_count = sum(len(line) for line in chapter_text)

        # Per-run entity snapshot, scoped to this book. Deliberately NOT the shared
        # entity_manager.entities cache: that holds one book at a time, so a
        # concurrent job on another book would swap this chapter's glossary out
        # mid-translation. This dict belongs to this run alone.
        old_entities = self.entity_manager.get_entities_snapshot(book_id)
        # Ensure all categories for this book exist in the dict
        if book_id:
            for cat in self.entity_manager.get_book_categories(book_id):
                old_entities.setdefault(cat, {})
        else:
            for cat in DEFAULT_CATEGORIES:
                old_entities.setdefault(cat, {})

        # Point-in-time notes: retranslating chapter N must see the notes as they
        # read at N, not the ones later chapters wrote. No-op for a new chapter.
        notes_are_historic = self.apply_historic_notes(old_entities, book_id, chapter_number)

        real_old_entities = old_entities
        self.logger.debug(f"translate_chapter: old_entities keys={list(old_entities.keys())}, book_id={book_id}")

        # Calculate chunks count, ensuring at least 1 chunk
        max_chars = self.config.get_max_chars(self.config.translation_model)
        chunks_count = max(1, math.ceil(total_char_count / max_chars))

        # Split the text into chunks for the LLM if necessary due to output token limits
        split_text = list(self.split_by_n(chapter_text, chunks_count))

        self.logger.debug(f"Text split into {len(split_text)} chunks")

        if len(split_text) == 0:
            self.logger.error("Error: Text was split into 0 chunks. This should never happen.")
            # Create a single chunk with the entire text as a fallback
            split_text = [chapter_text]
            self.logger.debug("Created fallback chunk with entire text")

        # Generate the initial system prompt (for chunk 1). total_chunks lets the
        # prompt tell the model which chunk it is translating when split > 1.
        _mode = 'translate_only' if pass2_only else 'full'
        book_categories = self.entity_manager.get_book_categories(book_id) if book_id else None
        gendered_categories = self.entity_manager.get_book_gendered_categories(book_id) if book_id else None
        # Footnote-candidate collection for books that scan inline. Resolved once
        # for the whole chapter: the prompt is rebuilt per chunk, and the
        # already-footnoted lookup is two queries. "" when the book scans on
        # ingest instead, or not at all.
        footnote_section = "" if pass2_only else self._inline_footnote_section(
            book_info, chapter_text, chapter_number)
        recent_summaries = self._recent_chapter_summaries(book_id, chapter_number)
        system_prompt = self.generate_system_prompt(chapter_text, old_entities,
                                               book_prompt_template=book_prompt_template, provider=provider,
                                               chapter_number=chapter_number, source_language=source_language,
                                               retranslation_reason=retranslation_reason, mode=_mode,
                                               chapter_title=chapter_title, gendered_categories=gendered_categories,
                                               book=book_info, chunk_index=1, total_chunks=len(split_text),
                                               footnote_section=footnote_section,
                                               chapter_instructions=chapter_instructions,
                                               recent_summaries=recent_summaries,
                                               omit_similar=omit_similar)

        if len(split_text) > 1:
            self.logger.info(f"Input text is {total_char_count} characters. Splitting text into {len(split_text)} chunks.")

        # Load token ratio for progress estimation (once, before the chunk loop)
        average_ratio = self.entity_manager.get_token_ratio(book_id)

        end_object = {}

        self.logger.debug("Initializing totally_new_entities")
        totally_new_entities = {}
        self.entity_manager.save_json_file(self._debug_prompt_path(book_id), system_prompt)

        self.logger.debug(f"About to process {len(split_text)} chunks")
        for chunk_index, chunk in enumerate(split_text, 1):
            # Cooperative cancellation point — between chunks the job stops cleanly
            # (raising TranslationCancelled) rather than billing the next chunk.
            self._check_cancel(should_cancel)
            self.logger.debug(f"Processing chunk {chunk_index} of {len(split_text)}")
            if progress_callback:
                progress_callback({"chunk": chunk_index, "total": len(split_text), "phase": "start"})
            chunk_str = "\n".join(chunk)
            user_text = "Translate the following into English: \n" + chunk_str
            receipt = getattr(self, "receipt", None)
            if receipt:
                from copy import deepcopy
                from db.recovery import digest
                signature = digest(self.config.translation_model, system_prompt, user_text, _mode)
                saved = receipt.data.get(f"chunk-{chunk_index}")
            reused = receipt and saved and saved["signature"] == signature
            if not reused:
                total_input_chars += len(chunk_str)
                if receipt:
                    receipt.save(f"Translating chunk {chunk_index} of {len(split_text)}")
            if reused:
                # combine_json_chunks mutates its first argument. Keep receipts immutable.
                parsed_chunk = deepcopy(saved["reply"])
                self.logger.info(f"Reusing validated chunk {chunk_index}")
            elif stream:
                print(f"\nTranslating chunk {chunk_index} of {len(split_text)}")

                expected_tokens = len(chunk_str) * average_ratio
                print(f"Based on {len(chunk_str)} input characters * {average_ratio:.2f} (our historic average ratio) we expect {expected_tokens:.0f} tokens.")

                # Get progress bar width based on terminal size
                terminal_width = 80
                try:
                    import shutil
                    terminal_width = shutil.get_terminal_size().columns
                except Exception:
                    pass
                progress_width = min(50, terminal_width - 30)

                MAX_STREAM_RETRIES = 2
                parsed_chunk = None
                attempt = 0
                max_attempt = MAX_STREAM_RETRIES

                while attempt <= max_attempt:
                    self._check_cancel(should_cancel)
                    if attempt > 0:
                        print(f"🔄 Retrying chunk {chunk_index} (attempt {attempt + 1}/{max_attempt + 1})...")

                    # A genuine connection error consumes a retry from the
                    # MAX_STREAM_RETRIES budget. A 529 "Overloaded" does not:
                    # the service is saturated, so the inner loop waits a
                    # configurable interval and re-streams without burning a
                    # retry, looping until the service recovers.
                    connection_failed = False
                    while True:
                        self._check_cancel(should_cancel)
                        response_text = ""
                        chunk_count = 0
                        start_time = time.time()
                        call_start_time = time.time()
                        repetition_detected = False
                        overloaded = None
                        session_limited = None
                        chunk_finish_reason = None

                        response_stream = None
                        try:
                            response_stream = provider.chat_completion(
                                messages=[
                                    {
                                        "role": "system",
                                        "content": system_prompt
                                    },
                                    {
                                        "role": "user",
                                        "content": user_text
                                    }
                                ],
                                model=model_name,
                                temperature=1,
                                top_p=1,
                                response_format=self._entity_response_format(
                                    _mode, book_categories, gendered_categories,
                                    note_updates=(not pass2_only) and getattr(self.config, 'entity_note_updates', True),
                                    footnote_candidates=bool(footnote_section)),
                                stream=True,
                                **mcp_kwargs,
                            )

                            # Process streaming response
                            for stream_chunk in response_stream:
                                content = provider.get_streaming_content(stream_chunk)
                                if content:
                                    response_text += content
                                    chunk_count += 1

                                    # Mid-stream cancellation: abort the in-flight
                                    # stream as soon as the user cancels instead of
                                    # waiting for the whole chunk to finish.
                                    if chunk_count % 10 == 0:
                                        self._check_cancel(should_cancel)

                                    # Estimate tokens from response length (~4 chars per token for English + JSON)
                                    token_count = len(response_text) // 4

                                    # Check for repetition loop every 20 chunks
                                    if (self.repetition_guard
                                            and chunk_count % 20 == 0
                                            and self._detect_repetition(response_text)):
                                        print(f"\n⚠️  Repetition loop detected at ~{token_count} tokens. Aborting stream...")
                                        repetition_detected = True
                                        break

                                    # Update progress display every 10 chunks
                                    if chunk_count % 10 == 0:
                                        elapsed = time.time() - start_time
                                        tokens_per_second = token_count / elapsed if elapsed > 0 else 0
                                        completion_percentage = min(100, (token_count / expected_tokens) * 100) if expected_tokens > 0 else 0
                                        filled = int(completion_percentage / 100 * progress_width)
                                        progress_bar = "█" * filled + "░" * (progress_width - filled)
                                        print(f"\r[{progress_bar}] {token_count}/{int(expected_tokens)} tokens ({completion_percentage:.1f}%) - {elapsed:.1f}s elapsed", end="")
                                        if progress_callback:
                                            progress_callback({
                                                "chunk": chunk_index,
                                                "total": len(split_text),
                                                "phase": "translating",
                                                "token_count": token_count,
                                                "expected_tokens": int(expected_tokens),
                                                "percent": round(completion_percentage, 1),
                                                "tokens_per_second": round(tokens_per_second, 1),
                                                "elapsed": round(elapsed, 1),
                                            })

                                # Capture provider finish_reason when surfaced on stream chunks
                                # (OpenAI/DeepSeek choices[0].finish_reason, Gemini candidates[0].finish_reason).
                                _choices = getattr(stream_chunk, "choices", None)
                                if _choices:
                                    _fr = getattr(_choices[0], "finish_reason", None)
                                    if _fr:
                                        chunk_finish_reason = str(_fr)
                                _cands = getattr(stream_chunk, "candidates", None)
                                if _cands:
                                    _fr = getattr(_cands[0], "finish_reason", None)
                                    if _fr:
                                        _fr_name = getattr(_fr, "name", str(_fr))
                                        if _fr_name and _fr_name != "FINISH_REASON_UNSPECIFIED":
                                            chunk_finish_reason = _fr_name

                                # Check if stream is complete
                                if provider.is_stream_complete(stream_chunk):
                                    break

                            # Some providers surface a 529 — or a session-limit
                            # notice — as plain assistant text rather than
                            # raising. Detect both before treating it as output.
                            if looks_session_limited(response_text):
                                session_limited = response_text
                            elif looks_overloaded(response_text):
                                overloaded = "529 Overloaded"

                        except TranslationCancelled:
                            raise
                        except SessionLimitError as e:
                            session_limited = e
                        except OverloadedError as e:
                            overloaded = e
                        except Exception as e:
                            classified = isinstance(e, ClassifiedProviderError)
                            if not classified and looks_session_limited(str(e), strict=False):
                                session_limited = e
                            elif not classified and looks_overloaded(str(e), strict=False):
                                overloaded = e
                            else:
                                print(f"\n⚠️  Connection error on chunk {chunk_index}: {e}")
                                self.logger.error(f"Connection error during chunk {chunk_index} (attempt {attempt + 1}): {e}")
                                self.entity_manager.log_api_call(
                                    session_id=session_id, book_id=book_id, chapter_number=chapter_number,
                                    chunk_index=chunk_index, total_chunks=len(split_text),
                                    system_prompt=system_prompt, user_prompt=user_text, response_text="",
                                    model_name=model_name, provider=provider.provider_name,
                                    duration_ms=int((time.time() - call_start_time) * 1000),
                                    success=0, attempt=attempt,
                                )
                                if attempt < max_attempt and not isinstance(e, CLISetupError):
                                    connection_failed = True
                                    break
                                raise
                        finally:
                            # Stop the provider's process/connection before any
                            # retry or cancellation propagates: an abandoned
                            # stream (repetition break, cancel, error) must not
                            # keep running beside its replacement. Closing a
                            # stream that already finished is a no-op.
                            _close = getattr(response_stream, "close", None)
                            if callable(_close):
                                try:
                                    _close()
                                except Exception as close_err:
                                    self.logger.debug(f"Closing stream for chunk {chunk_index} failed: {close_err}")

                        if session_limited is not None:
                            self._sleep_for_session_limit(session_limited, progress_callback, chunk_index, should_cancel=should_cancel)
                            continue

                        if overloaded is not None:
                            self._sleep_for_overload(overloaded, progress_callback, chunk_index, should_cancel=should_cancel)
                            continue

                        break  # streamed without an overload / session limit

                    if connection_failed:
                        attempt += 1
                        continue  # consume one retry from the outer budget

                    print("")
                    visible_token_count = len(response_text) // 4
                    stream_usage = getattr(response_stream, "usage", None) or {}
                    stream_finish_reason = getattr(response_stream, "finish_reason", None) or chunk_finish_reason
                    prompt_tokens = int(stream_usage.get("prompt_tokens") or 0)
                    reported_completion = int(stream_usage.get("completion_tokens") or 0)
                    logged_completion = reported_completion or visible_token_count
                    total_tokens = int(stream_usage.get("total_tokens") or 0) or (prompt_tokens + logged_completion)
                    cached_tokens = int(
                        stream_usage.get("cached_tokens")
                        or stream_usage.get("cache_read_input_tokens")
                        or 0
                    )
                    # Keep progress-bar ratio calibration based on visible streamed
                    # text so reasoning/thinking tokens billed by the provider don't
                    # skew future expected_tokens estimates.
                    total_output_tokens += visible_token_count
                    tok_label = "Output tokens" if reported_completion else "Output tokens (est)"
                    cache_note = (
                        f", Prompt tokens: {prompt_tokens} (cached: {cached_tokens}, {100.0 * cached_tokens / prompt_tokens:.0f}%)"
                        if prompt_tokens > 0 else ""
                    )
                    self.logger.info(
                        f"Chunk {chunk_index}/{len(split_text)} attempt {attempt + 1} - "
                        f"Input chars: {len(chunk_str)}, {tok_label}: {logged_completion}, "
                        f"Ratio: {visible_token_count / max(1, len(chunk_str)):.2f}{cache_note}"
                    )

                    # Log the API call to the database
                    self.entity_manager.log_api_call(
                        session_id=session_id, book_id=book_id, chapter_number=chapter_number,
                        chunk_index=chunk_index, total_chunks=len(split_text),
                        system_prompt=system_prompt, user_prompt=user_text,
                        response_text=response_text,
                        model_name=model_name, provider=provider.provider_name,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=logged_completion,
                        total_tokens=total_tokens,
                        duration_ms=int((time.time() - call_start_time) * 1000),
                        success=0 if (repetition_detected or not response_text.strip()) else 1,
                        attempt=attempt,
                        **usage_extras(stream_usage),
                    )

                    if repetition_detected and attempt < max_attempt:
                        attempt += 1
                        continue  # retry the chunk

                    # Empty response — treat as a transient failure and retry
                    if not response_text.strip():
                        self.logger.warning(f"Empty response on chunk {chunk_index} (attempt {attempt + 1})")
                        if attempt < max_attempt:
                            print(f"\n⚠️  Empty response on chunk {chunk_index}. Retrying...")
                            attempt += 1
                            continue
                        # Last attempt — fall through to JSON parse with empty string
                        # (don't substitute a fake string that masks the real problem)

                    print("\rTranslation complete. Parsing response...                 ")

                    # Parse the completed response
                    try:
                        parsed_chunk = provider.validate_json_response(response_text)
                    except json.JSONDecodeError as e:
                        outcome, recovered = self._recover_unparseable_chunk(
                            response_text, attempt, max_attempt,
                            chunk_index, len(split_text), progress_callback,
                            finish_reason=stream_finish_reason)
                        if outcome == 'parsed':
                            parsed_chunk = recovered
                        elif outcome == 'retry':
                            attempt += 1
                            continue  # consumes a retry from the outer budget; no modal
                        elif json_fix_callback:
                            fix_action = None
                            while True:
                                fix_result = json_fix_callback(
                                    raw_response=response_text,
                                    chunk_index=chunk_index,
                                    total_chunks=len(split_text),
                                    chunk_text=chunk_str,
                                )
                                fix_action = fix_result.get("action")
                                if fix_action == "abort":
                                    raise Exception("Translation aborted by user")
                                elif fix_action == "retry":
                                    break
                                elif fix_action == "fix":
                                    try:
                                        parsed_chunk = json.loads(fix_result["json"])
                                        break
                                    except json.JSONDecodeError:
                                        response_text = fix_result["json"]
                                        continue
                            if fix_action == "retry":
                                # User explicitly requested a retry: grant a fresh attempt.
                                attempt += 1
                                max_attempt = max(max_attempt, attempt)
                                continue
                            # "fix" falls through with parsed_chunk set
                        else:
                            dbg_path = os.path.join(self.config.script_dir, "logs", "json_fail_debug.txt")
                            print(f"Failed to parse JSON. Writing response to {dbg_path}")
                            try:
                                os.makedirs(os.path.dirname(dbg_path), exist_ok=True)
                                with open(dbg_path, 'w', encoding='utf-8') as f:
                                    f.write(str(response_text))
                            except OSError:
                                pass
                            print(f"Error: {e}")
                            raise
                    break  # parsed successfully — exit attempt loop
            else:
                self.logger.debug(f"Processing chunk {chunk_index} of {len(split_text)}")
                chunk_str = "\n".join(chunk)
                user_text = "Translate the following into English: \n" + chunk_str
                self.logger.debug(f"About to call {self.config.translation_model} with chunk {chunk_index} of {len(split_text)}")

                MAX_RETRIES = 2
                parsed_chunk = None
                attempt = 0
                max_attempt = MAX_RETRIES
                while attempt <= max_attempt:
                    self._check_cancel(should_cancel)
                    if attempt > 0:
                        print(f"🔄 Retrying chunk {chunk_index} (attempt {attempt + 1}/{max_attempt + 1})...")
                    call_start_time = time.time()
                    try:
                        response = self._chat_completion_overload_aware(
                            provider,
                            progress_callback=progress_callback,
                            should_cancel=should_cancel,
                            messages=[
                                {
                                    "role": "system",
                                    "content": system_prompt
                                },
                                {
                                    "role": "user",
                                    "content": user_text
                                }
                            ],
                            model=model_name,
                            temperature=1,
                            top_p=1,
                            response_format=self._entity_response_format(
                                _mode, book_categories, gendered_categories,
                                note_updates=(not pass2_only) and getattr(self.config, 'entity_note_updates', True),
                                footnote_candidates=bool(footnote_section)),
                            **mcp_kwargs,
                        )
                        response_content = provider.get_response_content(response)
                        usage = response.get("usage", {}) if isinstance(response, dict) else {}
                        total_output_tokens += usage.get("completion_tokens") or (len(response_content or "") // 4)
                        self.entity_manager.log_api_call(
                            session_id=session_id, book_id=book_id, chapter_number=chapter_number,
                            chunk_index=chunk_index, total_chunks=len(split_text),
                            system_prompt=system_prompt, user_prompt=user_text,
                            response_text=response_content,
                            model_name=model_name, provider=provider.provider_name,
                            prompt_tokens=usage.get("prompt_tokens", 0),
                            completion_tokens=usage.get("completion_tokens", 0),
                            total_tokens=usage.get("total_tokens", 0),
                            duration_ms=int((time.time() - call_start_time) * 1000),
                            success=1, attempt=attempt,
                            **usage_extras(usage),
                        )
                        parsed_chunk = provider.validate_json_response(response_content)
                        break
                    except json.JSONDecodeError as e:
                        nonstream_finish = None
                        if isinstance(response, dict):
                            choices = response.get("choices") or []
                            if choices and isinstance(choices[0], dict):
                                nonstream_finish = choices[0].get("finish_reason")
                        outcome, recovered = self._recover_unparseable_chunk(
                            response_content, attempt, max_attempt,
                            chunk_index, len(split_text), progress_callback,
                            finish_reason=nonstream_finish)
                        if outcome == 'parsed':
                            parsed_chunk = recovered
                            break
                        if outcome == 'retry':
                            attempt += 1
                            continue  # consumes a retry from the budget; no modal
                        if json_fix_callback:
                            fix_action = None
                            while True:
                                fix_result = json_fix_callback(
                                    raw_response=response_content,
                                    chunk_index=chunk_index,
                                    total_chunks=len(split_text),
                                    chunk_text=chunk_str,
                                )
                                fix_action = fix_result.get("action")
                                if fix_action == "abort":
                                    raise Exception("Translation aborted by user")
                                elif fix_action == "retry":
                                    break
                                elif fix_action == "fix":
                                    try:
                                        parsed_chunk = json.loads(fix_result["json"])
                                        break
                                    except json.JSONDecodeError:
                                        response_content = fix_result["json"]
                                        continue
                            if fix_action == "retry":
                                attempt += 1
                                max_attempt = max(max_attempt, attempt)
                                continue
                            # "fix" falls through with parsed_chunk set
                            break
                        else:
                            dbg_path = os.path.join(self.config.script_dir, "logs", "json_fail_debug.txt")
                            print(f"Failed to parse JSON. Writing response to {dbg_path}")
                            try:
                                os.makedirs(os.path.dirname(dbg_path), exist_ok=True)
                                with open(dbg_path, 'w', encoding='utf-8') as f:
                                    f.write(str(response_content))
                            except OSError:
                                pass
                            print(f"Error: {e}")
                            raise
                    except TranslationCancelled:
                        raise
                    except Exception as e:
                        self.logger.error(f"Connection error during chunk {chunk_index} (attempt {attempt + 1}): {e}")
                        self.entity_manager.log_api_call(
                            session_id=session_id, book_id=book_id, chapter_number=chapter_number,
                            chunk_index=chunk_index, total_chunks=len(split_text),
                            system_prompt=system_prompt, user_prompt=user_text, response_text="",
                            model_name=model_name, provider=provider.provider_name,
                            duration_ms=int((time.time() - call_start_time) * 1000),
                            success=0, attempt=attempt,
                        )
                        if attempt < max_attempt and not isinstance(e, CLISetupError):
                            print(f"⚠️  Connection error: {e}. Retrying...")
                            attempt += 1
                        else:
                            raise
            
            if parsed_chunk is None:
                # Attempt loop exhausted without a parsable response (e.g. the
                # user chose "retry" on the final attempt). Fail cleanly instead
                # of letting the None reach combine_json_chunks as a TypeError.
                raise Exception(
                    f"Chunk {chunk_index}/{len(split_text)}: retries exhausted "
                    f"without a valid translation response.")

            self.normalize_reply_metadata(parsed_chunk)
            if receipt and not reused and parsed_chunk.get("content"):
                receipt.checkpoint(f"chunk-{chunk_index}", dict(signature=signature, reply=parsed_chunk),
                                   f"Validated chunk {chunk_index} of {len(split_text)}")
            self.logger.info(f"Translation of chunk {chunk_index} complete.")
            self.logger.debug(f"API call completed for chunk {chunk_index}")

            # Prefer an explicitly supplied chapter_number over the model's
            # self-reported chapter (the static worked example always shows
            # chapter 3 for prefix caching); only fall back to chunk 1's field
            # when no chapter_number was supplied.
            if chunk_index == 1:
                if isinstance(chapter_number, int) and not isinstance(chapter_number, bool) and chapter_number > 0:
                    current_chapter = chapter_number
                else:
                    current_chapter = parsed_chunk.get('chapter', current_chapter)

            end_object = self.combine_json_chunks(end_object, parsed_chunk, current_chapter)

            if pass2_only:
                # Pass-2 of two-pass: entities were finalized in pass-1, so don't
                # accumulate anything new. The model is also instructed not to
                # emit an 'entities' field, but if it does, drop it on the floor.
                end_object['entities'] = {}
            else:
                # Find new entities in this chunk and record them in totally_new_entities as a running total
                new_entities_this_chunk = self.entity_manager.find_new_entities(real_old_entities, end_object['entities'])
                totally_new_entities = self.entity_manager.combine_json_entities(totally_new_entities, new_entities_this_chunk)

                # Update old_entities with the newly processed chunk's combined entities
                old_entities = self.entity_manager.combine_json_entities(old_entities, end_object['entities'])

            # Regenerate the system prompt for the next chunk to maintain consistency
            # (both single-pass and pass2_only need updated chunk_index + previous_summary).
            if chunk_index < len(split_text):
                system_prompt = self.generate_system_prompt(chapter_text, old_entities, do_count=False,
                                                           book_prompt_template=book_prompt_template, provider=provider,
                                                           chapter_number=chapter_number, source_language=source_language,
                                                           mode=_mode, chapter_title=chapter_title,
                                                           gendered_categories=gendered_categories, book=book_info,
                                                           chunk_index=chunk_index + 1, total_chunks=len(split_text),
                                                           previous_summary=end_object.get('summary', ''),
                                                           footnote_section=footnote_section,
                                                           retranslation_reason=retranslation_reason,
                                                           chapter_instructions=chapter_instructions,
                                                           recent_summaries=recent_summaries,
                                                           omit_similar=omit_similar)
        
        self.logger.debug("Finished processing all chunks")

        # last_chapter is code-owned. The model is no longer asked for it, and
        # chunk 1's entities never went through combine_json_chunks' stamping —
        # so settle every entity on the chapter number this run ended up with
        # (it can be model-detected from chunk 1, after that chunk parsed).
        for _cat_entities in (end_object.get('entities') or {}).values():
            if isinstance(_cat_entities, dict):
                for _val in _cat_entities.values():
                    if isinstance(_val, dict):
                        _val["last_chapter"] = current_chapter

        if total_input_chars > 0:
            ratio = total_output_tokens / total_input_chars
            self.logger.info(f"Chapter completion - Total input chars: {total_input_chars}, Total output tokens: {total_output_tokens}, Overall ratio: {ratio:.2f}")
            self.entity_manager.update_token_ratio(book_id, total_input_chars, total_output_tokens)
        
        # Check for duplicate entities based on translation value (only warn loudly
        # when a newly-added entity introduces or participates in the collision;
        # pre-existing glossary aliases are logged at debug to avoid log spam).
        # Pass real_old_entities so collisions between a newly introduced entity
        # and an existing glossary entry are still caught even when the model
        # omits already-known entities from reply["entities"].
        self._check_for_translation_duplicates(
            end_object['entities'],
            new_entities=totally_new_entities,
            existing_entities=real_old_entities,
        )
        
        # Build new_entities from the categories relevant to this book
        categories = self.entity_manager.get_book_categories(book_id) if book_id else DEFAULT_CATEGORIES
        ent_data = end_object.get('entities', {})
        new_entities = {cat: ent_data.get(cat, {}) for cat in categories}
        # Also include any extra categories the LLM may have returned
        for cat in ent_data:
            if cat not in new_entities:
                new_entities[cat] = ent_data[cat]

        # Reconcile illustration markers: guarantee every ⟦IMG:…⟧ from the source
        # survives into the translated content (the model may have dropped or
        # mangled them despite the prompt instruction).
        end_object['content'] = self.reconcile_illustration_markers(
            chapter_text, end_object.get('content', [])
        )

        # Proposed revisions to notes on entities the book already knows. Validated
        # against the pre-run snapshot, so the model can only touch what it was shown.
        # Suppressed when the notes were rewound: this run only saw the glossary as
        # it read back then, so an update from it would regress notes that later
        # chapters have already moved on, and would land out of order in the
        # history that makes the rewind possible in the first place.
        if notes_are_historic and end_object.get('note_updates'):
            self.logger.info(
                "note_updates: ignored — this chapter is being retranslated behind "
                "the note timeline, so its view of the notes is out of date")
        note_updates = [] if (pass2_only or notes_are_historic) else self.validate_note_updates(
            end_object.get('note_updates'), book_id, real_old_entities, current_chapter,
            gendered_categories=gendered_categories)

        return {
            "end_object": end_object,
            "new_entities": new_entities,
            "totally_new_entities": totally_new_entities,
            "old_entities": old_entities,
            "real_old_entities": real_old_entities,
            "current_chapter": current_chapter,
            "total_char_count": total_char_count,
            "note_updates": note_updates,
            # None = the model never opened the channel (so the chapter is not
            # recorded as scanned); [] = it looked and found nothing.
            "footnote_candidates": self.validate_footnote_candidates(
                end_object.get('footnote_candidates'), "\n".join(chapter_text)
            ) if footnote_section else None,
        }

    def reconcile_illustration_markers(self, source_lines, translated_lines):
        """Ensure the translated content carries exactly the source's image markers.

        The source array is the ground truth: it holds every ⟦IMG:id⟧ marker in
        known order. The model may drop, mangle, duplicate, or reorder them. This:
          1. Repairs lightly-mangled markers (e.g. 【IMG:..】, [IMG:..], inline) for
             ids that exist in the source, isolating each onto its own line.
          2. If the resulting marker sequence already matches the source, keeps the
             model's positions (the common happy path).
          3. Otherwise strips all markers and re-inserts the source set in order,
             positioning each proportionally to where it sat in the source — so
             presence and ordering are guaranteed even when the model diverged.

        Returns the (possibly rewritten) translated line list. No-op for chapters
        with no illustrations.
        """
        from illustrations import (
            markers_in, parse_marker, parse_marker_lenient, make_marker,
            MARKER_RE_LENIENT,
        )

        ground_truth = markers_in(source_lines)
        if not ground_truth:
            return translated_lines

        known = set(ground_truth)

        # 1. Normalize: split any clean/known-mangled markers onto their own lines.
        norm = []
        for line in (translated_lines or []):
            if not isinstance(line, str):
                norm.append(line)
                continue
            if parse_marker(line):
                norm.append(line.strip())
                continue
            # Look for embedded / mangled markers whose id is a real source id.
            segments = []
            last = 0
            for m in MARKER_RE_LENIENT.finditer(line):
                mid = m.group(1).lower()
                if mid not in known:
                    continue
                before = line[last:m.start()]
                if before.strip():
                    segments.append(before.strip())
                segments.append(make_marker(mid))
                last = m.end()
            if not segments:
                norm.append(line)
                continue
            tail = line[last:]
            if tail.strip():
                segments.append(tail.strip())
            norm.extend(segments)

        present = markers_in(norm)
        if present == ground_truth:
            return norm  # happy path — model preserved everything

        self.logger.warning(
            f"Illustration marker mismatch: source has {ground_truth}, "
            f"translation had {present}. Reconciling."
        )

        # 2. Strip all markers, then re-insert the ground-truth set by position.
        stripped = [l for l in norm if not (isinstance(l, str) and parse_marker(l))]
        src_marker_idx = [i for i, l in enumerate(source_lines)
                          if isinstance(l, str) and parse_marker(l)]
        S = max(1, len(source_lines))
        T = len(stripped)

        targets = []
        for k, mid in enumerate(ground_truth):
            s_idx = src_marker_idx[k] if k < len(src_marker_idx) else S
            t = int(round((s_idx / S) * T))
            t = max(0, min(t, T))
            targets.append((t, k, mid))
        targets.sort(key=lambda x: (x[0], x[1]))

        result = list(stripped)
        for offset, (t, _k, mid) in enumerate(targets):
            result.insert(t + offset, make_marker(mid))
        return result

    def _check_for_translation_duplicates(self, entities_dict, new_entities=None, existing_entities=None):
        """
        Check for duplicate translations across different categories or within the same category
        and log warnings for manual review.

        When ``new_entities`` is supplied, collisions between two already-existing
        glossary aliases (e.g. 魏大人 / 魏縣令 -> Magistrate Wei) are logged at
        DEBUG rather than WARNING on every chapter they co-occur in.

        When ``existing_entities`` is also supplied, ``translation_map`` is seeded
        from the existing glossary so collisions between a newly introduced entity
        and a pre-existing entity are still caught even when the model only emits
        new entities in ``entities_dict``.

        Args:
            entities_dict (dict): Dictionary of entities organized by category
            new_entities (dict, optional): Newly discovered entities this chapter
            existing_entities (dict, optional): Pre-run glossary snapshot
        """
        new_keys = None
        if new_entities is not None:
            new_keys = set()
            for cat_ents in new_entities.values():
                if isinstance(cat_ents, dict):
                    new_keys.update(cat_ents.keys())

        # Create a mapping of translations to their sources, optionally seeded
        # with pre-existing glossary entries (never warning on pre-existing pairs).
        translation_map = {}
        if existing_entities:
            for category, entities in existing_entities.items():
                if not isinstance(entities, dict):
                    continue
                for key, data in entities.items():
                    if not isinstance(data, dict):
                        continue
                    translation = data.get('translation', '')
                    if translation and translation not in translation_map:
                        translation_map[translation] = (category, key)

        for category, entities in entities_dict.items():
            if not isinstance(entities, dict):
                continue
            for key, data in entities.items():
                if not isinstance(data, dict):
                    continue
                translation = data.get('translation', '')
                if not translation:
                    continue

                if translation in translation_map:
                    # Found a duplicate translation (skip self-match against seeded existing_entities)
                    prev_category, prev_key = translation_map[translation]
                    if prev_key == key:
                        continue
                    log_fn = (
                        self.logger.warning
                        if (new_keys is None or key in new_keys or prev_key in new_keys)
                        else self.logger.debug
                    )
                    log_fn(f"Duplicate translation '{translation}' found:")
                    log_fn(f"  - {prev_category}: {prev_key}")
                    log_fn(f"  - {category}: {key}")
                else:
                    # Add this translation to the map
                    translation_map[translation] = (category, key)

