"""Buttons to claim and solve challenges.

They're dynamic items: everything they need is in their ID, so they keep working after
the bot restarts.
"""

import re

import discord
from bson import ObjectId
from constants import Emojis, ErrorMessages
from db.challenge_repository import ChallengeRepository
from db.ctf_repository import CTFRepository
from utils.responses import send_error, send_response

_ctf_repo = CTFRepository()
_challenge_repo = ChallengeRepository()

_STYLES = {
    # "workon" is what the buttons sent by older versions of the bot use.
    "workon": ("Claim", discord.ButtonStyle.green),
    "open": ("Open thread", discord.ButtonStyle.gray),
    "unclaim": ("Unclaim", discord.ButtonStyle.gray),
    "progress": ("Add progress", discord.ButtonStyle.blurple),
    "found": ("Flag found", discord.ButtonStyle.blurple),
    "submitted": ("Submitted", discord.ButtonStyle.green),
    "reopen": ("Not solved after all", discord.ButtonStyle.gray),
}


class ChallengeButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=(
        r"(?P<action>workon|open|unclaim|progress|found|submitted|reopen)"
        r"::(?P<oid>[0-9a-f]{24})"
    ),
):
    """A button that does something to a challenge."""

    def __init__(self, action: str, oid: str) -> None:
        label, style = _STYLES[action]
        super().__init__(
            discord.ui.Button(label=label, style=style, custom_id=f"{action}::{oid}")
        )
        self.action = action
        self.oid = oid

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Item,
        match: re.Match[str],
        /,
    ) -> "ChallengeButton":
        return cls(match["action"], match["oid"])

    async def callback(self, interaction: discord.Interaction) -> None:
        # Imported here because the service needs these buttons for its messages.
        from services import challenges as tracker

        oid = ObjectId(self.oid)
        challenge = _challenge_repo.find_by_id(oid)
        ctf = _ctf_repo.find_one({"challenges": oid})
        if challenge is None or ctf is None:
            await send_error(interaction, ErrorMessages.CHALLENGE_NOT_FOUND)
            return
        if ctf["archived"]:
            await send_error(interaction, ErrorMessages.CTF_ARCHIVED)
            return

        if self.action in ("progress", "found"):
            form = ProgressForm if self.action == "progress" else FlagForm
            await interaction.response.send_modal(form(ctf, challenge))
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        args = interaction.guild, ctf, challenge
        name = discord.utils.escape_markdown(challenge["name"])

        if self.action in ("workon", "open") and challenge["solved"]:
            # Reading how it was solved shouldn't count as having worked on it.
            await tracker.open_thread(*args, interaction.user)
            reply = f"**{name}** is solved, here's its thread: <#{challenge['thread']}>"
        elif self.action in ("workon", "open"):
            new = await tracker.claim(*args, interaction.user)
            text = "You're on" if new else "You already claimed"
            reply = f"{Emojis.SUCCESS} {text} **{name}**: <#{challenge['thread']}>"
            notes = tracker.notes_text(
                interaction.guild, challenge, last=3, max_len=400
            )
            if notes:
                reply += f"\n**Progress so far**\n{notes}"
        elif self.action == "unclaim":
            left = await tracker.unclaim(*args, interaction.user)
            reply = (
                f"{Emojis.SUCCESS} You're off **{name}**."
                if left
                else "You hadn't claimed this challenge."
            )
        elif self.action == "submitted":
            done = await tracker.mark_submitted(*args)
            reply = (
                f"{Emojis.SUCCESS} Noted."
                if done
                else "This was already submitted, or it isn't solved."
            )
        else:
            undone = await tracker.reopen(*args)
            reply = (
                f"{Emojis.SUCCESS} Reopened."
                if undone
                else "This challenge isn't marked as solved."
            )
        await send_response(interaction, reply)


class ProgressForm(discord.ui.Modal, title="Add progress"):
    """Ask what someone found out about a challenge."""

    note = discord.ui.TextInput(
        label="What did you find or try?",
        style=discord.TextStyle.paragraph,
        placeholder="LFI in ?page=, can read /etc/passwd. Log poisoning failed.",
        max_length=1500,
    )

    def __init__(self, ctf: dict, challenge: dict) -> None:
        super().__init__()
        self.ctf, self.challenge = ctf, challenge

    async def on_submit(self, interaction: discord.Interaction) -> None:
        from services import challenges as tracker

        await interaction.response.defer(ephemeral=True, thinking=True)
        await tracker.add_note(
            interaction.guild,
            self.ctf,
            self.challenge,
            interaction.user,
            self.note.value,
        )
        await send_response(interaction, f"{Emojis.SUCCESS} Noted, thanks.")


class FlagForm(discord.ui.Modal, title="Flag found"):
    """Ask for the flag, so that anyone on the team can submit it."""

    flag = discord.ui.TextInput(
        label="Flag (optional)",
        placeholder="Kept in the thread. I don't submit it.",
        required=False,
        max_length=1000,
    )

    def __init__(self, ctf: dict, challenge: dict) -> None:
        super().__init__()
        self.ctf, self.challenge = ctf, challenge

    async def on_submit(self, interaction: discord.Interaction) -> None:
        from services import challenges as tracker

        await interaction.response.defer(ephemeral=True, thinking=True)
        if await tracker.mark_solved(
            interaction.guild,
            self.ctf,
            self.challenge,
            member=interaction.user,
            flag=self.flag.value.strip() or None,
        ):
            reply = f"{Emojis.SUCCESS} Nice! Now submit it on the CTF site."
        else:
            reply = ErrorMessages.CHALLENGE_ALREADY_SOLVED
        await send_response(interaction, reply)


def _view(challenge: dict, *actions: str) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for action in actions:
        view.add_item(ChallengeButton(action, str(challenge["_id"])))
    return view


def announcement_view(challenge: dict) -> discord.ui.View:
    """Build the buttons shown under a challenge's announcement."""
    return _view(challenge, "open" if challenge["solved"] else "workon")


def thread_view(challenge: dict) -> discord.ui.View:
    """Build the buttons shown in a challenge's thread."""
    if not challenge["solved"]:
        return _view(challenge, "workon", "unclaim", "progress", "found")
    if not challenge.get("submitted", True):
        return _view(challenge, "submitted", "reopen")
    return _view(challenge, "reopen")
