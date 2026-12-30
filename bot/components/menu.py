"""The menus behind `/manage` and `/admin`."""

import discord
from components.connect import ConnectForm
from constants import EmbedColours, Emojis, ErrorMessages
from db.ctf_repository import CTFRepository
from platforms import PlatformError
from services import ctfs
from services.site_sync import is_connected, sync_with_site
from utils.responses import send_error, send_response

_ctf_repo = CTFRepository()


class Action(discord.ui.Button):
    """A button of a menu that calls one of its methods."""

    async def callback(self, interaction: discord.Interaction) -> None:
        # Things may have changed since the menu was opened.
        ctf = _ctf_repo.find_by_id(self.view.ctf["_id"])
        if ctf is None:
            await send_error(interaction, ErrorMessages.CTF_NOT_FOUND)
            return
        self.view.ctf = ctf
        await getattr(self.view, self.custom_id.removeprefix("menu::"))(interaction)


class Menu(discord.ui.View):
    """The menu for players. Only the person who asked for it can see it."""

    def __init__(self, ctf: dict) -> None:
        super().__init__(timeout=840)
        self.ctf = ctf
        self.add_buttons()

    def add_buttons(self) -> None:
        """Add the buttons that make sense for this CTF."""
        if is_connected(self.ctf):
            self.add("sync", "Check the site now", discord.ButtonStyle.blurple)
        else:
            self.add("connect", "Connect the CTF site", discord.ButtonStyle.blurple)
        self.add("leave", "Leave the CTF", discord.ButtonStyle.gray)

    def add(
        self, action: str, label: str, style: discord.ButtonStyle, row: int = 0
    ) -> None:
        """Add a button that calls the method with this name."""
        self.add_item(
            Action(label=label, style=style, row=row, custom_id=f"menu::{action}")
        )

    def embed(self) -> discord.Embed:
        """Describe the CTF this menu is about."""
        if self.ctf["archived"]:
            site = "Archived."
        elif is_connected(self.ctf):
            url = self.ctf["credentials"]["url"]
            site = f"Connected to {url}, checked every 2 minutes."
        else:
            site = "The CTF site isn't connected."
        return discord.Embed(
            title=discord.utils.escape_markdown(self.ctf["name"])[:256],
            description=site,
            colour=EmbedColours.INFO,
        )

    async def connect(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(ConnectForm(self.ctf))

    async def sync(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            result = await sync_with_site(interaction.guild, self.ctf)
        except PlatformError as err:
            await send_error(interaction, discord.utils.escape_markdown(str(err)))
            return
        await send_response(interaction, f"{Emojis.SUCCESS} {result}.")

    async def leave(self, interaction: discord.Interaction) -> None:
        await send_response(interaction, f"{Emojis.SUCCESS} You left the CTF.")
        await ctfs.leave(interaction.guild, self.ctf, interaction.user)


async def confirm(interaction: discord.Interaction, question: str, action) -> None:
    """Ask before doing something that's hard to undo."""
    view = discord.ui.View(timeout=300)
    yes = discord.ui.Button(label="Yes", style=discord.ButtonStyle.red)
    no = discord.ui.Button(label="No", style=discord.ButtonStyle.gray)

    async def on_yes(click: discord.Interaction) -> None:
        await click.response.edit_message(
            content=f"{Emojis.ACTIVE} On it...", view=None
        )
        await action()
        try:
            await click.edit_original_response(content=f"{Emojis.SUCCESS} Done.")
        except discord.NotFound:
            pass  # It was in the thread that just got deleted.

    async def on_no(click: discord.Interaction) -> None:
        await click.response.edit_message(content="Nothing was changed.", view=None)

    yes.callback, no.callback = on_yes, on_no
    view.add_item(yes)
    view.add_item(no)
    await interaction.response.send_message(question, view=view, ephemeral=True)
