"""Request-local limits for translation research, separate from review access.

HTTP callers of the read-only research service must supply scope. Review over
stdio or the full server retains its existing trusted-client behavior. Headers
are supplied by T9, not model tool arguments; this is not remote authentication.
"""
from contextvars import ContextVar
from dataclasses import dataclass

from mcp.server.fastmcp.exceptions import ToolError

from research_tools import RESEARCH_TOOLS, scope_number


@dataclass(frozen=True)
class ResearchScope:
    book_id: int
    chapter: int


scope = ContextVar("t9_research_scope", default=None)


def request_scope(ctx, *, read_only):
    try:
        request = ctx.request_context.request
    except (ValueError, LookupError, AttributeError):
        request = None  # stdio/direct library review calls
    headers = request.headers if request is not None else {}
    marked = any(key in headers for key in ("x-t9-caller", "x-t9-book", "x-t9-chapter"))
    if not marked and not (read_only and request is not None):
        return None
    if not read_only or headers.get("x-t9-caller") != "translation":
        raise ToolError("Translation research requires the read-only server and scope headers")
    try:
        return ResearchScope(scope_number(headers.get("x-t9-book")),
                             scope_number(headers.get("x-t9-chapter")))
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


def verify_scope(current, db):
    """The boundary must identify a known book and stored or queued chapter."""
    if not db.get_book(current.book_id):
        raise ToolError("Research book scope could not be verified")
    with db._conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM chapters WHERE book_id = ? AND chapter_number = ? "
                    "UNION ALL SELECT 1 FROM queue WHERE book_id = ? AND chapter_number = ?",
                    (current.book_id, current.chapter, current.book_id, current.chapter))
        if cur.fetchone() is None:
            raise ToolError("Research chapter scope could not be verified")


def _scope_arg_chapter(value, *, allow_zero: bool = False):
    if allow_zero and not isinstance(value, bool) and str(value) == "0":
        return 0
    return scope_number(value)


def fill_book_id(current, arguments):
    """A research call that omits book_id means the book being translated.

    Only an absent (or null) book_id is filled; any value the model did send is
    still checked against the scope by check_call, so this never widens access.
    """
    arguments = dict(arguments or {})
    if current is not None and arguments.get("book_id") is None:
        arguments["book_id"] = current.book_id
    return arguments


def hide_book_id(tool):
    """The scoped listing of a tool: no book_id parameter.

    A translation session researches exactly one book, named by its headers, so
    the model is never offered the choice (fill_book_id supplies it). Review
    clients connect without scope headers and keep the full schema.
    """
    schema = dict(tool.inputSchema or {})
    props = dict(schema.get("properties") or {})
    if "book_id" not in props:
        return tool
    props.pop("book_id")
    schema["properties"] = props
    if "required" in schema:
        schema["required"] = [k for k in schema["required"] if k != "book_id"]
    return tool.model_copy(update={"inputSchema": schema})


def check_call(current, name, arguments, db):
    if current is None:
        return
    if name not in RESEARCH_TOOLS:
        raise ToolError("Tool is not available for translation research")
    try:
        book_id = scope_number((arguments or {}).get("book_id"))
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    if book_id != current.book_id:
        raise ToolError("Research book scope could not be verified")
    verify_scope(current, db)
    for key in ("chapter_number", "chapter", "as_of_chapter"):
        value = (arguments or {}).get(key)
        if value is not None:
            try:
                number = _scope_arg_chapter(value, allow_zero=(key in ("chapter", "as_of_chapter")))
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            if number > current.chapter:
                raise ToolError("Research cannot read future chapters")
    if (arguments or {}).get("current_notes"):
        raise ToolError("Current notes are unavailable for translation research")
