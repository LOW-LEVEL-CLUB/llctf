"""Background task for updating scoreboards."""

import logging
from typing import TYPE_CHECKING

import aiohttp
import discord
from config import GUILD_ID
from db.ctf_repository import CTFRepository
from discord.ext import tasks
from services.scoreboard_service import ScoreboardService
from services.site_sync import is_connected

_log = logging.getLogger(__name__)
_ctf_repo = CTFRepository()

if TYPE_CHECKING:
    from main import CTFBot


def create_scoreboard_updater(client: "CTFBot") -> tasks.Loop:
    """Create the scoreboard updater task.

    Args:
        client: The Discord bot client.

    Returns:
        The configured task loop.
    """
    scoreboard_service = ScoreboardService()

    @tasks.loop(minutes=5, reconnect=True)
    async def scoreboard_updater() -> None:
        """Periodically update the scoreboard for all running CTFs."""
        await client.wait_until_ready()

        guild = client.get_guild(GUILD_ID)
        if not guild:
            return

        for ctf in filter(is_connected, _ctf_repo.find_active()):
            try:
                await scoreboard_service.update(guild, ctf)
            except (aiohttp.ClientError, discord.HTTPException, TimeoutError) as err:
                _log.info("Couldn't update the scoreboard of %s: %s", ctf["name"], err)

    return scoreboard_updater
