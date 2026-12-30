"""Managing a CTF as a whole."""

import discord
from constants import Emojis
from db.challenge_repository import ChallengeRepository
from db.ctf_repository import CTFRepository
from utils.discord import (
    get_ctf_category,
    get_ctf_general_channel,
    get_ctf_role,
    in_background,
)

_ctf_repo = CTFRepository()
_challenge_repo = ChallengeRepository()


def is_on_discord(guild: discord.Guild, ctf: dict) -> bool:
    """Check that a CTF's role and channels weren't deleted by hand."""
    return bool(get_ctf_role(guild, ctf) and get_ctf_category(guild, ctf))


def joinable(guild: discord.Guild) -> list[dict]:
    """List the running CTFs that anyone can join."""
    return [
        ctf
        for ctf in _ctf_repo.find_active()
        if not ctf.get("private") and is_on_discord(guild, ctf)
    ]


async def join(guild: discord.Guild, ctf: dict, member: discord.Member) -> bool:
    """Give a member access to a CTF.

    Returns:
        False if the CTF's role is gone.
    """
    role = get_ctf_role(guild, ctf)
    if role is None:
        return False
    if role not in member.roles:
        await member.add_roles(role)
        if general := get_ctf_general_channel(guild, ctf):
            await general.send(f"{member.mention} joined the battle {Emojis.SWORD}")
    return True


async def leave(guild: discord.Guild, ctf: dict, member: discord.Member) -> None:
    """Take a member out of a CTF, along with their claims on unsolved challenges."""
    for challenge in _challenge_repo.find_by_ctf(ctf):
        if not challenge["solved"]:
            _challenge_repo.unclaim(challenge["_id"], member.name)
    if role := get_ctf_role(guild, ctf):
        await member.remove_roles(role)


async def rename(guild: discord.Guild, ctf: dict, name: str) -> None:
    """Rename a CTF, its category and its role."""
    _ctf_repo.set_name(ctf["_id"], name)
    if role := get_ctf_role(guild, ctf):
        await role.edit(name=name)
    if category := get_ctf_category(guild, ctf):
        icon = category.name.split(" ")[0]
        icons = (Emojis.LIVE, Emojis.PENDING, Emojis.ENDED, Emojis.LOCKED)
        prefix = f"{icon} " if icon in icons else ""
        in_background(category.edit(name=f"{prefix}{name}"[:100]))


async def archive(guild: discord.Guild, ctf: dict) -> None:
    """End a CTF and make its channels read-only, except for #general.

    Nothing is deleted, except for the access to the CTF site.
    """
    _ctf_repo.set_archived(ctf["_id"], archived=True, ended=True)
    _ctf_repo.disconnect(ctf["_id"])

    category = get_ctf_category(guild, ctf)
    role = get_ctf_role(guild, ctf)
    if category is None:
        return

    if role:
        read_only = discord.PermissionOverwrite(
            read_messages=True,
            send_messages=False,
            send_messages_in_threads=False,
            create_public_threads=False,
            create_private_threads=False,
        )
        general = get_ctf_general_channel(guild, ctf)
        for channel in category.text_channels:
            if channel != general:
                await channel.set_permissions(role, overwrite=read_only)
    in_background(category.edit(name=f"{Emojis.LOCKED} {ctf['name']}"[:100]))


async def delete(guild: discord.Guild, ctf: dict) -> None:
    """Delete a CTF: its channels, their messages, its role and its challenges."""
    if category := get_ctf_category(guild, ctf):
        for channel in category.channels:
            await channel.delete()
        await category.delete()
    if role := get_ctf_role(guild, ctf):
        await role.delete()
    for challenge_id in ctf["challenges"]:
        _challenge_repo.delete(challenge_id)
    _ctf_repo.delete(ctf["_id"])
