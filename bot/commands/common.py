"""What the CTF commands have in common."""

from typing import Optional

import discord
from constants import ErrorMessages
from db.ctf_repository import CTFRepository
from services.server import ADMIN_ROLE, admin_channel_id, is_ctf_admin
from utils.responses import send_error

_ctf_repo = CTFRepository()


def ctf_here(interaction: discord.Interaction) -> Optional[dict]:
    """Get the CTF whose channels the interaction comes from."""
    category_id = getattr(interaction.channel, "category_id", None)
    return _ctf_repo.find_by_guild_category(category_id) if category_id else None


async def active_ctf_here(interaction: discord.Interaction) -> Optional[dict]:
    """Same as ctf_here, but tell the user if there's no CTF or if it's archived."""
    ctf = ctf_here(interaction)
    if ctf is None:
        await send_error(interaction, ErrorMessages.NOT_IN_CTF_CHANNEL)
    elif ctf["archived"]:
        await send_error(interaction, ErrorMessages.CTF_ARCHIVED)
    else:
        return ctf
    return None


class AdminOnly(discord.app_commands.CheckFailure):
    """An admin command was used by the wrong person, or in the wrong place."""


def admin_only():
    """Only allow a command for CTF admins, in the admin channel."""

    def predicate(interaction: discord.Interaction) -> bool:
        if not is_ctf_admin(interaction.user):
            raise AdminOnly(f"Only people with the **{ADMIN_ROLE}** role can do this.")
        if interaction.channel_id != admin_channel_id():
            raise AdminOnly(f"Admin commands only work in <#{admin_channel_id()}>.")
        return True

    return discord.app_commands.check(predicate)


async def on_command_error(
    interaction: discord.Interaction, error: discord.app_commands.AppCommandError
) -> None:
    """Tell the user that their command failed."""
    if isinstance(error, AdminOnly):
        message = str(error)
    elif isinstance(error, discord.app_commands.BotMissingPermissions):
        message = f"I'm missing permissions: {', '.join(error.missing_permissions)}."
    elif isinstance(error, discord.app_commands.CheckFailure):
        message = "You can't use this command here."
    else:
        message = "Something went wrong. The details are in the bot's log."
    await send_error(interaction, message)
