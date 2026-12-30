"""Settings that can be changed from Discord."""

from typing import Any

from config import DBNAME, MONGO

_collection = MONGO[DBNAME]["settings"]


def get_setting(name: str, default: Any = None) -> Any:
    """Get a setting, or the default if it was never changed."""
    document = _collection.find_one({"_id": name})
    return document["value"] if document else default


def save_setting(name: str, value: Any) -> None:
    """Save a setting."""
    _collection.update_one({"_id": name}, {"$set": {"value": value}}, upsert=True)
