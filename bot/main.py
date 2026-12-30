"""Discord bot for playing CTFs as a team."""

import logging
import os
from typing import Optional

import config
import discord
from commands import (
    Bookmark,
    CTFTime,
    admin,
    chal,
    help_,
    import_,
    manage,
    new,
    progress,
    solved,
    status,
)
from components.challenge_buttons import ChallengeButton
from components.ctf_buttons import JoinButton
from config import GUILD_ID, MIN_PLAYERS
from constants import ChannelNames, Emojis
from db.ctf_repository import CTFRepository
from db.settings import get_setting
from discord.utils import setup_logging
from services import server
from tasks import TaskManager, create_error_handler
from tasks.challenge_puller import create_challenge_puller_task
from tasks.ctf_reminder import create_ctf_reminder_task
from tasks.ctftime_leaderboard_tracker import create_ctftime_leaderboard_tracker
from tasks.ctftime_team_tracker import create_ctftime_team_tracker
from tasks.event_creator import create_event_creator_task
from tasks.scoreboard_updater import create_scoreboard_updater
from utils.crypto import derive_colour
from utils.discord import (
    get_ctf_category,
    get_ctf_general_channel,
    get_ctf_role,
    in_background,
)

logger = logging.getLogger("bot")


class CTFBot(discord.Client):
    """Main Discord client.

    This class handles bot initialization, command registration,
    and event processing for the CTF helper bot.
    """

    def __init__(self) -> None:
        """Initialize the client."""
        intents = discord.Intents.default()
        intents.members = True
        super().__init__(intents=intents)

        self.tree = discord.app_commands.CommandTree(self)
        self.task_manager = TaskManager(self)

        # State for background tasks
        self.previous_team_info = None
        self.previous_leaderboard = None

        # Repositories
        self._ctf_repo = CTFRepository()

        config.REMINDER_CHANNEL = get_setting(
            "reminder_channel", config.REMINDER_CHANNEL
        )

    async def create_ctf(
        self, name: str, live: bool = True, return_if_exists: bool = False
    ) -> Optional[dict]:
        """Create a CTF along with its channels and role.

        Args:
            name: CTF name.
            live: True if the CTF is ongoing.
            return_if_exists: Return the CTF object if it exists.

        Returns:
            A dictionary containing the created CTF, or None if it exists.
        """
        if ctf := self._ctf_repo.find_by_name(name):
            return ctf if return_if_exists else None

        guild = self.get_guild(GUILD_ID)

        # Create role
        role = discord.utils.get(guild.roles, name=name)
        if role is None:
            role = await guild.create_role(
                name=name,
                colour=derive_colour(name),
                mentionable=True,
            )

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            role: discord.PermissionOverwrite(read_messages=True),
        }

        # Create category channel
        category_channel = discord.utils.get(guild.categories, name=name)
        if category_channel is None:
            prefix = Emojis.LIVE if live else Emojis.PENDING
            category_channel = await guild.create_category(
                name=f"{prefix} {name}",
                overwrites=overwrites,
            )

        await guild.create_text_channel(ChannelNames.GENERAL, category=category_channel)
        await guild.create_voice_channel(
            ChannelNames.GENERAL, category=category_channel
        )

        read_only_overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            role: discord.PermissionOverwrite(read_messages=True, send_messages=False),
        }

        announcement_channel = await guild.create_text_channel(
            name=f"{Emojis.MEGAPHONE}-{ChannelNames.ANNOUNCEMENTS}",
            category=category_channel,
            overwrites=read_only_overwrites,
        )
        solves_channel = await guild.create_text_channel(
            name=f"{Emojis.CELEBRATION}-{ChannelNames.SOLVES}",
            category=category_channel,
            overwrites=read_only_overwrites,
        )
        scoreboard_channel = await guild.create_text_channel(
            name=f"{Emojis.CHART_UP}-{ChannelNames.SCOREBOARD}",
            category=category_channel,
            overwrites=read_only_overwrites,
        )

        ctf = {
            "name": name,
            "archived": False,
            "ended": False,
            "private": False,
            "credentials": {"url": None},
            "challenges": [],
            "guild_role": role.id,
            "guild_category": category_channel.id,
            "guild_channels": {
                "announcements": announcement_channel.id,
                "scoreboard": scoreboard_channel.id,
                "solves": solves_channel.id,
            },
        }
        self._ctf_repo.insert_one(ctf)  # This adds the _id to the dictionary.
        in_background(server.refresh_guide(guild))
        return ctf

    async def add_event_roles_to_members(
        self, guild: discord.Guild, ctf: dict, users: list[discord.User]
    ) -> discord.Role:
        """Give the CTF's role to the people interested in its event."""
        role = discord.utils.get(guild.roles, id=ctf["guild_role"])
        if role is None or ctf.get("private"):
            return role

        for user in users:
            member = await guild.fetch_member(user.id)
            await member.add_roles(role)

        return role

    async def setup_hook(self) -> None:
        """Set up commands, views, and background tasks."""
        self._register_commands()
        self.add_dynamic_items(ChallengeButton, JoinButton)
        self._setup_tasks()

    def _register_commands(self) -> None:
        """Register all slash commands."""
        # Global commands
        for command in (help_, CTFTime()):
            self.tree.add_command(command)

        # Commands that only make sense in our server
        guild = discord.Object(GUILD_ID)
        for command in (
            admin,
            new,
            chal,
            import_,
            progress,
            solved,
            status,
            manage,
        ):
            self.tree.add_command(command, guild=guild)
        self.tree.add_command(Bookmark(), guild=guild)

    def _setup_tasks(self) -> None:
        """Set up and start background tasks."""
        # Create tasks
        self.create_upcoming_events = create_event_creator_task(self)
        self.ctf_reminder = create_ctf_reminder_task(self)
        self.challenge_puller = create_challenge_puller_task(self)
        self.scoreboard_updater = create_scoreboard_updater(self)
        self.ctftime_team_tracking = create_ctftime_team_tracker(self)
        self.ctftime_leaderboard_tracking = create_ctftime_leaderboard_tracker(self)

        # Register error handlers
        self.create_upcoming_events.error(
            create_error_handler(self.create_upcoming_events)
        )
        self.ctf_reminder.error(create_error_handler(self.ctf_reminder))
        self.challenge_puller.error(create_error_handler(self.challenge_puller))
        self.scoreboard_updater.error(create_error_handler(self.scoreboard_updater))
        self.ctftime_team_tracking.error(
            create_error_handler(self.ctftime_team_tracking)
        )
        self.ctftime_leaderboard_tracking.error(
            create_error_handler(self.ctftime_leaderboard_tracking)
        )

        # Start all tasks
        self.create_upcoming_events.start()
        self.ctf_reminder.start()
        self.challenge_puller.start()
        self.scoreboard_updater.start()
        self.ctftime_team_tracking.start()
        self.ctftime_leaderboard_tracking.start()

    async def on_ready(self) -> None:
        """Handle bot ready event."""
        for guild in self.guilds:
            logger.info("%s connected to %s", self.user, guild)

        await self.tree.sync()
        await self.tree.sync(guild=discord.Object(id=GUILD_ID))
        await self.change_presence(activity=discord.Game(name="/help"))
        if guild := self.get_guild(GUILD_ID):
            try:
                await server.set_up(guild)
            except discord.HTTPException:
                logger.exception("Couldn't set up the admin role and the guides")

    async def on_guild_join(self, guild: discord.Guild) -> None:
        """Handle guild join event."""
        logger.info("%s joined %s!", self.user, guild)

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        """Handle guild remove event."""
        logger.info("%s left %s.", self.user, guild)

    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        """Take a CTF off the guide when its channels are deleted by hand."""
        if isinstance(channel, discord.CategoryChannel):
            await server.refresh_guide(channel.guild)

    async def on_scheduled_event_update(
        self, before: discord.ScheduledEvent, after: discord.ScheduledEvent
    ) -> None:
        """Handle scheduled event status changes."""
        guild = self.get_guild(GUILD_ID)
        event_name = after.name

        # Event started
        if (
            before.status == discord.EventStatus.scheduled
            and after.status == discord.EventStatus.active
        ):
            users = [user async for user in after.users()]
            if len(users) < MIN_PLAYERS:
                return

            ctf = await self.create_ctf(after.name, live=True, return_if_exists=True)
            role = await self.add_event_roles_to_members(guild, ctf, users)

            ctf_general_channel = get_ctf_general_channel(guild, ctf)
            if ctf_general_channel:
                await ctf_general_channel.send(
                    f"{role.mention} has started!\n"
                    f"Get to work now {Emojis.SWORD} {Emojis.GUN}"
                )

            self.challenge_puller.restart()

            category_channel = get_ctf_category(guild, ctf)
            if category_channel:
                await category_channel.edit(
                    name=category_channel.name.replace(Emojis.PENDING, Emojis.LIVE)
                )

        # Event ended
        elif (
            before.status == discord.EventStatus.active
            and after.status == discord.EventStatus.ended
        ):
            ctf = self._ctf_repo.find_by_name(event_name)
            if ctf is None:
                return

            role = get_ctf_role(guild, ctf)
            ctf_general_channel = get_ctf_general_channel(guild, ctf)
            if ctf_general_channel and role:
                await ctf_general_channel.send(
                    f"{Emojis.ENDED} {role.mention} time is up! The CTF has ended."
                )

            self._ctf_repo.set_ended(ctf["_id"])
            in_background(server.refresh_guide(guild))

            category_channel = get_ctf_category(guild, ctf)
            if category_channel:
                await category_channel.edit(
                    name=category_channel.name.replace(Emojis.LIVE, Emojis.ENDED)
                )


if __name__ == "__main__":
    setup_logging()
    client = CTFBot()
    client.run(os.getenv("DISCORD_TOKEN"))
