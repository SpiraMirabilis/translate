"""Shared translation research configuration (no MCP SDK dependency)."""
import json
import re
import time
from typing import Optional
from urllib.parse import urlsplit, urlunsplit
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from prompt_contract import split_static_prefix

MCP_SERVER_NAME = "t9"
RESEARCH_SCOPE_VERSION = 1
RESEARCH_TOOLS = (
    "t9_search_entities", "t9_list_entities", "t9_grep_book",
    "t9_get_chapter_summaries", "t9_get_chapter", "t9_entity_context",
    "t9_notes_as_of", "t9_search_chapters", "t9_get_book",
)
_reachable_cache = {}


class ResearchCompatibilityError(RuntimeError):
    """Reachable research service cannot enforce the required access limits."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def scope_number(value):
    """Positive decimal IDs only; reject bools, floats and ambiguous strings."""
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]+", str(value)):
        raise ValueError("Research requires a positive book and chapter number")
    number = int(value)
    if number < 1:
        raise ValueError("Research requires a positive book and chapter number")
    return number


def valid_research_config(tools):
    try:
        scope_number(tools.get("book_id"))
        scope_number(tools.get("chapter_number"))
        url = urlsplit(tools.get("url", ""))
        return (url.scheme in ("http", "https") and bool(url.hostname)
                and not url.username and not url.password and not url.query and not url.fragment)
    except (AttributeError, TypeError, ValueError):
        return False


def _mcp_reachable(url):
    """Verify the configured server is read-only and enforces research scope.

    A TCP connection alone also succeeds against an old or full-access server.
    Probe its health contract, with a short timeout and a brief per-URL cache.
    Connection failures return False; incompatible responses raise so an upgrade
    cannot silently disable existing research. Never follow redirects.
    """
    now = time.monotonic()
    cached = _reachable_cache.get(url)
    if cached and now - cached[1] < 30:
        if isinstance(cached[0], ResearchCompatibilityError):
            raise cached[0]
        return cached[0]
    ok = False
    incompatibility = ResearchCompatibilityError(
        "Research MCP service is incompatible: expected read_only=true and "
        f"research_scope_version={RESEARCH_SCOPE_VERSION}. Restart the read-only "
        "MCP service after upgrading T9, then retry translation.")
    try:
        parsed = urlsplit(url)
        health = urlunsplit((parsed.scheme, parsed.netloc, "/health", "", ""))
        request = Request(health, headers={"Accept": "application/json"})
        with build_opener(_NoRedirect).open(request, timeout=0.5) as response:
            if response.geturl() == health:
                data = json.loads(response.read(4096))
                ok = (data.get("ok") is True and data.get("read_only") is True
                      and data.get("research_scope_version") == RESEARCH_SCOPE_VERSION)
        if not ok:
            ok = incompatibility
    except HTTPError as e:
        # 5xx (service restarting/overloaded) is temporarily unreachable, not
        # a version incompatibility that should fail translation.
        if e.code < 500:
            ok = incompatibility
    except (ValueError, TypeError, AttributeError):
        ok = incompatibility
    except OSError:
        pass
    _reachable_cache[url] = (ok, now)
    if isinstance(ok, ResearchCompatibilityError):
        raise ok
    return ok


def mcp_tools_static_section(tools: dict) -> str:
    """The addendum without anything chapter-specific, so a system prompt that
    carries it stays byte-identical across a book's chapters (and therefore
    cacheable). Pair it with ``mcp_tools_chapter_note`` in the user message."""
    return mcp_tools_section({**tools, "chapter_number": None}, split=True)


def mcp_tools_chapter_note(tools: dict) -> str:
    """The chapter-specific half of the addendum, for the user message."""
    ch = tools.get("chapter_number")
    if not ch:
        return ""
    try:
        n = int(ch)
    except (TypeError, ValueError):
        n = 0
    summaries = (f' For t9_get_chapter_summaries, chapters="<{n}" gives everything so far '
                 f'and "{max(1, n - 20)}-{n - 1}" a recent range.' if n > 1 else "")
    return (
        "\n\n---\n\nRESEARCH SCOPE FOR THIS CHAPTER:\n\n"
        f"You are on chapter {ch}. Pass chapter={ch} to t9_notes_as_of so notes read "
        f"as of this chapter.{summaries} Do not read chapters after chapter {ch}."
    )


# Introduces the per-chapter sections when they travel in the user message.
CHAPTER_CONTEXT_HEADER = (
    "CONTEXT FOR THIS CHAPTER\n\n"
    "The sections from here down to the final divider continue your instructions "
    "for this one chapter: reference material and directions, not text to "
    "translate. Where the instructions refer to the PRE-TRANSLATED ENTITIES block "
    "or to recent chapter summaries, they mean the ones here."
)


def cli_prompt_parts(system_prompt: str, user_prompt: str, mcp_tools: Optional[dict] = None,
                     tools_suffix: str = "") -> tuple:
    """``(system, user)`` as a CLI provider should send them.

    A CLI's system prompt is one cache block: if a single byte of it changes,
    the whole prompt is billed again at the cache-write rate. So the per-chapter
    tail of a translation prompt moves into the user message and the system
    prompt keeps only what is the same for every chapter of the book. Prompts
    without a per-chapter tail are returned as before.
    """
    static, dynamic = split_static_prefix(system_prompt)
    if not dynamic:
        if mcp_tools:
            system_prompt = (system_prompt or "") + mcp_tools_section(mcp_tools) + tools_suffix
        return system_prompt or "", user_prompt
    if mcp_tools:
        static += mcp_tools_static_section(mcp_tools) + tools_suffix
        dynamic = dynamic.rstrip() + mcp_tools_chapter_note(mcp_tools)
    user = (CHAPTER_CONTEXT_HEADER + "\n\n---\n\n" + dynamic.rstrip()
            + "\n\n---\n\n" + user_prompt)
    return static, user


def mcp_tools_section(tools: dict, split: bool = False) -> str:
    """System-prompt addendum telling the model which book it is on and that it
    is welcome to look things up. The per-book prompt carries only the chapter
    number, so without this the model could not pass book_id.

    ``split`` words it for a prompt whose per-chapter sections follow in the
    user message instead of sitting above the addendum."""
    book_id = tools.get("book_id")
    title = tools.get("book_title") or ""
    # What the model is doing in this book; translation is the default caller.
    task = tools.get("task") or "translating"
    ch = tools.get("chapter_number")
    where = f"chapter {ch}" if ch else "the current chapter"
    lookups = max(1, int(tools.get("max_turns") or 8) - 1)
    notes_hint = (f"pass chapter={ch} so they read as of this chapter" if ch
                  else "pass the current chapter so they read as of it")
    try:
        n = int(ch)
    except (TypeError, ValueError):
        n = 0
    summaries_hint = (f' (chapters="<{n}" for everything so far, or a range such as '
                      f'"{max(1, n - 20)}-{n - 1}")' if n > 1 else "")
    above = "" if split else " above"
    # Without the "similar" bucket nothing shows the model that a new name
    # has relatives in the glossary, so finding them becomes its job.
    similar_note = (
        "- PRE-TRANSLATED ENTITIES carries no \"similar\" bucket here. Before you "
        "render a NEW name or term that shares a surname, title, place word or "
        "other distinctive part with something this book would already have named "
        "(a relative of a known character, a branch of a known sect, another rank "
        "on a known ladder), search t9_search_entities for the shared part and "
        "match the established rendering. Combine the parts for several new terms "
        "into one regex search. This is the main reason to make a lookup.\n"
    ) if tools.get("similar_omitted") else ""
    if split and not ch:
        where = "the chapter named in the user message"
        notes_hint = "pass that chapter so they read as of it"
    # A caller whose task does not fit "You are <task> book_id=..., chapter N"
    # (a judge scoped to the chapter before the one it grades) words its own.
    intro = tools.get("intro") or f'You are {task} book_id={book_id} ("{title}"), {where}.'
    return (
        "\n\nRESEARCH TOOLS (read-only):\n"
        f"{intro} You have tools "
        "that look up this book's own records when genuinely needed for accuracy "
        "or continuity with earlier chapters. Each lookup round replays the full "
        "prompt, so most chapters need 0-1 lookups — only call a tool when there "
        "is real ambiguity (an unlisted variant/alias, a callback to an earlier "
        f"arc beyond any recent summaries{above}, a recurring phrase whose "
        "established wording is unclear, or pronoun/title ambiguity). When you "
        "need more than one lookup, issue independent tool calls in parallel in "
        "the same turn rather than one per turn.\n"
        "- t9_search_entities / t9_list_entities: the glossary within this "
        f"chapter boundary. When PRE-TRANSLATED ENTITIES is provided{above}, its "
        "\"exact\" bucket already includes every exact glossary match from the "
        "supplied chapter text — do not search for terms already in \"exact\" "
        "or speculatively check clearly brand-new names. Search here when "
        "looking for a variant, alias, shortened/full name, related term, or "
        "whenever the supplied glossary may not cover a term. "
        "Gender and category reflect current truth; renderings stay consistent "
        "book-wide. Notes use T9's existing point-in-time history, including "
        "legacy notes. Filter by category when useful.\n"
        f"{similar_note}"
        "- t9_get_book: this book's metadata and entity categories (rarely "
        "needed when already supplied in the prompt).\n"
        "- t9_search_chapters: search earlier source and translated chapter text.\n"
        "- t9_grep_book: how an earlier chapter rendered a recurring phrase, form of "
        "address, rank or title (field=\"both\" to see source and translation).\n"
        "- t9_get_chapter_summaries: short plot summaries of earlier chapters"
        f"{summaries_hint} — use when you need earlier arc context beyond any "
        f"recent summaries already included{above}, to find who a returning "
        "character is, where an earlier event happened, or which chapter to open "
        "with t9_get_chapter.\n"
        "- t9_get_chapter / t9_entity_context: what happened in an event the text "
        "refers back to, or how a term was used before.\n"
        f"- t9_notes_as_of: character and entity notes; {notes_hint}.\n"
        "- The tools are already scoped to this book; there is no book_id to pass. "
        f"Do not read chapters after {where}.\n"
        f"- At most {lookups} lookups per response.\n"
        "- If research is unavailable, finish using the supplied text and glossary.\n"
        "- Make any lookups BEFORE writing your answer, and write nothing else: your "
        "final message must be the response in the required format and nothing more."
    )
