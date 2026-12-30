"""The button to join a CTF."""

import re

import discord
from bson import ObjectId
from constants import Emojis, ErrorMessages
from db.ctf_repository import CTFRepository
from services import ctfs
from utils.discord import get_ctf_general_channel
from utils.responses import send_error, send_response

_ctf_repo = CTFRepository()


class JoinButton(
    discord.ui.DynamicItem[discord.ui.Button], template=r"join::(?P<oid>[0-9a-f]{24})"
):
    """A button that gives access to a CTF."""

    def __init__(self, oid: str, label: str = "Join") -> None:
        super().__init__(
            discord.ui.Button(
                label=label[:80],
                style=discord.ButtonStyle.green,
                custom_id=f"join::{oid}",
            )
        )
        self.oid = oid

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Item,
        match: re.Match[str],
        /,
    ) -> "JoinButton":
        return cls(match["oid"])

    async def callback(self, interaction: discord.Interaction) -> None:
        ctf = _ctf_repo.find_by_id(ObjectId(self.oid))
        if ctf is None:
            await send_error(interaction, ErrorMessages.CTF_NOT_FOUND)
            return
        if ctf["archived"]:
            await send_error(interaction, ErrorMessages.CTF_ARCHIVED)
            return
        if ctf.get("private"):
            await send_error(
                interaction, "This CTF is private, ask an admin to add you."
            )
            return

        if not ctfs.is_on_discord(interaction.guild, ctf):
            await send_error(interaction, "This CTF's channels were deleted.")
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        if not await ctfs.join(interaction.guild, ctf, interaction.user):
            await send_error(interaction, "This CTF's role was deleted by an admin.")
            return
        general = get_ctf_general_channel(interaction.guild, ctf)
        where = f": {general.mention}" if general else "."
        await send_response(interaction, f"{Emojis.SUCCESS} You're in{where}")


def join_view(*ctfs_to_join: dict, named: bool = False) -> discord.ui.View:
    """Build one join button per CTF."""
    view = discord.ui.View(timeout=None)
    for ctf in ctfs_to_join[:25]:
        label = f"Join {ctf['name']}" if named else "Join"
        view.add_item(JoinButton(str(ctf["_id"]), label))
    return view
