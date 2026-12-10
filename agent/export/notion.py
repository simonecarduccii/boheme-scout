"""Shape artist cards as Notion database rows.

Produces the ``properties`` payload of the Notion "create page" API, ready to
be sent by whatever integration owns the credentials. This module performs no
network calls and never handles tokens.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ..cards import ArtistCard

_TEXT_LIMIT = 2000  # Notion rich_text content limit per item


def _title(value: str) -> dict[str, Any]:
    return {"title": [{"text": {"content": value[:_TEXT_LIMIT]}}]}


def _text(value: str) -> dict[str, Any]:
    return {"rich_text": [{"text": {"content": value[:_TEXT_LIMIT]}}] if value else []}


def _tags(values: Iterable[str]) -> dict[str, Any]:
    # Notion select option names cannot contain commas.
    return {"multi_select": [{"name": v.replace(",", " ")[:100]} for v in values]}


def to_notion_row(card: ArtistCard) -> dict[str, Any]:
    """Properties for one row of a database with the matching schema."""
    return {
        "Name": _title(card.name),
        "Medium": _tags(card.medium),
        "Themes": _tags(card.themes),
        "Area": {"select": {"name": card.area} if card.area else None},
        "Links": _text("\n".join(card.links)),
        "Primary link": {"url": card.links[0] if card.links else None},
        "Public contacts": _text("\n".join(card.public_contacts)),
        "Collaborations": _tags(card.collaborations),
        "Match reason": _text(card.match_reason),
        "Score": {"number": card.score},
    }


def to_notion_pages(cards: Iterable[ArtistCard], database_id: str | None = None) -> list[dict[str, Any]]:
    """Full page payloads; ``database_id`` is filled in by the caller's integration."""
    parent = {"database_id": database_id or "<DATABASE_ID>"}
    return [{"parent": parent, "properties": to_notion_row(card)} for card in cards]
