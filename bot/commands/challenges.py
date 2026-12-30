"""The commands to follow the challenges of a CTF."""

import json
from typing import Optional

import discord
from commands.common import active_ctf_here, ctf_here, on_command_error
from components.challenge_buttons import ProgressForm
from components.ctf_buttons import join_view
from constants import EmbedColours, Emojis, ErrorMessages
from db.challenge_repository import ChallengeRepository
from discord import app_commands
from platforms.base import Challenge
from services import challenges as tracker, ctfs
from services.site_sync import apply
from utils.challenge_list import parse_challenge_list
from utils.formatting import truncate
from utils.responses import send_error, send_response

_challenge_repo = ChallengeRepository()

DEFAULT_CATEGORIES = ("Crypto", "Forensics", "Misc", "OSINT", "Pwn", "Rev", "Web")
MAX_IMPORT_SIZE = 2_000_000


async def _category_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    ctf = ctf_here(interaction)
    used = {c["category"] for c in _challenge_repo.find_by_ctf(ctf)} if ctf else set()
    seen = {category.casefold() for category in used}
    names = sorted(used) + [c for c in DEFAULT_CATEGORIES if c.casefold() not in seen]
    return [
        app_commands.Choice(name=name[:100], value=name[:100])
        for name in names
        if current.casefold() in name.casefold()
    ][:25]


@app_commands.command()
@app_commands.guild_only()
@app_commands.autocomplete(category=_category_autocomplete)
async def chal(
    interaction: discord.Interaction,
    name: app_commands.Range[str, 1, 100],
    category: app_commands.Range[str, 1, 50],
) -> None:
    """Add a challenge by hand.

    Args:
        interaction: The interaction that triggered this command.
        name: The name of the challenge.
        category: Its category. Pick one, or type a new one.
    """
    ctf = await active_ctf_here(interaction)
    if ctf is None:
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    result = await apply(
        interaction.guild,
        ctf,
        [Challenge(id="", name=name, category=category, description="")],
    )
    if result.added:
        await send_response(interaction, f"{Emojis.SUCCESS} Added.")
    elif result.failed:
        await send_error(interaction, "Discord refused, try again.")
    else:
        await send_error(interaction, ErrorMessages.CHALLENGE_ALREADY_EXISTS)


@app_commands.command(name="import")
@app_commands.guild_only()
async def import_(interaction: discord.Interaction, file: discord.Attachment) -> None:
    """Add all the challenges from a file, for sites that can't be connected.

    Args:
        interaction: The interaction that triggered this command.
        file: The page /api/v1/challenges (CTFd), or a text file with "category: name"
            lines.
    """
    ctf = await active_ctf_here(interaction)
    if ctf is None:
        return
    if file.size > MAX_IMPORT_SIZE:
        await send_error(interaction, "This file is too big for a list of challenges.")
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        challenges = parse_challenge_list((await file.read()).decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        challenges = []
    if not challenges:
        await send_error(
            interaction,
            "I couldn't find challenges in there. Send either:\n"
            "- the page `/api/v1/challenges` (CTFd) or `/api/v1/challs` (rCTF) of the "
            "site, saved while you're logged in\n"
            "- a text file with one `category: name` per line",
        )
        return
    result = await apply(interaction.guild, ctf, challenges)
    await send_response(interaction, f"{Emojis.SUCCESS} Imported: {result}.")


@app_commands.command()
@app_commands.guild_only()
async def solved(
    interaction: discord.Interaction,
    by: Optional[discord.Member] = None,
    flag: Optional[app_commands.Range[str, 1, 1000]] = None,
    submitted: bool = False,
) -> None:
    """Mark this thread's challenge as solved. This doesn't submit the flag.

    Args:
        interaction: The interaction that triggered this command.
        by: Who solved it (default: you).
        flag: The flag, to keep it in the thread.
        submitted: Whether the flag is already submitted on the CTF site.
    """
    ctf = await active_ctf_here(interaction)
    if ctf is None:
        return
    challenge = _challenge_repo.find_by_thread(interaction.channel_id)
    if challenge is None:
        await send_error(interaction, ErrorMessages.NOT_IN_CHALLENGE_THREAD)
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    if not await tracker.mark_solved(
        interaction.guild,
        ctf,
        challenge,
        member=by or interaction.user,
        flag=flag,
        submitted=submitted,
    ):
        await send_error(interaction, ErrorMessages.CHALLENGE_ALREADY_SOLVED)
        return
    reply = f"{Emojis.SUCCESS} Marked as solved."
    if not submitted:
        reply += " Now submit the flag on the CTF site."
    await send_response(interaction, reply)


@app_commands.command()
@app_commands.guild_only()
async def progress(interaction: discord.Interaction) -> None:
    """Write down what you found on this thread's challenge, for whoever is next.

    Args:
        interaction: The interaction that triggered this command.
    """
    ctf = await active_ctf_here(interaction)
    if ctf is None:
        return
    challenge = _challenge_repo.find_by_thread(interaction.channel_id)
    if challenge is None:
        await send_error(interaction, ErrorMessages.NOT_IN_CHALLENGE_THREAD)
        return
    await interaction.response.send_modal(ProgressForm(ctf, challenge))


def status_pages(guild: discord.Guild, ctf: dict) -> list[discord.Embed]:
    """Build the summary of a CTF, split to fit in Discord's limits."""
    challenges = _challenge_repo.find_by_ctf(ctf)
    submitted = [c for c in challenges if tracker.is_submitted(c)]
    found = [c for c in challenges if c["solved"] and not tracker.is_submitted(c)]
    left = [c for c in challenges if not c["solved"]]

    head = [f"**{len(submitted)}/{len(challenges)}** solved"]
    if found:
        head.append(f"**{len(found)}** to submit")
    if ctf.get("rank"):
        head.append(f"rank **{ctf['rank']}** with **{ctf['score']}** points")
    for event in guild.scheduled_events:
        if event.name == ctf["name"] and event.end_time:
            head.append(f"ends <t:{int(event.end_time.timestamp())}:R>")
            break

    lines = [" · ".join(head)]

    def name(challenge: dict) -> str:
        text = discord.utils.escape_markdown(challenge["name"])
        return f"{tracker.status_icon(challenge)} {text} <#{challenge['thread']}>"

    if found:
        lines.append("\n**Flag found, not submitted yet**")
        lines += [f"{name(c)} · {tracker.solver_text(guild, c)}" for c in found]

    category = None
    for challenge in left:
        if challenge["category"] != category:
            category = challenge["category"]
            lines.append(f"\n**{discord.utils.escape_markdown(category)}**")
        players = ", ".join(tracker.mention(guild, p) for p in challenge["players"])
        lines.append(f"{name(challenge)} · {players or 'nobody yet'}")
        if notes := tracker.notes_text(guild, challenge, last=1, max_len=120):
            lines.append(f"> {notes.replace(chr(10), ' ')}")

    if submitted:
        lines.append("\n**Solved**")
        lines += [f"{name(c)} · {tracker.solver_text(guild, c)}" for c in submitted]
    if not challenges:
        lines.append(
            "No challenges yet. Connect the CTF site with `/manage`, or use `/import` "
            "or `/chal`."
        )

    pages = [""]
    for line in lines:
        line = truncate(line, 1000)
        if len(pages[-1]) + len(line) + 1 > 4000:
            pages.append("")
        pages[-1] += line + "\n"
    return [
        discord.Embed(
            title=truncate(discord.utils.escape_markdown(ctf["name"]), 256),
            description=page,
            colour=EmbedColours.INFO,
        )
        for page in pages
    ]


@app_commands.command()
@app_commands.guild_only()
async def status(interaction: discord.Interaction) -> None:
    """See what's solved, who's on what and what's left.

    Args:
        interaction: The interaction that triggered this command.
    """
    ctf = ctf_here(interaction)
    if ctf is None:
        joinable = ctfs.joinable(interaction.guild)
        if not joinable:
            await send_response(interaction, "No CTF is running right now.")
            return
        await send_response(
            interaction,
            "Use this in a CTF's channels to see its challenges. Running now:",
            view=join_view(*joinable, named=True),
        )
        return
    await interaction.response.defer()
    for page in status_pages(interaction.guild, ctf):
        await interaction.followup.send(embed=page)


for command in (chal, import_, progress, solved, status):
    command.on_error = on_command_error
