"""Connecting a CTF to its website."""

import asyncio

import aiohttp
import discord
from constants import Emojis, ErrorMessages
from db.ctf_repository import CTFRepository
from platforms import Platform, PlatformCTX, PlatformError, match_platform
from services.site_sync import sync_with_site
from utils.http import extract_rctf_team_token, is_public_url, strip_url_components
from utils.responses import send_error, send_response

_ctf_repo = CTFRepository()


class ConnectForm(discord.ui.Modal, title="Connect the CTF site"):
    """Ask for what it takes to read the challenges and our solves."""

    url = discord.ui.TextInput(
        label="CTF site", placeholder="https://ctf.example.com", max_length=300
    )
    token = discord.ui.TextInput(
        label="CTFd access token, or rCTF invite link",
        placeholder="CTFd: Settings > Access Tokens. rCTF: Profile > team invite.",
        max_length=600,
    )

    def __init__(self, ctf: dict) -> None:
        super().__init__()
        self.ctf = ctf

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)

        url = self.url.value.strip()
        url = strip_url_components(url if "://" in url else f"https://{url}")
        if not await is_public_url(url):
            await send_error(interaction, "I can't open this address.")
            return

        try:
            async with asyncio.timeout(30):
                platform = await match_platform(PlatformCTX(base_url=url))
                if platform is None:
                    await send_error(
                        interaction,
                        "This site doesn't run CTFd or rCTF, so I can't read it. "
                        "Use `/import` to add its challenges from a file, or `/chal`.",
                    )
                    return

                token = self.token.value.strip()
                if platform is Platform.RCTF:
                    credentials = {"teamToken": extract_rctf_team_token(token) or token}
                else:
                    credentials = {"token": token}
                credentials["url"] = url
                name = await platform.impl.whoami(
                    PlatformCTX.from_credentials(dict(credentials))
                )
        except (TimeoutError, aiohttp.ClientError):
            await send_error(interaction, "The CTF site isn't answering, try later.")
            return

        if name is None:
            await send_error(
                interaction, "The CTF site refused this token. Is it complete?"
            )
            return

        _ctf_repo.update_by_id(
            self.ctf["_id"], {"$set": {"credentials": credentials, "sync_failures": 0}}
        )
        ctf = _ctf_repo.find_by_id(self.ctf["_id"])
        if ctf is None:
            await send_error(interaction, ErrorMessages.CTF_NOT_FOUND)
            return

        reply = (
            f"{Emojis.SUCCESS} Connected as "
            f"**{discord.utils.escape_markdown(name)}**.\n"
            "New challenges and your team's solves will show up here every 2 minutes. "
            "I never submit flags.\n"
            "The token is deleted when the CTF is archived or disconnected. You can "
            "also revoke it on the CTF site."
        )
        await send_response(interaction, reply)
        try:
            result = await sync_with_site(interaction.guild, ctf)
        except PlatformError as err:
            what = f"No challenges for now: {discord.utils.escape_markdown(str(err))}."
        else:
            what = f"First import done: {result}."
        await send_response(interaction, what)


class ConnectView(discord.ui.View):
    """A button that opens the connection form."""

    def __init__(self, ctf: dict) -> None:
        super().__init__(timeout=840)
        self.ctf = ctf

    @discord.ui.button(label="Connect the CTF site", style=discord.ButtonStyle.blurple)
    async def connect(
        self, interaction: discord.Interaction, _: discord.ui.Button
    ) -> None:
        await interaction.response.send_modal(ConnectForm(self.ctf))
