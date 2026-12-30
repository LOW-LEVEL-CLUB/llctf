"""Discord-specific utilities."""

import asyncio
import logging
from typing import Any, Coroutine, Optional

import discord
from constants import (
    DEFAULT_AUTO_ARCHIVE_DURATION,
    CategoryPrefixes,
    ChannelNames,
    Emojis,
)
from utils.formatting import sanitize_channel_name

_log = logging.getLogger(__name__)
_background_tasks: set[asyncio.Task] = set()


def in_background(coroutine: Coroutine[Any, Any, Any]) -> asyncio.Task:
    """Run a coroutine without waiting for it.

    Discord only allows two renames per channel every ten minutes, and discord.py sleeps
    through that limit, so nobody should have to wait for a rename.
    """

    async def run() -> None:
        try:
            await coroutine
        except discord.HTTPException as err:
            _log.warning("Background task failed: %s", err)

    task = asyncio.create_task(run())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


def get_ctf_channel(
    guild: discord.Guild, ctf: dict, channel_type: str
) -> Optional[discord.TextChannel]:
    """Get one of the channels listed in a CTF's guild_channels."""
    channel_id = ctf.get("guild_channels", {}).get(channel_type)
    return discord.utils.get(guild.text_channels, id=channel_id) if channel_id else None


def get_ctf_role(guild: discord.Guild, ctf: dict) -> Optional[discord.Role]:
    """Get the role associated with a CTF."""
    return discord.utils.get(guild.roles, id=ctf.get("guild_role"))


def get_ctf_category(
    guild: discord.Guild, ctf: dict
) -> Optional[discord.CategoryChannel]:
    """Get the category channel for a CTF."""
    return discord.utils.get(guild.categories, id=ctf.get("guild_category"))


def get_ctf_general_channel(
    guild: discord.Guild, ctf: dict
) -> Optional[discord.TextChannel]:
    """Get the general channel for a CTF."""
    return discord.utils.get(
        guild.text_channels,
        category_id=ctf.get("guild_category"),
        name=ChannelNames.GENERAL,
    )


async def get_challenge_thread(
    guild: discord.Guild, challenge: dict
) -> Optional[discord.Thread]:
    """Get the thread of a challenge, including when Discord archived it."""
    if thread := guild.get_thread(challenge["thread"]):
        return thread
    try:
        channel = await guild.fetch_channel(challenge["thread"])
    except (discord.NotFound, discord.Forbidden):
        return None
    return channel if isinstance(channel, discord.Thread) else None


async def get_challenge_category_channel(
    guild: discord.Guild, ctf_category_channel: discord.CategoryChannel, category: str
) -> discord.TextChannel:
    """Get the text channel of a challenge category, creating it if needed."""
    channel_name = sanitize_channel_name(category).strip("-")[:80] or "other"

    for prefix in CategoryPrefixes.ALL:
        if text_channel := discord.utils.get(
            ctf_category_channel.text_channels, name=f"{prefix}-{channel_name}"
        ):
            return text_channel

    return await guild.create_text_channel(
        name=f"{Emojis.ACTIVE}-{channel_name}",
        category=ctf_category_channel,
        default_auto_archive_duration=DEFAULT_AUTO_ARCHIVE_DURATION,
    )


def mention(guild: discord.Guild, username: str) -> str:
    """Turn a stored username into a mention, or its text if they left the server."""
    member = discord.utils.get(guild.members, name=username)
    return member.mention if member else discord.utils.escape_markdown(username)
