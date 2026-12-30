"""Reading lists of challenges sent by users."""

import json

from platforms.base import Challenge
from utils.html import parse_attachment


def parse_challenge_list(text: str) -> list[Challenge]:
    """Read the API response of a CTFd or rCTF site, or "category: name" lines.

    Args:
        text: The content of the file.

    Returns:
        The challenges found. Malformed ones are skipped.
    """
    text = text.strip()
    if text.startswith(("{", "[")):
        data = json.loads(text)
        items = data.get("data") if isinstance(data, dict) else data
        if not isinstance(items, list):
            return []
        return [
            Challenge(
                id=str(item["id"]) if item.get("id") is not None else "",
                name=str(item["name"]),
                category=str(item.get("category") or "Other"),
                description=str(item.get("description") or ""),
                value=_points(item),
                files=[
                    parse_attachment(file["url"], None)
                    for file in item.get("files") or []
                    if isinstance(file, dict) and isinstance(file.get("url"), str)
                ],
                solves=item.get("solves"),
                solved_by_me=item.get("solved_by_me") is True,
            )
            for item in items
            if isinstance(item, dict) and item.get("name")
        ]

    challenges = []
    for line in text.splitlines():
        category, separator, name = line.partition(":")
        if separator and category.strip() and name.strip():
            challenges.append(
                Challenge(id="", name=name.strip(), category=category, description="")
            )
    return challenges


def _points(item: dict) -> int | None:
    points = item.get("value", item.get("points"))
    return points if isinstance(points, int) else None
