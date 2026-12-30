"""The command that explains how to use the bot."""

import discord
from discord import app_commands
from services.server import guide_embed


@app_commands.command(name="help")
async def help_(interaction: discord.Interaction) -> None:
    """How to play a CTF with this bot.

    Args:
        interaction: The interaction that triggered this command.
    """
    await interaction.response.send_message(embed=guide_embed(), ephemeral=True)
