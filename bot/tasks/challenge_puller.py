"""Background task that keeps the challenges in line with the CTF sites."""

import logging
from typing import TYPE_CHECKING

from config import GUILD_ID
from db.ctf_repository import CTFRepository
from discord.ext import tasks
from services.site_sync import is_connected, sync_quietly

_log = logging.getLogger(__name__)
_ctf_repo = CTFRepository()

if TYPE_CHECKING:
    from main import CTFBot


def create_challenge_puller_task(client: "CTFBot") -> tasks.Loop:
    """Create the task that syncs every running CTF with its site.

    Args:
        client: The Discord bot client.

    Returns:
        The configured task loop.
    """

    @tasks.loop(minutes=2, reconnect=True)
    async def challenge_puller() -> None:
        await client.wait_until_ready()
        guild = client.get_guild(GUILD_ID)
        if not guild:
            return
        for ctf in filter(is_connected, _ctf_repo.find_active()):
            try:
                await sync_quietly(guild, ctf)
            except Exception:
                # A problem with one CTF shouldn't stop the others.
                _log.exception("Couldn't sync %s", ctf["name"])

    return challenge_puller
