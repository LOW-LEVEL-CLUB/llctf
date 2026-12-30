"""Showing the CTF site's scoreboard on Discord."""

import asyncio
from datetime import datetime

import discord
from config import MAX_CONTENT_SIZE
from db.ctf_repository import CTFRepository
from platforms import PlatformCTX
from services.site_sync import get_platform
from utils.discord import get_ctf_channel
from utils.visualization import plot_scoreboard

_ctf_repo = CTFRepository()
TIMEOUT = 60


class ScoreboardService:
    """Service for managing CTF scoreboards."""

    async def update(self, guild: discord.Guild, ctf: dict) -> None:
        """Update the scoreboard channel of a connected CTF, if anything changed.

        Args:
            guild: The Discord guild.
            ctf: The CTF document.
        """
        channel = get_ctf_channel(guild, ctf, "scoreboard")
        ctx = PlatformCTX.from_credentials(dict(ctf["credentials"]))
        platform = get_platform(ctf).impl
        async with asyncio.timeout(TIMEOUT):
            teams = [team async for team in platform.pull_scoreboard(ctx)]
            me = await platform.get_me(ctx)
            standings = [[team.name, team.score] for team in teams]
            if not teams or channel is None or standings == ctf.get("standings"):
                return
            graph_data = await platform.pull_scoreboard_datapoints(ctx)

        rank = next((i for i, team in enumerate(teams, 1) if team == me), None)
        message = self.format(teams, me.name if me else None)
        graph = (
            discord.File(plot_scoreboard(graph_data), filename="scoreboard.png")
            if graph_data
            else None
        )
        # The bot is the only one who can write there.
        await channel.purge(limit=3)
        await channel.send(
            message, silent=True, **({"file": graph} if graph is not None else {})
        )
        _ctf_repo.update_by_id(
            ctf["_id"],
            {
                "$set": {
                    "standings": standings,
                    "rank": rank,
                    "score": me.score if me else None,
                }
            },
        )

    @staticmethod
    def format(teams: list, our_name: str | None) -> str:
        """Format the scoreboard, with our team highlighted."""
        width = min(max(len(team.name) for team in teams), 40) + 2
        head = (
            f"**Scoreboard as of <t:{datetime.now().timestamp():.0f}>**\n```diff\n"
            f"  {'Rank':<6}{'Team':<{width}}Score\n"
        )
        lines = ""
        for rank, team in enumerate(teams, start=1):
            name = team.name.replace("`", "'")[:40]
            sign = "+" if team.name == our_name else "-"
            line = f"{sign} {rank:<6}{name:<{width}}{round(team.score or 0, 4)}\n"
            if len(head) + len(lines) + len(line) + 3 > MAX_CONTENT_SIZE:
                break
            lines += line
        return f"{head}{lines}```"
