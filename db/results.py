"""Contracts at the storage, provider and HTTP boundaries."""

from typing import TypedDict


class ChapterSummary(TypedDict):
    id: int
    chapter: int
    title: str
    translation_date: str | None
    model: str | None
    published_at: str | None
    is_proofread: str | None


class FullChapter(ChapterSummary):
    book_id: int
    book_title: str
    untranslated: list[str]
    content: list[str]
    summary: str | None


class QueueClaim(TypedDict):
    id: int
    book_id: int
    chapter_number: int | None
    claimed_at: str
    content: list[str] | str
    title: str | None
    book_title: str
    source: str | None
    metadata: dict | None
    position: int
    created_date: str
    chapter_instructions: str | None
    retranslation_reason: str | None
