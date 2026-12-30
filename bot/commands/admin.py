"""The menu to run a CTF, for admins."""

import discord
from commands.common import admin_only, on_command_error
from components.menu import Menu, confirm
from constants import Emojis, ErrorMessages
from db.challenge_repository import ChallengeRepository
from db.ctf_repository import CTFRepository
from discord import app_commands
from services import challenges as tracker, ctfs
from services.server import is_ctf_admin, refresh_guide
from services.site_sync import is_connected
from utils.responses import send_error, send_response

_ctf_repo = CTFRepository()
_challenge_repo = ChallengeRepository()


class RenameForm(discord.ui.Modal, title="Rename the CTF"):
    """Ask for a CTF's new name."""

    name = discord.ui.TextInput(label="New name", max_length=90)

    def __init__(self, ctf: dict) -> None:
        super().__init__()
        self.ctf = ctf
        self.name.default = ctf["name"]

    async def on_submit(self, interaction: discord.Interaction) -> None:
        name = self.name.value.strip()
        other = _ctf_repo.find_by_name(name)
        if not name or (other and other["_id"] != self.ctf["_id"]):
            await send_error(interaction, ErrorMessages.CTF_ALREADY_EXISTS)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await ctfs.rename(interaction.guild, self.ctf, name)
        await refresh_guide(interaction.guild)
        await send_response(interaction, f"{Emojis.SUCCESS} Renamed.")


class DeleteForm(discord.ui.Modal, title="Delete the CTF for good"):
    """Make sure that someone really wants to delete a CTF."""

    name = discord.ui.TextInput(label="Type the CTF's name to confirm", max_length=100)

    def __init__(self, ctf: dict) -> None:
        super().__init__()
        self.ctf = ctf
        self.name.placeholder = ctf["name"][:100]

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if self.name.value.strip().casefold() != self.ctf["name"].casefold():
            await send_error(interaction, "That's not its name, nothing was deleted.")
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await ctfs.delete(interaction.guild, self.ctf)
        await refresh_guide(interaction.guild)
        await send_response(interaction, f"{Emojis.SUCCESS} Deleted.")


class AddPlayers(discord.ui.UserSelect):
    """A list to pick members from."""

    def __init__(self, ctf: dict) -> None:
        super().__init__(placeholder="Who should be added?", max_values=25)
        self.ctf = ctf

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        added = [
            member.mention
            for member in self.values
            if isinstance(member, discord.Member)
            and not member.bot
            and await ctfs.join(interaction.guild, self.ctf, member)
        ]
        await send_response(
            interaction,
            f"{Emojis.SUCCESS} Added {', '.join(added)}." if added else "Added nobody.",
        )


class DeleteChallengeForm(discord.ui.Modal, title="Delete a challenge"):
    """Ask which challenge to delete."""

    name = discord.ui.TextInput(
        label="Its name, or category/name", placeholder="crypto/RSA", max_length=200
    )

    def __init__(self, ctf: dict) -> None:
        super().__init__()
        self.ctf = ctf

    async def on_submit(self, interaction: discord.Interaction) -> None:
        wanted = self.name.value.strip().casefold()
        found = [
            c
            for c in _challenge_repo.find_by_ctf(self.ctf)
            if wanted
            in (c["name"].casefold(), f"{c['category']}/{c['name']}".casefold())
        ]
        if len(found) != 1:
            await send_error(
                interaction,
                (
                    "Several challenges have this name, write category/name."
                    if found
                    else ErrorMessages.CHALLENGE_NOT_FOUND
                ),
            )
            return
        [challenge] = found
        name = discord.utils.escape_markdown(challenge["name"])
        await confirm(
            interaction,
            f"Delete **{name}** ({challenge['category']}) and everything written in "
            "its thread?",
            lambda: tracker.delete_challenge(interaction.guild, self.ctf, challenge),
        )


class AdminMenu(Menu):
    """The menu for admins."""

    def add_buttons(self) -> None:
        gray, blurple, red = (
            discord.ButtonStyle.gray,
            discord.ButtonStyle.blurple,
            discord.ButtonStyle.red,
        )
        if not self.ctf["archived"]:
            if is_connected(self.ctf):
                self.add("sync", "Check the site now", blurple)
                self.add("connect", "Change token", gray)
                self.add("disconnect", "Disconnect", gray)
            else:
                self.add("connect", "Connect the CTF site", blurple)
            private = self.ctf.get("private")
            self.add("add_players", "Add people", gray, 1)
            self.add(
                "toggle_privacy",
                "Let anyone join" if private else "Make private",
                gray,
                1,
            )
            self.add("rename", "Rename", gray, 1)
            self.add("archive", "Archive", gray, 1)
            self.add("delete_challenge", "Delete a challenge", red, 2)
        self.add("delete", "Delete the CTF", red, 2)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        # The role may have been taken away while the menu was open.
        if is_ctf_admin(interaction.user):
            return True
        await send_error(interaction, "You're not a CTF admin anymore.")
        return False

    async def disconnect(self, interaction: discord.Interaction) -> None:
        _ctf_repo.disconnect(self.ctf["_id"])
        await send_response(
            interaction, f"{Emojis.SUCCESS} Disconnected, and forgot the token."
        )

    async def delete_challenge(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(DeleteChallengeForm(self.ctf))

    async def add_players(self, interaction: discord.Interaction) -> None:
        view = discord.ui.View(timeout=840)
        view.add_item(AddPlayers(self.ctf))
        await interaction.response.send_message(view=view, ephemeral=True)

    async def toggle_privacy(self, interaction: discord.Interaction) -> None:
        private = not self.ctf.get("private")
        _ctf_repo.set_privacy(self.ctf["_id"], private)
        await interaction.response.defer(ephemeral=True, thinking=True)
        await refresh_guide(interaction.guild)
        await send_response(
            interaction,
            f"{Emojis.SUCCESS} "
            + (
                "Only admins can add people now." if private else "Anyone can join now."
            ),
        )

    async def rename(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(RenameForm(self.ctf))

    async def archive(self, interaction: discord.Interaction) -> None:
        async def action() -> None:
            await ctfs.archive(interaction.guild, self.ctf)
            await refresh_guide(interaction.guild)

        await confirm(
            interaction,
            "Archive this CTF? Everything becomes read-only except for #general, and "
            "the CTF site is disconnected. Nothing is deleted.",
            action,
        )

    async def delete(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(DeleteForm(self.ctf))


async def _ctf_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    if not is_ctf_admin(interaction.user):
        return []
    names = [ctf["name"] for ctf in reversed(_ctf_repo.find({}))]
    return [
        app_commands.Choice(name=name[:100], value=name[:100])
        for name in names
        if current.casefold() in name.casefold()
    ][:25]


@app_commands.command()
@app_commands.guild_only()
@app_commands.default_permissions(manage_events=True)
@app_commands.autocomplete(ctf=_ctf_autocomplete)
@admin_only()
async def admin(interaction: discord.Interaction, ctf: str) -> None:
    """Run a CTF: its site, people, name, archiving and deletion.

    Args:
        interaction: The interaction that triggered this command.
        ctf: Which CTF.
    """
    document = _ctf_repo.find_by_name(ctf)
    if document is None:
        await send_error(interaction, ErrorMessages.CTF_NOT_FOUND)
        return
    menu = AdminMenu(document)
    await interaction.response.send_message(
        embed=menu.embed(), view=menu, ephemeral=True
    )


admin.on_error = on_command_error
