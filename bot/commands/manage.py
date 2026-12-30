"""The menu for what players rarely need."""

import discord
from commands.common import active_ctf_here, on_command_error
from components.menu import Menu
from discord import app_commands


@app_commands.command()
@app_commands.guild_only()
async def manage(interaction: discord.Interaction) -> None:
    """Connect the CTF site, check it now, or leave the CTF.

    Args:
        interaction: The interaction that triggered this command.
    """
    ctf = await active_ctf_here(interaction)
    if ctf is None:
        return
    menu = Menu(ctf)
    await interaction.response.send_message(
        embed=menu.embed(), view=menu, ephemeral=True
    )


manage.on_error = on_command_error
