"""The command to start a CTF."""

import discord
from commands.common import admin_only, on_command_error
from components.connect import ConnectView
from constants import Emojis
from db.settings import get_setting
from discord import app_commands
from services import ctfs
from utils.responses import send_error, send_response


@app_commands.command()
@app_commands.guild_only()
@app_commands.default_permissions(manage_events=True)
@admin_only()
@app_commands.checks.bot_has_permissions(manage_channels=True, manage_roles=True)
async def new(
    interaction: discord.Interaction, name: app_commands.Range[str, 1, 90]
) -> None:
    """Start a CTF: creates its channels and a button to join it.

    Args:
        interaction: The interaction that triggered this command.
        name: The name of the CTF.
    """
    await interaction.response.defer()
    ctf = await interaction.client.create_ctf(name.strip())
    if ctf is None:
        await send_error(interaction, "There's already a CTF with this name.")
        return

    guide = get_setting("guide_channel")
    where = f" in <#{guide}>" if guide else ""
    await interaction.followup.send(
        f"{Emojis.FLAG} **{discord.utils.escape_markdown(ctf['name'])}** is ready. "
        f"People can join it{where}."
    )
    await ctfs.join(interaction.guild, ctf, interaction.user)
    await send_response(
        interaction,
        "Does it run on CTFd or rCTF? Connect the site, and its challenges and your "
        "team's solves will show up by themselves. You can also do it later with "
        "`/admin`, and players can with `/manage` in the CTF's channels.",
        view=ConnectView(ctf),
    )


new.on_error = on_command_error
