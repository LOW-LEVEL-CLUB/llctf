"""Adding, claiming and solving challenges."""

import asyncio
import logging
import time
from typing import Optional

import discord
from bson import ObjectId
from components.challenge_buttons import announcement_view, thread_view
from constants import EmbedColours, Emojis, ThreadPrefixes
from db.challenge_repository import ChallengeRepository
from db.ctf_repository import CTFRepository
from platforms.base import Challenge
from utils.discord import (
    get_challenge_category_channel,
    get_challenge_thread,
    get_ctf_category,
    get_ctf_channel,
    in_background,
    mention,
)
from utils.formatting import sanitize_channel_name, truncate

_log = logging.getLogger(__name__)
_ctf_repo = CTFRepository()
_challenge_repo = ChallengeRepository()
_escape = discord.utils.escape_markdown
_SILENT = discord.AllowedMentions.none()


def is_submitted(challenge: dict) -> bool:
    """Check if the flag of a challenge was submitted on the CTF site."""
    # Challenges from before the bot made the difference count as submitted.
    return challenge["solved"] and challenge.get("submitted", True)


def status_icon(challenge: dict) -> str:
    """Pick the emoji that shows where a challenge stands."""
    if not challenge["solved"]:
        return Emojis.ACTIVE if challenge["players"] else Emojis.UNSOLVED
    if not is_submitted(challenge):
        return Emojis.FLAG
    return Emojis.FIRST_BLOOD if challenge["blooded"] else Emojis.SOLVED


def notes_text(guild: discord.Guild, challenge: dict, last: int, max_len: int) -> str:
    """Show the last progress notes of a challenge, the latest one first."""
    lines = [
        f"{Emojis.CLIPBOARD} {mention(guild, note['by'])} <t:{note['at']}:R>: "
        + truncate(note["text"], max_len)
        for note in reversed(challenge.get("notes", [])[-last:])
    ]
    return "\n".join(lines)


def solver_text(guild: discord.Guild, challenge: dict) -> str:
    """Describe who solved a challenge."""
    solver = challenge.get("solver")
    helpers = [player for player in challenge["players"] if player != solver]
    if solver:
        text = mention(guild, solver)
    elif challenge.get("site_solver"):
        text = f"**{_escape(challenge['site_solver'])}**"
    elif helpers:
        return ", ".join(mention(guild, player) for player in helpers)
    else:
        return "the team"
    if helpers:
        text += f" (with {', '.join(mention(guild, player) for player in helpers)})"
    return text


def announcement_embed(guild: discord.Guild, challenge: dict) -> discord.Embed:
    """Build the message that shows a challenge and who is on it."""
    icon = status_icon(challenge)
    if challenge["solved"]:
        status = f"Solved by {solver_text(guild, challenge)}"
        colour = EmbedColours.SUCCESS
        if not is_submitted(challenge):
            status += "\n**The flag isn't submitted yet**"
            colour = discord.Colour.orange()
    elif challenge["players"]:
        players = ", ".join(mention(guild, p) for p in challenge["players"])
        status = f"Claimed by {players}"
        colour = EmbedColours.INFO
    else:
        icon, status, colour = Emojis.BELL, "Nobody is on it yet", discord.Colour.gold()

    if notes := notes_text(guild, challenge, last=1, max_len=200):
        status += f"\n{notes}"
    points = f" · {challenge['value']} points" if challenge.get("value") else ""
    return discord.Embed(
        title=truncate(f"{icon} {_escape(challenge['name'])}", 256),
        description=truncate(f"{_escape(challenge['category'])}{points}\n{status}"),
        colour=colour,
    )


def details_embed(challenge: dict, details: Optional[Challenge]) -> discord.Embed:
    """Build the message pinned in a challenge's thread."""
    parts = []
    if details:
        if details.description:
            parts.append(details.description)
        if details.connection_info:
            parts.append(f"`{details.connection_info}`")
        if details.files:
            files = (
                f"- [{f.name}]({f.url})" if f.name else f"- {f.url}"
                for f in details.files
            )
            parts.append("**Files**\n" + "\n".join(files))
        if details.tags:
            parts.append(f"**Tags:** {', '.join(details.tags)}")

    points = f" · {challenge['value']} points" if challenge.get("value") else ""
    embed = discord.Embed(
        title=truncate(_escape(challenge["name"]), 256),
        description=truncate("\n\n".join(parts) or "No description.", 4096),
        colour=EmbedColours.INFO,
    )
    embed.set_footer(text=truncate(f"{challenge['category']}{points}"))
    for image in (details.images if details else None) or []:
        if image.url.startswith("http"):
            embed.set_image(url=image.url)
            break
    return embed


async def add_challenge(
    guild: discord.Guild,
    ctf: dict,
    name: str,
    category: str,
    platform_id: Optional[str] = None,
    details: Optional[Challenge] = None,
    solved: bool = False,
    site_solver: Optional[str] = None,
) -> dict:
    """Add a challenge to a CTF, with its thread and its announcement.

    Args:
        guild: The Discord guild.
        ctf: The CTF document.
        name: The challenge name.
        category: The challenge category.
        platform_id: The ID of the challenge on the CTF site.
        details: What the CTF site says about it.
        solved: Whether it's already solved, in which case the solve isn't announced.
        site_solver: Who solved it, by their name on the CTF site.

    Returns:
        The challenge document.
    """
    text_channel = await get_challenge_category_channel(
        guild, get_ctf_category(guild, ctf), category
    )
    thread_name = sanitize_channel_name(name).strip("-")[:80] or "challenge"
    # What the CTF site reports as solved has been submitted by definition.
    prefix = ThreadPrefixes.get_prefix(solved, False)
    thread = await text_channel.create_thread(
        name=f"{prefix}{thread_name}", type=discord.ChannelType.public_thread
    )

    member = match_member(guild, ctf, site_solver)
    challenge = {
        "_id": ObjectId(),
        "id": platform_id,
        "name": name,
        "category": category,
        "value": details.value if details else None,
        "thread": thread.id,
        "solved": solved,
        "submitted": solved,
        "blooded": False,
        "players": [],
        "solver": member.name if member else None,
        "site_solver": site_solver,
        "announcement": None,
        "solve_time": int(time.time()) if solved else None,
        "solve_announcement": None,
        "flag": None,
        "notes": [],
        "details": None,
    }
    # Saved before anything else is sent, so a failure further down can't make the next
    # sync create the challenge a second time.
    _challenge_repo.create(challenge)
    _ctf_repo.add_challenge(ctf["_id"], challenge["_id"])
    ctf["challenges"].append(challenge["_id"])

    message = await thread.send(
        embed=details_embed(challenge, details), view=thread_view(challenge)
    )
    challenge["details"] = message.id
    _challenge_repo.update_by_id(challenge["_id"], {"$set": {"details": message.id}})
    await message.pin()

    if channel := get_ctf_channel(guild, ctf, "announcements"):
        announcement = await channel.send(
            embed=announcement_embed(guild, challenge),
            view=announcement_view(challenge),
            silent=True,
        )
        challenge["announcement"] = announcement.id
        _challenge_repo.update_by_id(
            challenge["_id"], {"$set": {"announcement": announcement.id}}
        )
    return challenge


async def refresh_announcement(
    guild: discord.Guild, ctf: dict, challenge: dict
) -> None:
    """Bring a challenge's announcement up to date with the database."""
    channel = get_ctf_channel(guild, ctf, "announcements")
    if channel is None or not challenge.get("announcement"):
        return
    try:
        await channel.get_partial_message(challenge["announcement"]).edit(
            embed=announcement_embed(guild, challenge),
            view=announcement_view(challenge),
        )
    except discord.NotFound:
        _log.info("The announcement of %s was deleted", challenge["name"])


async def claim(
    guild: discord.Guild, ctf: dict, challenge: dict, member: discord.Member
) -> bool:
    """Put a member on a challenge.

    Returns:
        False if they already were on it.
    """
    new = _challenge_repo.claim(challenge["_id"], member.name)
    # Even if they already claimed it, they may have left the thread since.
    if thread := await get_challenge_thread(guild, challenge):
        await thread.add_user(member)
        if new:
            await thread.send(f"{member.mention} is on it {Emojis.HANDSHAKE}")
    if new:
        challenge = _challenge_repo.find_by_id(challenge["_id"])
        await refresh_announcement(guild, ctf, challenge)
    return new


async def open_thread(
    guild: discord.Guild, ctf: dict, challenge: dict, member: discord.Member
) -> None:
    """Add a member to the thread of a challenge without claiming it."""
    if thread := await get_challenge_thread(guild, challenge):
        await thread.add_user(member)


async def unclaim(
    guild: discord.Guild, ctf: dict, challenge: dict, member: discord.Member
) -> bool:
    """Take a member off a challenge. What they wrote about it stays.

    Returns:
        False if they weren't on it.
    """
    if not _challenge_repo.unclaim(challenge["_id"], member.name):
        return False
    challenge = _challenge_repo.find_by_id(challenge["_id"])
    await refresh_announcement(guild, ctf, challenge)
    return True


def match_member(
    guild: discord.Guild, ctf: dict, site_name: Optional[str]
) -> Optional[discord.Member]:
    """Find the player of a CTF who goes by the same name on the CTF site."""
    if not site_name:
        return None
    wanted = site_name.strip().casefold()
    role = guild.get_role(ctf["guild_role"])
    matches = [
        member
        for member in (role.members if role else [])
        if wanted
        in {n.casefold() for n in (member.name, member.global_name, member.nick) if n}
    ]
    return matches[0] if len(matches) == 1 else None


async def mark_solved(
    guild: discord.Guild,
    ctf: dict,
    challenge: dict,
    member: Optional[discord.Member] = None,
    site_solver: Optional[str] = None,
    flag: Optional[str] = None,
    first_blood: bool = False,
    submitted: bool = False,
) -> bool:
    """Mark a challenge as solved, announce it and tell those who were on it.

    Args:
        guild: The Discord guild.
        ctf: The CTF document.
        challenge: The challenge document.
        member: Who solved it, if known.
        site_solver: Who solved it, by their name on the CTF site.
        flag: The flag, for the record.
        first_blood: Whether our team was the first to solve it.
        submitted: Whether the flag was submitted on the CTF site.

    Returns:
        False if it was already solved.
    """
    member = member or match_member(guild, ctf, site_solver)
    if not _challenge_repo.set_solved(
        challenge["_id"],
        True,
        submitted=submitted,
        blooded=first_blood,
        solver=member.name if member else None,
        site_solver=site_solver,
        solve_time=int(time.time()),
        flag=flag,
        ignore_site=False,
    ):
        return False
    challenge = _challenge_repo.find_by_id(challenge["_id"])
    solver = solver_text(guild, challenge)

    if channel := get_ctf_channel(guild, ctf, "solves"):
        message = await channel.send(embed=solve_embed(guild, challenge))
        _challenge_repo.update_by_id(
            challenge["_id"], {"$set": {"solve_announcement": message.id}}
        )

    await refresh_announcement(guild, ctf, challenge)
    if thread := await get_challenge_thread(guild, challenge):
        # Everyone who claimed it should know that they can stop.
        others = [
            player
            for name in challenge["players"]
            if (player := discord.utils.get(guild.members, name=name))
            and player != member
        ]
        text = f"{Emojis.CELEBRATION} Solved by {solver}!"
        if others:
            pings = " ".join(player.mention for player in others)
            text += f"\n{pings} you can stop working on it."
        if not submitted:
            text += (
                "\n**The flag isn't submitted yet.** Once it's in on the CTF site, "
                "press **Submitted**, unless the site is connected: then I'll notice."
            )
        await thread.send(
            text,
            view=thread_view(challenge),
            allowed_mentions=discord.AllowedMentions(
                everyone=False, roles=False, users=others
            ),
        )
        if flag:
            await thread.send(
                f"{Emojis.FLAG} ||{_escape(flag)}||", allowed_mentions=_SILENT
            )
        in_background(_show_status(ctf, challenge, thread))
    return True


def solve_embed(guild: discord.Guild, challenge: dict) -> discord.Embed:
    """Build the announcement of a solve."""
    if not is_submitted(challenge):
        title, colour = f"{Emojis.FLAG} Flag found!", discord.Colour.orange()
    elif challenge["blooded"]:
        title, colour = f"{Emojis.FIRST_BLOOD} First blood!", EmbedColours.FIRST_BLOOD
    else:
        title = f"{Emojis.CELEBRATION} Challenge solved!"
        colour = EmbedColours.SUCCESS
    text = (
        f"**{_escape(challenge['name'])}** ({_escape(challenge['category'])}) "
        f"by {solver_text(guild, challenge)}"
    )
    if not is_submitted(challenge):
        text += "\nNot submitted yet"
    embed = discord.Embed(title=title, description=truncate(text), colour=colour)
    solver = challenge.get("solver")
    if solver and (member := discord.utils.get(guild.members, name=solver)):
        embed.set_thumbnail(url=member.display_avatar.url)
    return embed


async def mark_submitted(
    guild: discord.Guild, ctf: dict, challenge: dict, first_blood: bool = False
) -> bool:
    """Note that the flag of a solved challenge was submitted on the CTF site.

    Args:
        guild: The Discord guild.
        ctf: The CTF document.
        challenge: The challenge document.
        first_blood: Whether our team was the first to solve it.

    Returns:
        False if it already was.
    """
    if not _challenge_repo.set_submitted(challenge["_id"], blooded=first_blood):
        return False
    challenge = _challenge_repo.find_by_id(challenge["_id"])

    channel = get_ctf_channel(guild, ctf, "solves")
    if channel and challenge.get("solve_announcement"):
        try:
            await channel.get_partial_message(challenge["solve_announcement"]).edit(
                embed=solve_embed(guild, challenge)
            )
        except discord.NotFound:
            pass
    await refresh_announcement(guild, ctf, challenge)
    if thread := await get_challenge_thread(guild, challenge):
        await thread.send(
            f"{Emojis.SUCCESS} Submitted.", view=thread_view(challenge), silent=True
        )
        in_background(_show_status(ctf, challenge, thread))
    return True


async def add_note(
    guild: discord.Guild,
    ctf: dict,
    challenge: dict,
    member: discord.Member,
    text: str,
) -> None:
    """Add a progress note to a challenge, and show it wherever people look first."""
    note = {"by": member.name, "text": text.strip(), "at": int(time.time())}
    _challenge_repo.add_note(challenge["_id"], note)
    challenge = _challenge_repo.find_by_id(challenge["_id"])
    await refresh_announcement(guild, ctf, challenge)

    thread = await get_challenge_thread(guild, challenge)
    if thread is None:
        return
    await thread.send(
        f"{Emojis.CLIPBOARD} **Progress by {member.mention}**\n{note['text']}",
        allowed_mentions=_SILENT,
    )
    if challenge.get("details"):
        try:
            message = await thread.fetch_message(challenge["details"])
        except discord.NotFound:
            return
        if message.embeds:
            embed = message.embeds[0].clear_fields()
            embed.add_field(
                name="Progress so far",
                value=truncate(notes_text(guild, challenge, last=5, max_len=180)),
            )
            await message.edit(embed=embed)


async def reopen(guild: discord.Guild, ctf: dict, challenge: dict) -> bool:
    """Undo a solve.

    The site sync leaves the challenge alone from then on, otherwise it would mark it as
    solved again two minutes later.

    Returns:
        False if it wasn't solved.
    """
    if not _challenge_repo.set_solved(
        challenge["_id"],
        False,
        submitted=False,
        blooded=False,
        solver=None,
        site_solver=None,
        solve_time=None,
        solve_announcement=None,
        ignore_site=True,
    ):
        return False

    channel = get_ctf_channel(guild, ctf, "solves")
    if channel and challenge.get("solve_announcement"):
        try:
            await channel.get_partial_message(challenge["solve_announcement"]).delete()
        except discord.NotFound:
            pass

    challenge = _challenge_repo.find_by_id(challenge["_id"])
    await refresh_announcement(guild, ctf, challenge)
    if thread := await get_challenge_thread(guild, challenge):
        await thread.send(
            f"{Emojis.ACTIVE} Reopened.", view=thread_view(challenge), silent=True
        )
        in_background(_show_status(ctf, challenge, thread))
    return True


async def _show_status(ctf: dict, challenge: dict, thread: discord.Thread) -> None:
    """Update the emojis in the names of the thread and of its parent channel."""
    prefixes = (
        ThreadPrefixes.SOLVED,
        ThreadPrefixes.UNSOLVED,
        ThreadPrefixes.FIRST_BLOOD,
        ThreadPrefixes.FOUND,
    )
    name = thread.name
    for prefix in prefixes:
        name = name.removeprefix(prefix)
    if challenge["solved"] and not is_submitted(challenge):
        prefix = ThreadPrefixes.FOUND
    else:
        prefix = ThreadPrefixes.get_prefix(challenge["solved"], challenge["blooded"])
    name = f"{prefix}{name}"[:100]

    renames = []
    if name != thread.name:
        renames.append(thread.edit(name=name))
    if thread.parent:
        renames.append(update_category_channel(ctf, thread.parent, challenge))
    await asyncio.gather(*renames)


async def update_category_channel(
    ctf: dict, channel: discord.TextChannel, challenge: dict
) -> None:
    """Show in a category channel's name whether it has anything left to solve."""
    category = challenge["category"].casefold()
    done = all(
        c["solved"]
        for c in _challenge_repo.find_by_ctf(ctf)
        if c["category"].casefold() == category
    )
    wanted, others = (
        (Emojis.MAXED, (Emojis.ACTIVE, Emojis.SLEEPING))
        if done
        else (Emojis.ACTIVE, (Emojis.MAXED, Emojis.SLEEPING))
    )
    for other in others:
        if channel.name.startswith(other):
            await channel.edit(name=wanted + channel.name.removeprefix(other))
            return


async def delete_challenge(guild: discord.Guild, ctf: dict, challenge: dict) -> None:
    """Delete a challenge and its thread. The site sync won't bring it back."""
    update: dict = {"$pull": {"challenges": challenge["_id"]}}
    if challenge.get("id"):
        update["$addToSet"] = {"ignored": challenge["id"]}
    _ctf_repo.update_by_id(ctf["_id"], update)
    _challenge_repo.delete(challenge["_id"])

    channel = get_ctf_channel(guild, ctf, "announcements")
    if channel and challenge.get("announcement"):
        try:
            await channel.get_partial_message(challenge["announcement"]).delete()
        except discord.NotFound:
            pass
    if thread := await get_challenge_thread(guild, challenge):
        await thread.delete()
