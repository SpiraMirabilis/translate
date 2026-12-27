"""
Web-based UserInterface implementation.

Runs the existing translation pipeline (from ui.py) in a background thread,
communicating with the frontend via its Job / the JobHub WebSocket.
"""
import sys
import os
from urllib.parse import quote as _urlquote
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ui import UserInterface
from typing import Dict, List, Optional


def _urlencode(s):
    return _urlquote(str(s), safe='')


class WebInterface(UserInterface):
    """
    Implements the UserInterface abstract class for the web GUI.

    Key differences from CLI:
    - get_input() returns pre-loaded text from job_manager (no argparse)
    - review_entities() pauses via threading.Event and waits for frontend
    - display_results() sends final output via WebSocket
    - progress_callback hooks into TranslationEngine chunk progress
    """

    def __init__(self, translator, entity_manager, logger, job_manager):
        super().__init__(translator, entity_manager, logger)
        self.job_manager = job_manager

        # Translation settings (can be overridden per-request)
        self.stream = True            # Streaming enabled — progress_callback fires every 10 tokens
        self.no_review = False        # Entity review enabled
        self.two_pass = False         # Two-pass mode (entity review BEFORE translation)
        self.no_clean = False         # Auto-clean generic nouns before review
        self.save_as_draft = False    # Save new chapters unpublished (publish manually)
        self.silent_notifications = True
        self.cleaning_model = None
        self.output_format = "text"
        self.book_info = None

        # Progress callback wired to job_manager
        self.progress_callback = self.job_manager.on_progress

        # JSON fix callback — pauses translation on parse failure
        self.json_fix_callback = self._handle_json_fix

        # Cooperative cancel predicate — the engine polls this between/mid chunks.
        self.should_cancel = self.job_manager.is_cancelled

    # ------------------------------------------------------------------
    # Abstract method implementations
    # ------------------------------------------------------------------

    def prepare_receipt(self, settings, resume=None, fresh=False):
        from db.recovery import Receipt
        if self.entity_manager.backend.name != "sqlite":
            return
        job = self.job_manager
        queue_id = (getattr(self, "_current_queue_item", None) or {}).get("id")
        self.receipt = Receipt(self.entity_manager, job.book_id, job.chapter_number,
                               job.pending_text, settings, queue_id, resume, fresh)
        self.translator.receipt = self.receipt

    def run_translation(self):
        try:
            return super().run_translation()
        except BaseException as exc:
            from db.recovery import interrupted
            interrupted(self, exc)
            raise

    def get_input(self) -> List[str]:
        """
        Return pre-loaded text from job_manager and set book context.
        Called once by run_translation() for a single-chapter job.
        """
        self.book_id = self.job_manager.book_id
        self.chapter_number = self.job_manager.chapter_number
        self.chapter_title = getattr(self.job_manager, 'chapter_title', None)
        return self.job_manager.pending_text

    def display_results(self, results: dict, book_info=None) -> None:
        """Send the completed translation to the frontend via WebSocket."""
        content = results.get("content", [])
        # Ensure content is a list of strings
        if isinstance(content, str):
            content = content.splitlines()

        # Resolve book name for activity log
        book_name = None
        if self.job_manager.book_id:
            book = self.entity_manager.get_book(self.job_manager.book_id)
            if book:
                book_name = book.get("title")

        ch = results.get("chapter", 1)
        self.job_manager.send_message_sync({
            "type": "translation_complete",
            "content": content,
            "title": results.get("title", ""),
            "chapter": ch,
            "summary": results.get("summary", ""),
            "book_id": self.job_manager.book_id,
            "book_name": book_name,
        })
        self.job_manager.log_activity(
            type='complete',
            message=f'{book_name or "Translation"} — Chapter {ch} complete.',
            book_id=self.job_manager.book_id, chapter=ch, book_name=book_name,
        )
        summary = results.get("summary", "")
        if summary:
            self.job_manager.log_activity(type='info', message=f'Synopsis: {summary}')
        self.job_manager.last_result = results

    def review_entities(self, entities: Dict, untranslated_text, phase: str = 'post',
                        note_updates: List[Dict] = None) -> Dict:
        """
        Pause translation and send new entities to the frontend for review.
        Filters duplicates and existing entities, optionally auto-cleans generic
        (non-proper-noun) entities, then blocks until the user submits.

        `phase` is 'post' (default — single-pass, review after translation) or
        'pre' (two-pass mode — review before translation begins). The phase is
        included in the `entity_review_needed` WebSocket message so the modal
        can show context-appropriate copy.

        `note_updates` are the model's proposed revisions to the note and/or the
        gender of entities the book already knows. They ride the same handshake but
        a separate list — the entity filters below exist to drop known entities,
        which is exactly what such an update is about. Approved ones are left on
        self.reviewed_note_updates.
        """
        from db.recovery import digest
        receipt = getattr(self, "receipt", None)
        if receipt:
            signature = digest(entities, untranslated_text, note_updates)
            previous = receipt.data.get(phase)
            if previous and previous["signature"] == signature:
                self.reviewed_note_updates = previous["notes"]
                return previous["choices"]
            receipt.save("Waiting for glossary review")
        note_updates = list(note_updates or [])
        # With review off the caller applies them directly; nothing to decide here.
        if getattr(self, 'no_review', False):
            return {}

        # Filter out entities already in the DB and cross-category duplicates
        has_entities = any(entities.get(cat, {}) for cat in entities)
        if has_entities:
            self._filter_existing_entities(entities)
            has_entities = any(entities.get(cat, {}) for cat in entities)
            if not has_entities and not note_updates:
                self.reviewed_note_updates = []
                return {}

        # Auto-clean non-proper nouns before review (unless disabled)
        if has_entities and not getattr(self, 'no_clean', False):
            # (note updates are never auto-cleaned — they name entities the book
            # already accepted, so the proper-noun classifier has no say)
            self.job_manager.send_message_sync({
                "type": "progress",
                "phase": "cleaning",
                "chunk": 0,
                "total": 0,
            })
            cleaned_count = self._auto_clean_new_entities(entities)
            if cleaned_count > 0:
                self._log_cleaned_entities()
                has_entities = any(entities.get(cat, {}) for cat in entities)
                if not has_entities and not note_updates:
                    self.reviewed_note_updates = []
                    return {}

        serializable = _make_serializable(entities)

        # Final guard: if nothing remains to decide after all filtering, skip review
        count = sum(len(v) for v in serializable.values() if isinstance(v, dict))
        if count == 0 and not note_updates:
            self.reviewed_note_updates = []
            return {}

        if isinstance(untranslated_text, list):
            context = "\n".join(untranslated_text)
        else:
            context = str(untranslated_text)

        book_id = self.job_manager.book_id
        gendered_categories = (
            self.entity_manager.get_book_gendered_categories(book_id) if book_id else ['characters']
        )
        # Resolve entity ids once, here, so the frontend can send a decision back
        # without the untranslated key having to survive a round trip.
        note_payload = []
        for upd in note_updates:
            entity_id = upd.get("entity_id") or self.entity_manager.get_entity_id(
                book_id, upd["untranslated"], upd.get("category"))
            note_payload.append({**upd, "entity_id": entity_id})

        self.job_manager.await_prompt("review", {
            "advice_model": getattr(self.translator.config, "advice_model", None),
            "entities": serializable, "context": context, "phase": phase,
            "gendered_categories": gendered_categories,
            "note_updates": note_payload,
        })
        self.job_manager.send_message_sync({
            "type": "entity_review_needed",
            "entities": serializable,
            "context": context,
            "phase": phase,
            "gendered_categories": gendered_categories,
            "note_updates": note_payload,
        })

        bits = []
        if count:
            bits.append(f'{count} new entit{"y" if count == 1 else "ies"}')
        if note_payload:
            n_gender = sum(1 for u in note_payload if u.get("new_gender"))
            n_note = sum(1 for u in note_payload if u.get("new_note"))
            parts = []
            if n_note:
                parts.append(f'{n_note} note change{"" if n_note == 1 else "s"}')
            if n_gender:
                parts.append(f'{n_gender} gender correction{"" if n_gender == 1 else "s"}')
            bits.append(" and ".join(parts) if parts else
                        f'{len(note_payload)} entity change'
                        f'{"" if len(note_payload) == 1 else "s"}')
        self.job_manager.log_activity(
            type='entity_review',
            message=f'{" and ".join(bits)} found — review required.',
        )

        # Block until user submits (or timeout)
        result = self.job_manager.wait_for_review() or {}
        self._check_cancelled()

        # Split the reply: entity edits are the return value (unchanged contract),
        # note decisions are left for the caller to apply.
        self.reviewed_note_updates = self._resolve_note_decisions(
            note_payload, result.get("note_updates") if isinstance(result, dict) else None)
        if isinstance(result, dict) and "note_updates" in result:
            result = {k: v for k, v in result.items() if k != "note_updates"}
        if receipt:
            receipt.checkpoint(phase, dict(signature=signature, choices=result,
                                          notes=self.reviewed_note_updates), "Review approved")
        return result

    def _resolve_note_decisions(self, proposed: List[Dict], decisions) -> List[Dict]:
        """Merge the user's note-update decisions with what the model proposed.

        decisions is {entity_id or untranslated: {"note": str, "gender": str,
        "rejected": bool}}. A proposal the reply doesn't mention is kept (Approve
        accepts everything on screen, matching how entity rows work); one marked
        rejected is dropped; one whose note or gender was changed on screen is
        attributed to the human who changed it.

        A cleared gender is honoured as "don't correct it" rather than as a write
        of NULL: blanking the field in the panel is how you decline the gender
        half of an entry while keeping the note half.
        """
        if decisions is None:
            # Skip Review, or a client too old to know about the field: leave the
            # notes alone rather than applying changes nobody looked at.
            return []
        if not isinstance(decisions, dict):
            return list(proposed)

        approved = []
        for upd in proposed:
            decision = decisions.get(str(upd.get("entity_id")))
            if decision is None:
                decision = decisions.get(upd.get("untranslated"))
            if decision is None:
                approved.append(upd)
                continue
            if not isinstance(decision, dict):
                approved.append(upd)
                continue
            if decision.get("rejected") or decision.get("deleted"):
                continue
            resolved, human = dict(upd), False

            edited_note = decision.get("note")
            if isinstance(edited_note, str) and edited_note.strip() and \
                    edited_note.strip() != (upd.get("new_note") or ""):
                resolved["new_note"] = edited_note.strip()
                human = True

            if "gender" in decision:
                chosen = decision.get("gender")
                chosen = chosen.strip().lower() if isinstance(chosen, str) else None
                if chosen != (upd.get("new_gender") or None):
                    # Blanked on screen (or switched to a different value) — either
                    # way the human decided it, not the model.
                    resolved["new_gender"] = chosen or None
                    human = True

            if not resolved.get("new_note") and not resolved.get("new_gender"):
                continue  # everything in the entry was declined
            if human:
                resolved["author"] = "human"
            approved.append(resolved)
        return approved

    def _log_cleaned_entities(self):
        """Log cleaned (removed) entities to the activity log with add-entity links."""
        cleaned = getattr(self, '_cleaned_translations', {})
        cleaned_keys = getattr(self, '_cleaned_entity_keys', {})
        if not cleaned_keys:
            return

        book_id = self.job_manager.book_id
        entity_links = []
        for category, keys in cleaned_keys.items():
            for key in keys:
                translation = cleaned.get(key, '')
                params = f'add=1&untranslated={_urlencode(key)}&translation={_urlencode(translation)}&category={_urlencode(category)}'
                if book_id:
                    params += f'&book_id={book_id}'
                entity_links.append({
                    'name': key,
                    'label': f'{key} \u2192 {translation}' if translation else key,
                    'link': f'/entities?{params}',
                })

        self.job_manager.log_activity(
            type='entity_cleaned',
            message='Generic terms cleaned:',
            entities=entity_links,
        )

    def _jev_triage_conflict(self, book_id, book_title, chapter_number,
                             existing_title, existing_lines, new_title, new_lines):
        """Classify both sides of a chapter conflict with Jev.

        Returns ``(decision, jev)``: ``decision`` is "proceed" / "cancel" when
        the conflict was resolved automatically, else None; ``jev`` is the
        triage result to show in the conflict panel (None when triage is off).
        Every verdict is logged, acted on or not, for threshold calibration.
        """
        import chapter_triage
        if not chapter_triage.enabled():
            return None, None

        result = chapter_triage.triage(existing_title, existing_lines, new_title, new_lines)
        import jev_client
        who = result.get("label") or jev_client.label()
        if result.get("error"):
            self.logger.warning(
                f"{who} triage failed for book {book_id} ch{chapter_number}: {result['error']}")
            return None, result

        mode = chapter_triage.mode()
        ex, inc, decision = result["existing"], result["incoming"], result["decision"]
        self.logger.info(
            f"{who} triage book {book_id} ch{chapter_number}: "
            f"existing={ex['choice']}({ex['confidence']:.2f}) "
            f"incoming={inc['choice']}({inc['confidence']:.2f}) "
            f"threshold={result['threshold']:.2f} decision={decision} mode={mode} "
            f"p_existing={ex['probabilities']} p_incoming={inc['probabilities']}"
        )
        if mode != "auto" or not decision:
            return None, result

        if decision == "proceed":
            action = (f"existing chapter is solely an author's note/ad ({ex['confidence']:.2f}) "
                      f"and the incoming one is story ({inc['confidence']:.2f}) — overwriting")
        else:
            action = (f"incoming chapter is solely an author's note/ad ({inc['confidence']:.2f}) "
                      f"and the existing one is story ({ex['confidence']:.2f}) — skipping the queue item")
        self.job_manager.log_activity(
            type='info',
            message=f'Chapter {chapter_number} of "{book_title or book_id}" conflict resolved by {who}: {action}.',
            book_id=book_id, chapter=chapter_number, book_name=book_title,
        )
        self.job_manager.send_message_sync({
            "type": "chapter_conflict_auto_resolved",
            "book_id": book_id,
            "chapter_number": chapter_number,
            "decision": decision,
            "jev": result,
        })
        return decision, result

    def _gap_slide_target(self, book_id, chapter_number, jev=None):
        """The free slot a conflicting queue item should slide into, or None.

        Slides only on the narrowest evidence: chapter N+1 is neither saved nor
        queued, and the next item in this book's queue (by position, after the
        one in flight) is chapter N+2 -- so the incoming item sits exactly where
        the missing chapter belongs. A wider gap, no following item, or a
        pasted (unqueued) chapter all leave the decision to the user. An
        incoming side Jev confidently calls filler is never slid: an author's
        note must not be filed as the missing story chapter.
        """
        import settings_store
        if not settings_store.get("chapter_conflict_gap_slide", True):
            return None
        cqi = getattr(self, '_current_queue_item', None)
        if not isinstance(cqi, dict) or cqi.get('id') is None:
            return None
        if self._incoming_is_filler(jev):
            return None

        target = chapter_number + 1
        try:
            items = self.entity_manager.list_queue(book_id=book_id, include_processing=True)
            others = [i for i in items if i.get('id') != cqi['id']]
            if any(i.get('chapter_number') == target for i in others):
                return None
            pos = cqi.get('position')
            following = [i for i in others
                         if pos is None or (i.get('position') is not None and i['position'] > pos)]
            if not following or following[0].get('chapter_number') != chapter_number + 2:
                return None
            if self.entity_manager.get_chapter(book_id=book_id, chapter_number=target):
                return None
        except Exception as e:
            self.logger.error(f"Chapter conflict gap check failed: {e}")
            return None
        return target

    def _conflict_targets(self, book_id, chapter_number):
        """Where an out-of-sequence incoming chapter most likely belongs.

        A queue item whose number collides with an *older* chapter is usually a
        mislabelled continuation of the run, not part of that old chapter (book
        117, 2026-11-18: after 297 the next item claimed "290" and was appended
        to 290; it was 298). The anchor is the chapter this run saved last, or
        the book's highest saved chapter on a run's first item.

        Returns ``(append_target, next_number)``: the anchor chapter to offer as
        an append target, and anchor+1 to offer as a renumber when it is free
        (neither saved nor queued). Both None when the item is in sequence
        (anchor is N-1 or N, e.g. a retranslation run) -- then appending to N,
        the old behaviour, is the right default.
        """
        anchor = getattr(self, '_last_saved_chapter', None)
        if not isinstance(anchor, int) or anchor <= 0:
            try:
                anchor = self.entity_manager.max_translated_chapter(book_id)
            except Exception as e:
                self.logger.error(f"Chapter conflict: max_translated_chapter failed: {e}")
                anchor = None
        if not isinstance(anchor, int) or anchor <= 0 or anchor in (chapter_number, chapter_number - 1):
            return None, None

        next_number = anchor + 1
        try:
            cqi = getattr(self, '_current_queue_item', None) or {}
            if next_number == chapter_number or self.entity_manager.get_chapter(
                    book_id=book_id, chapter_number=next_number):
                next_number = None
            else:
                queued = self.entity_manager.list_queue(book_id=book_id, include_processing=True)
                if any(i.get('chapter_number') == next_number and i.get('id') != cqi.get('id')
                       for i in queued):
                    next_number = None
        except Exception as e:
            self.logger.error(f"Chapter conflict: next-number check failed: {e}")
            next_number = None
        return anchor, next_number

    @staticmethod
    def _incoming_is_filler(jev):
        """Jev confidently called the incoming side an author's note/ad."""
        if not jev or jev.get("error"):
            return False
        inc = jev.get("incoming") or {}
        return (inc.get("choice") == "filler"
                and inc.get("confidence", 0.0) >= jev.get("threshold", 1.0))

    def _sequence_slide_target(self, book_id, chapter_number, existing_lines, incoming_lines,
                               jev=None):
        """The chapter right after the one this run just saved, or None.

        A new (non-retranslation) queue item that collides with a stored chapter
        while the run is translating ahead of it is mislabelled: it belongs
        right after the chapter the run saved last (book 117, 2026-11-18: after
        297 the next item claimed "290"; it was 298). Retranslations always
        carry a ``retranslation_reason`` (the queue writes a generic one when
        none is typed), so its absence is what "new" means here.

        Never slides: a run's first item (nothing saved yet), a slot that is
        saved or queued, an incoming side Jev confidently calls filler, or an
        incoming text that shares most of its lines with the stored chapter --
        that is a revised repost of *that* chapter, not a new one.
        """
        import settings_store
        if not settings_store.get("chapter_conflict_gap_slide", True):
            return None
        cqi = getattr(self, '_current_queue_item', None)
        if not isinstance(cqi, dict) or cqi.get('id') is None:
            return None
        if (cqi.get('retranslation_reason') or '').strip():
            return None
        if not isinstance(getattr(self, '_last_saved_chapter', None), int):
            return None
        if self._incoming_is_filler(jev):
            return None

        from queue_sequence import is_repost
        if is_repost(incoming_lines, existing_lines):
            return None

        _anchor, next_number = self._conflict_targets(book_id, chapter_number)
        return next_number

    def _jump_slide_target(self, book_id, chapter_number):
        """The chapter right after the one this run just saved, or None.

        The mirror of the gap slide for a mislabel that skips *ahead* into a
        free number, where no conflict ever fires: the run saved A, the
        incoming item claims some N > A+1, A+1 is neither saved nor queued,
        and the next queued item (by position) is A+2 -- so the item sitting
        between A and A+2 is A+1 (book 205, 2026-12-15: after 1337 the source
        labelled ch1338 "第1343章"; it was saved as 1343 and the real 1343
        then stopped on a conflict).

        Never slides: a run's first item, a pasted chapter, a retranslation,
        a wider gap, or an item whose follower is not exactly A+2 (a real
        numbering jump in the source, 1361 -> 1367 -> 1368, stays put).
        """
        import settings_store
        if not settings_store.get("chapter_conflict_gap_slide", True):
            return None
        cqi = getattr(self, '_current_queue_item', None)
        if not isinstance(cqi, dict) or cqi.get('id') is None:
            return None
        if (cqi.get('retranslation_reason') or '').strip():
            return None
        anchor = getattr(self, '_last_saved_chapter', None)
        if not isinstance(anchor, int) or anchor <= 0 or chapter_number <= anchor + 1:
            return None
        pos = cqi.get('position')
        if pos is None:
            return None

        target = anchor + 1
        try:
            items = self.entity_manager.list_queue(book_id=book_id, include_processing=True)
            others = [i for i in items if i.get('id') != cqi['id']]
            if any(i.get('chapter_number') == target for i in others):
                return None
            following = sorted(
                (i for i in others if i.get('position') is not None and i['position'] > pos),
                key=lambda i: i['position'])
            if not following or following[0].get('chapter_number') != target + 1:
                return None
            if self.entity_manager.get_chapter(book_id=book_id, chapter_number=target):
                return None
        except Exception as e:
            self.logger.error(f"Chapter jump check failed: {e}")
            return None
        return target

    def _move_incoming(self, chapter_number):
        """Point this run (and its queue row) at ``chapter_number``."""
        cqi = getattr(self, '_current_queue_item', None)
        if cqi and cqi.get('id') is not None:
            if not self.entity_manager.update_queue_chapter_number(cqi['id'], chapter_number):
                raise RuntimeError("Could not renumber the incoming queue item")
            cqi['chapter_number'] = chapter_number
        self.chapter_number = self.job_manager.chapter_number = chapter_number

    def _slide_incoming(self, book_id, book_title, chapter_number, target, why=None,
                        collided=True):
        """Renumber the in-flight queue item to ``target`` and say so."""
        self._move_incoming(target)
        why = why or f'chapter {target} was missing and the next queued is {target + 1}'
        self.logger.info(
            f"Chapter {'conflict' if collided else 'jump'} book {book_id} ch{chapter_number}: "
            f"{why} — sliding the incoming item to {target}")
        lead = (f'Chapter {chapter_number} of "{book_title or book_id}" already exists'
                if collided else
                f'The incoming chapter of "{book_title or book_id}" claimed {chapter_number}')
        self.job_manager.log_activity(
            type='info',
            message=f'{lead}; {why}, so the incoming chapter was slid into {target}.',
            book_id=book_id, chapter=target, book_name=book_title,
        )
        self.job_manager.send_message_sync({
            "type": "chapter_conflict_auto_resolved",
            "book_id": book_id,
            "chapter_number": chapter_number,
            "decision": "slide",
            "new_chapter_number": target,
        })

    def check_chapter_conflict(self, chapter_text):
        """
        If a chapter with this (book_id, chapter_number) already exists and
        its source text differs, pause translation and ask the user how to
        resolve. Supported decisions: overwrite, append-and-retranslate, skip,
        renumber_existing (move existing chapter aside), renumber_new (move
        the incoming chapter to a different number).

        On "merge", the two sides are combined into one chapter at this number:
        `chapter_text` is mutated in place to contain the appended source (the
        whole incoming item, minus any duplicated prefix it shares with the
        existing source), and the existing chapter's already-translated lines are
        stashed in `self._merge_prefix`. The translation thread translates only
        that appended source; ui.py prepends the stashed existing source and
        translation at save time, so the old text is neither re-translated nor
        replaced.

        Renumber decisions cascade: if the chosen target number itself
        conflicts (renumber_new) the panel re-opens for the new number; if
        the renumber_existing target is occupied with different content the
        panel re-opens with an inline error so the user can pick again.

        First, whether or not anything collides, the jump slide: a new queue
        item claiming a number past the run's last save A, with A+1 free and
        A+2 queued next, is renumbered to A+1 (see `_jump_slide_target`).

        Before the panel opens, two automatic steps can settle it: Jev triage
        (one side is only an author's note/ad), then the gap slide (chapter N+1
        is free and the next queued item is N+2, so the incoming item is
        renumbered to N+1 -- see `_gap_slide_target`). Neither runs on a
        re-prompt after a bad renumber.

        Returns True to proceed, False if the user cancelled.
        """
        book_id = getattr(self, 'book_id', None)
        chapter_number = getattr(self, 'chapter_number', None)
        if not book_id or not isinstance(chapter_number, int) or chapter_number <= 0:
            return True

        # Resolve book title once for display
        book_title = None
        try:
            book = self.entity_manager.get_book(book_id=book_id)
            if book:
                book_title = book.get('title')
        except Exception:
            pass

        def _normalise(lines):
            return [str(line).strip() for line in lines if str(line).strip()]

        def _same_source(a, b):
            # The stored source may have had its heading moved to
            # chapters.source_heading while the incoming copy still carries it
            # (source_heading.py), so leading headings are ignored, as long as
            # there is text left on both sides to compare.
            if _normalise(a) == _normalise(b):
                return True
            from source_heading import drop_leading_headings
            a, b = _normalise(drop_leading_headings(list(a))), _normalise(drop_leading_headings(list(b)))
            return bool(a) and a == b

        error_message = None

        # Jump slide: the source labelled the next chapter with a number further
        # ahead (1337 saved, incoming "1343", next queued 1339 -> it's 1338).
        # Runs before the collision check because the claimed number is often
        # free, so no conflict would ever fire; a text that repeats the chapter
        # already stored at that number is left to the conflict path.
        slot = self._jump_slide_target(book_id, chapter_number)
        if slot is not None:
            stored = self.entity_manager.get_chapter(
                book_id=book_id, chapter_number=chapter_number)
            stored_lines = (stored or {}).get('untranslated') or []
            if isinstance(stored_lines, str):
                stored_lines = stored_lines.splitlines()
            incoming_lines = chapter_text.splitlines() if isinstance(chapter_text, str) else (chapter_text or [])
            from queue_sequence import is_repost
            if not (stored and (_same_source(stored_lines, incoming_lines)
                                or is_repost(incoming_lines, stored_lines))):
                self._slide_incoming(
                    book_id, book_title, chapter_number, slot,
                    why=(f'this run just saved chapter {slot - 1} and the next queued '
                         f'is {slot + 1}'),
                    collided=bool(stored))
                chapter_number = slot

        while True:
            existing = self.entity_manager.get_chapter(
                book_id=book_id, chapter_number=chapter_number)
            self._expected_chapter = existing
            if not existing:
                return True

            existing_untranslated = existing.get('untranslated') or []
            if isinstance(existing_untranslated, str):
                existing_untranslated = existing_untranslated.splitlines()

            new_untranslated = chapter_text or []
            if isinstance(new_untranslated, str):
                new_untranslated = new_untranslated.splitlines()

            if _same_source(existing_untranslated, new_untranslated):
                # Same source — legitimate retranslation, proceed silently.
                return True

            new_title = ''
            if isinstance(chapter_text, list) and chapter_text:
                first = str(chapter_text[0]).strip()
                new_title = first.lstrip('#').strip() if first.startswith('#') else first

            # Jev triage: when one side is confidently nothing but an author's
            # note / ad and the other is story, resolve without asking. Skipped
            # on a re-prompt after a bad renumber -- the user is already here.
            jev = None
            if not error_message:
                auto_decision, jev = self._jev_triage_conflict(
                    book_id, book_title, chapter_number,
                    existing.get('title') or '', existing_untranslated,
                    new_title, new_untranslated,
                )
                if auto_decision == "proceed":
                    return True
                if auto_decision == "cancel":
                    return False

                # Gap slide: the source mislabelled the chapter that belongs in
                # an unfilled slot right after this one (300 stored, incoming
                # "300", next queued 302 -> it's 301). Renumber and re-check.
                slot = self._gap_slide_target(book_id, chapter_number, jev)
                if slot is not None:
                    self._slide_incoming(book_id, book_title, chapter_number, slot)
                    chapter_number = slot
                    continue

                # Sequence slide: a new (non-retranslation) item colliding with
                # an older chapter belongs right after the one this run just
                # saved (297 saved, incoming "290" -> it's 298).
                slot = self._sequence_slide_target(
                    book_id, chapter_number, existing_untranslated, new_untranslated, jev)
                if slot is not None:
                    self._slide_incoming(
                        book_id, book_title, chapter_number, slot,
                        why=(f'it is a new chapter (no retranslation reason) and this run '
                             f'just saved chapter {slot - 1}'))
                    chapter_number = slot
                    continue

            payload = {
                "book_id": book_id,
                "chapter_number": chapter_number,
                "book_title": book_title,
                "existing_title": existing.get('title') or '',
                "existing_untranslated": existing_untranslated,
                "new_title": new_title,
                "new_untranslated": new_untranslated,
            }
            if jev:
                payload["jev"] = jev
            append_target, next_number = self._conflict_targets(book_id, chapter_number)
            if append_target is not None:
                payload["append_target"] = append_target
                payload["append_target_title"] = ''
                try:
                    tgt = self.entity_manager.get_chapter(
                        book_id=book_id, chapter_number=append_target)
                    payload["append_target_title"] = (tgt or {}).get('title') or ''
                except Exception:
                    pass
            if next_number is not None:
                payload["next_number"] = next_number
            if error_message:
                payload["error"] = error_message
                error_message = None

            self.job_manager.await_prompt("chapter_conflict", payload)
            self.job_manager.send_message_sync({
                "type": "chapter_conflict_needed",
                **payload,
            })
            self.job_manager.log_activity(
                type='info',
                message=(
                    f'Chapter {chapter_number} of "{book_title or book_id}" already exists with different '
                    f'source text — awaiting user decision.'
                ),
                book_id=book_id, chapter=chapter_number, book_name=book_title,
            )

            result = self.job_manager.wait_for_chapter_conflict()
            self._check_cancelled()
            decision = (result or {}).get("decision", "cancel")
            new_num = (result or {}).get("new_chapter_number")

            if decision == "merge" and isinstance(new_num, int) and new_num != chapter_number:
                # Append to a different chapter (normally the one this run saved
                # last -- see _conflict_targets). Move the incoming item there and
                # merge against that chapter's text instead.
                try:
                    target = self.entity_manager.get_chapter(
                        book_id=book_id, chapter_number=new_num) if new_num > 0 else None
                except Exception as e:
                    self.logger.error(f"Chapter conflict — get_chapter({new_num}) failed: {e}")
                    target = None
                if not target:
                    error_message = f"Chapter {new_num} does not exist — nothing to append to."
                    continue
                self._move_incoming(new_num)
                chapter_number = new_num
                self._expected_chapter = existing = target
                existing_untranslated = target.get('untranslated') or []
                if isinstance(existing_untranslated, str):
                    existing_untranslated = existing_untranslated.splitlines()

            if decision == "merge":
                # Combine both sides into ONE chapter at this number, no renumbering:
                # the incoming source is appended to the existing source, the incoming
                # text is translated, and its translation is appended to the existing
                # translation. The existing chapter is never re-translated or replaced
                # — it's stashed in `self._merge_prefix` and re-stitched in ui.py at
                # save time.
                #
                # Two shapes of incoming text land here, and only the boundary
                # differs:
                #   1. A re-fetched raw that now carries the old text PLUS more (the
                #      whole existing source appears, in order, as a prefix). Strip
                #      that duplicated prefix so the shared part isn't stored — and
                #      billed — twice.
                #   2. An independent continuation — part 2 of a split chapter, an
                #      author's note, a separately queued segment — that shares no
                #      lines with the existing text. Nothing to strip; the whole
                #      incoming item is the appended section.
                # Divergence is the *normal* case for (2), not an error: appending
                # only ever adds, so it can't destroy the existing chapter the way
                # the old full-replacement fallback did (book 69 lost story chapters
                # 134 and 179 that way, before this path stashed a prefix at all).
                existing_norm = _normalise(existing_untranslated)
                remainder = None
                matched = 0
                # A stored source may have had its heading moved off the text
                # (source_heading.py) while the incoming copy still opens with
                # it; that heading is not a divergence.
                from source_heading import is_source_heading
                skip_heading = bool(existing_norm) and not is_source_heading(existing_norm[0])
                for i, line in enumerate(new_untranslated):
                    s = str(line).strip()
                    if not s:
                        continue
                    if not matched and skip_heading and is_source_heading(s):
                        continue
                    if matched < len(existing_norm) and s == existing_norm[matched]:
                        matched += 1
                        if matched == len(existing_norm):
                            remainder = list(new_untranslated[i + 1:])
                            break
                    else:
                        break  # diverged — case (2): append the incoming item whole

                if remainder is None:
                    remainder = list(new_untranslated)
                    self.logger.info(
                        f"Merge chapter {chapter_number}: incoming text is not a continuation "
                        f"of the existing source; appending it whole.")
                elif not any(str(l).strip() for l in remainder):
                    # The incoming text was the existing source and nothing more —
                    # appending it would add nothing. Keep the chapter as-is.
                    self.job_manager.log_activity(
                        type='info',
                        message=(f'Chapter {chapter_number}: appended segment is empty — '
                                 f'keeping the existing chapter unchanged.'),
                        book_id=book_id, chapter=chapter_number, book_name=book_title,
                    )
                    return False

                self._merge_prefix = {
                    "untranslated": list(existing_untranslated),
                    "translated": list(existing.get('content') or []),
                    "title": existing.get('title') or '',
                    "summary": existing.get('summary') or '',
                }
                if isinstance(chapter_text, list):
                    chapter_text[:] = remainder
                return True

            if decision == "renumber_new":
                if not isinstance(new_num, int) or new_num < 1 or new_num == chapter_number:
                    error_message = "Pick a different positive chapter number."
                    continue
                # Move the incoming queue item to the new number and re-check.
                self._move_incoming(new_num)
                chapter_number = new_num
                continue

            if decision == "insert_shift":
                target = chapter_number + 1
                cqi = getattr(self, '_current_queue_item', None)
                try:
                    shifted = self.entity_manager.insert_queue_slot(book_id, target, cqi)
                except Exception as e:
                    error_message = f"Could not shift queue: {e}"
                    continue
                self.job_manager.log_activity(
                    type='info',
                    message=(
                        f'Shifted {shifted} queue item(s) up by 1 to make room at '
                        f'chapter {target}.'
                    ),
                    book_id=book_id, chapter=chapter_number, book_name=book_title,
                )
                self.chapter_number = self.job_manager.chapter_number = target
                if cqi:
                    cqi['chapter_number'] = target
                chapter_number = target
                continue

            if decision == "renumber_existing":
                if not isinstance(new_num, int) or new_num < 1 or new_num == chapter_number:
                    error_message = "Pick a different positive chapter number."
                    continue
                ok, reason = self.entity_manager.renumber_chapter(
                    book_id, chapter_number, new_num
                )
                if ok:
                    self._expected_chapter = None
                    # Existing chapter is out of the way; the queue item can
                    # proceed at the original chapter_number with no conflict.
                    return True
                if reason == "target_exists":
                    error_message = (
                        f"Chapter {new_num} already exists. Pick a different number "
                        f"or a different option."
                    )
                    continue
                error_message = f"Could not renumber existing chapter: {reason}"
                continue

            return decision == "proceed"

    def _handle_json_fix(self, raw_response, chunk_index, total_chunks, chunk_text):
        """Pause translation and send malformed JSON to the frontend for fixing.

        The modal stays open for up to JSON_FIX_TIMEOUT_SECONDS (default 300).
        If no human responds in that window, we default to retrying the chunk so
        unattended jobs never hang forever.
        """
        # Truncate source text for display
        display_text = chunk_text[:500] + ('…' if len(chunk_text) > 500 else '')

        try:
            timeout = max(0, int(os.getenv("JSON_FIX_TIMEOUT_SECONDS", "300")))
        except (TypeError, ValueError):
            timeout = 300

        payload = {
            "raw_response": raw_response or "",
            "chunk_index": chunk_index,
            "total_chunks": total_chunks,
            "chunk_text": display_text,
            "is_empty": not bool(raw_response and raw_response.strip()),
            "timeout_seconds": timeout,
        }
        self.job_manager.await_prompt("json_fix", payload)
        self.job_manager.send_message_sync({
            "type": "json_fix_needed",
            **payload,
        })

        self.job_manager.log_activity(
            type='json_fix',
            message=f'JSON parse failed on chunk {chunk_index}/{total_chunks} — fix required.',
        )

        result = self.job_manager.wait_for_json_fix(timeout=timeout)
        self._check_cancelled()

        if result.get("timed_out"):
            # No human acted in time — tell the frontend to dismiss the modal
            # and log the auto-retry fallback.
            self.job_manager.send_message_sync({"type": "json_fix_resolved"})
            self.job_manager.log_activity(
                type='json_fix',
                message=f'No response within {timeout}s — auto-retrying chunk {chunk_index}/{total_chunks}.',
            )

        return result

    def _fix_partial_translations(self, content, source_language='zh'):
        """Override to send a progress message before running repair."""
        self.job_manager.send_message_sync({
            "type": "progress",
            "phase": "repairing",
            "chunk": 0,
            "total": 0,
        })
        return super()._fix_partial_translations(content, source_language)


# ------------------------------------------------------------------
# Helper
# ------------------------------------------------------------------

def _make_serializable(obj):
    """Recursively convert an object to JSON-serializable form."""
    if isinstance(obj, dict):
        return {k: _make_serializable(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_make_serializable(i) for i in obj]
    return obj
