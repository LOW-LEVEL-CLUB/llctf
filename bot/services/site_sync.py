"""Keeping the challenges in line with the CTF site. This only ever reads the site."""

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, Optional

import aiohttp
import discord
from bson import ObjectId
from constants import Emojis
from db.challenge_repository import ChallengeRepository
from db.ctf_repository import CTFRepository
from platforms import Platform, PlatformCTX, PlatformError
from platforms.base import Challenge
from services import challenges as tracker
from utils.discord import (
    get_challenge_thread,
    get_ctf_channel,
    get_ctf_general_channel,
    get_ctf_role,
    in_background,
)

_log = logging.getLogger(__name__)
_ctf_repo = CTFRepository()
_challenge_repo = ChallengeRepository()
_locks: defaultdict[ObjectId, asyncio.Lock] = defaultdict(asyncio.Lock)

TIMEOUT = 100
# Failed syncs in a row before the team is told, so a hiccup doesn't bother anyone.
FAILURES_BEFORE_WARNING = 5


@dataclass
class SyncResult:
    """What a sync changed."""

    added: int = 0
    solved: int = 0
    submitted: int = 0
    failed: int = 0

    def __str__(self) -> str:
        text = f"{self.added} new, {self.solved} newly solved"
        if self.submitted:
            text += f", {self.submitted} confirmed as submitted"
        return f"{text}, {self.failed} failed" if self.failed else text


def is_connected(ctf: dict) -> bool:
    """Check if we have what it takes to read the CTF site.

    Logins with a password, saved by older versions of the bot, don't count.
    """
    credentials = ctf["credentials"]
    return bool(
        credentials.get("url")
        and (credentials.get("token") or credentials.get("teamToken"))
    )


def get_platform(ctf: dict) -> Platform:
    """Get the platform a connected CTF runs on."""
    credentials = ctf["credentials"]
    return Platform.CTFd if credentials.get("token") else Platform.RCTF


async def sync_with_site(guild: discord.Guild, ctf: dict) -> SyncResult:
    """Import new challenges and mark the ones we solved on the CTF site.

    Raises:
        PlatformError: if the site can't be read.
    """
    known = {
        challenge["id"]
        for challenge in _challenge_repo.find_by_ctf(ctf)
        if challenge["id"]
    } | set(ctf.get("ignored", []))
    ctx = PlatformCTX.from_credentials(dict(ctf["credentials"]))
    platform = get_platform(ctf).impl
    try:
        async with asyncio.timeout(TIMEOUT):
            challenges = [c async for c in platform.pull_challenges(ctx, known)]
            solves = await platform.get_solves(ctx)
    except TimeoutError:
        raise PlatformError("the site took too long to answer") from None
    except aiohttp.ClientError as err:
        _log.info("Couldn't reach %s: %s", ctf["credentials"]["url"], err)
        raise PlatformError("couldn't reach the site") from None

    return await apply(guild, ctf, challenges, solves)


async def apply(
    guild: discord.Guild,
    ctf: dict,
    challenges: Iterable[Challenge],
    solves: Optional[dict[str, Optional[str]]] = None,
) -> SyncResult:
    """Bring a CTF in line with a list of challenges.

    Challenges that aren't in the list are left alone.

    Args:
        guild: The Discord guild.
        ctf: The CTF document.
        challenges: The challenges on the CTF site.
        solves: The IDs of the ones we solved, and who solved them.
    """
    solves = solves or {}
    result = SyncResult()
    new = []
    touched = {}

    async with _locks[ctf["_id"]]:
        # It may have changed while the site was being read.
        ctf = _ctf_repo.find_by_id(ctf["_id"])
        if ctf is None or ctf["archived"]:
            return result
        ignored = set(ctf.get("ignored", []))
        existing = _challenge_repo.find_by_ctf(ctf)
        by_id = {c["id"]: c for c in existing if c["id"]}
        # Challenges added by hand, before the site was connected.
        by_name = {_key(c["name"], c["category"]): c for c in existing if not c["id"]}
        # A plain list has no IDs, so its challenges can only be told apart by name.
        any_by_name = {_key(c["name"], c["category"]): c for c in existing}

        for challenge in challenges:
            if challenge.id and challenge.id in ignored:
                continue
            name = challenge.name.strip() or "Unnamed"
            category = challenge.category.strip().title() or "Other"
            solved = challenge.solved_by_me or challenge.id in solves
            solver = solves.get(challenge.id)

            if not challenge.id:
                document = any_by_name.get(_key(name, category))
            elif not (document := by_id.get(challenge.id)):
                if document := by_name.pop(_key(name, category), None):
                    _challenge_repo.update_by_id(
                        document["_id"], {"$set": {"id": challenge.id}}
                    )

            try:
                if document is None:
                    document = await tracker.add_challenge(
                        guild,
                        ctf,
                        name=name,
                        category=category,
                        platform_id=challenge.id or None,
                        details=challenge,
                        solved=solved,
                        site_solver=solver,
                    )
                    if challenge.id:
                        by_id[challenge.id] = document
                    any_by_name[_key(name, category)] = document
                    result.added += 1
                    touched[category] = document
                    if not solved:
                        new.append(name)
                elif document.get("ignore_site"):
                    pass
                elif solved and not document["solved"]:
                    result.solved += await tracker.mark_solved(
                        guild,
                        ctf,
                        document,
                        site_solver=solver,
                        first_blood=challenge.solves == 1,
                        submitted=True,
                    )
                elif solved and not tracker.is_submitted(document):
                    # Someone marked it as solved here before submitting the flag.
                    result.submitted += await tracker.mark_submitted(
                        guild, ctf, document, first_blood=challenge.solves == 1
                    )
            except discord.HTTPException:
                _log.exception("Couldn't sync the challenge %s", name)
                result.failed += 1

    for document in touched.values():
        thread = await get_challenge_thread(guild, document)
        if thread and thread.parent:
            in_background(tracker.update_category_channel(ctf, thread.parent, document))
    if new:
        await _announce_new(guild, ctf, new)
    return result


async def sync_quietly(guild: discord.Guild, ctf: dict) -> None:
    """Sync a CTF from the background task, warning the team if it keeps failing."""
    try:
        await sync_with_site(guild, ctf)
    except PlatformError as err:
        _log.info("Couldn't sync %s: %s", ctf["name"], err)
        failures = ctf.get("sync_failures", 0) + 1
        _ctf_repo.update_by_id(ctf["_id"], {"$set": {"sync_failures": failures}})
        general = get_ctf_general_channel(guild, ctf)
        if failures == FAILURES_BEFORE_WARNING and general:
            await general.send(
                f"{Emojis.WARNING} I can't read the CTF site: "
                f"{discord.utils.escape_markdown(str(err))}. I'll keep trying. If the "
                "access token expired, use `/manage` to connect again.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
    else:
        if ctf.get("sync_failures"):
            _ctf_repo.update_by_id(ctf["_id"], {"$set": {"sync_failures": 0}})


def _key(name: str, category: str) -> tuple[str, str]:
    return name.strip().casefold(), category.strip().casefold()


async def _announce_new(guild: discord.Guild, ctf: dict, names: list[str]) -> None:
    """Ping the players once for the whole batch, rather than once per challenge."""
    channel = get_ctf_channel(guild, ctf, "announcements")
    role = get_ctf_role(guild, ctf)
    if channel is None or role is None:
        return
    what = (
        f"**{discord.utils.escape_markdown(names[0])}** is out"
        if len(names) == 1
        else f"{len(names)} new challenges"
    )
    await channel.send(
        f"{Emojis.BELL} {role.mention} {what}! Press **Claim** on the ones you want.",
        allowed_mentions=discord.AllowedMentions(roles=[role]),
    )
