"""The parts of the server that the bot takes care of outside of the CTFs.

These are the CTF Admin role, the channel for admin commands, and one message in each
command channel that explains what can be done there.
"""

import asyncio
import logging
from typing import Optional

import discord
from components.ctf_buttons import join_view
from constants import EmbedColours, Emojis
from db.settings import get_setting, save_setting
from services.ctfs import joinable

_log = logging.getLogger(__name__)
_lock = asyncio.Lock()

ADMIN_ROLE = "CTF Admin"
ADMIN_CHANNEL = "ctfbot-admin"
GUIDE_CHANNEL = "ctfbot-commands"

GUIDE = f"""\
**Playing**
1. Press **Join** on a CTF below to get into its channels.
2. New challenges show up in its {Emojis.MEGAPHONE} channel. Press **Claim** to say \
you're on one. Its thread is open to everyone in the CTF.
3. Found something? Press **Add progress**, so the next person doesn't start from 0. \
Can't do it? Press **Unclaim**.
4. Submit the flag on the CTF site, with your own account. I never do it for you.
5. The challenge gets marked as solved by itself within 2 minutes, and everyone who \
claimed it gets pinged.
6. Can't submit right away, or the site isn't connected? Press **Flag found**, then \
**Submitted** once it's in.

**What the icons mean**
{Emojis.UNSOLVED} not solved · {Emojis.ACTIVE} claimed · {Emojis.FLAG} flag found, not \
submitted · {Emojis.SOLVED} solved · {Emojis.FIRST_BLOOD} first blood

**Commands, in a CTF's channels**
`/status`: what's solved, who's on what and what's left
`/chal`: add a challenge by hand
`/import`: add all the challenges from a file
`/progress`: write down what you found, in a challenge's thread
`/solved`: mark a thread's challenge as solved, with who did it and the flag
`/manage`: connect the CTF site, check it now, or leave the CTF

**Commands, anywhere**
`/ctftime current`, `upcoming` and `top`: CTFs and rankings
`/help`: this guide

**Connecting the CTF site**
Once per CTF, someone from the team uses `/manage` with their own CTFd access token \
(Settings > Access Tokens on the site), or the team's rCTF invite link. Challenges and \
solves then show up by themselves.

Starting, archiving and deleting CTFs is up to people with the **{ADMIN_ROLE}** role.
"""

ADMIN_GUIDE = f"""\
These only work in this channel, for people with the **{ADMIN_ROLE}** role and for \
server admins.

`/new`: start a CTF. It creates the channels, and puts a **Join** button in the guide \
that everyone sees
`/admin`: pick a CTF, then:
- connect its site, change the token or disconnect it
- add people, or make it private
- rename it, or archive it (read-only, nothing is lost)
- delete a challenge, or the whole CTF

`/ctftime pull`: create Discord events for the CTFs of the coming week
`/ctftime setchannel`: choose where reminders are sent

To make someone a CTF admin, give them the **{ADMIN_ROLE}** role. It only gives access \
to this channel and to Discord events, not to the rest of the server.
"""


def guide_embed() -> discord.Embed:
    """Build the guide for players."""
    return discord.Embed(
        title="How to use the CTF bot", description=GUIDE, colour=EmbedColours.INFO
    ).set_footer(text="Based on Eruditus, by hfz1337")


def is_ctf_admin(member: discord.Member | discord.User) -> bool:
    """Check if someone may use the admin commands."""
    if not hasattr(member, "guild_permissions"):
        return False  # In private messages, there are no roles.
    if member.guild_permissions.administrator:
        return True
    role_id = get_setting("admin_role")
    return role_id is not None and any(role.id == role_id for role in member.roles)


def admin_channel_id() -> Optional[int]:
    """Get the ID of the channel for admin commands."""
    return get_setting("admin_channel")


def is_guide_channel(channel_id: Optional[int]) -> bool:
    """Check if a channel is the one with the guide, which should stay tidy."""
    return channel_id is not None and channel_id == get_setting("guide_channel")


async def set_up(guild: discord.Guild) -> None:
    """Create whatever is missing, and bring the messages up to date.

    It's safe to call at any time: what exists is found by its ID, so it can be renamed.
    """
    async with _lock:
        role = await _get_or_create_role(guild)
        channel = await _get_or_create_admin_channel(guild, role)
        await _keep_message(
            channel,
            "admin_guide_message",
            discord.Embed(
                title="Admin commands",
                description=ADMIN_GUIDE,
                colour=EmbedColours.INFO,
            ),
        )
        await _update_guide(guild)


async def refresh_guide(guild: discord.Guild) -> None:
    """Update the join buttons of the guide, after CTFs changed."""
    async with _lock:
        await _update_guide(guild)


async def _update_guide(guild: discord.Guild) -> None:
    channel = _find(guild.text_channels, "guide_channel", GUIDE_CHANNEL)
    if channel is None:
        _log.warning("There's no #%s channel to put the guide in", GUIDE_CHANNEL)
        return
    view = join_view(*joinable(guild), named=True)
    await _keep_message(channel, "guide_message", guide_embed(), view)


def _find(candidates: list, setting: str, name: str):
    """Find something by its saved ID, or by its name the first time."""
    found = discord.utils.get(candidates, id=get_setting(setting))
    if found is None and (found := discord.utils.get(candidates, name=name)):
        save_setting(setting, found.id)
    return found


async def _get_or_create_role(guild: discord.Guild) -> discord.Role:
    role = _find(guild.roles, "admin_role", ADMIN_ROLE)
    if role is None:
        # The permission on events is what makes Discord show them the admin commands.
        role = await guild.create_role(
            name=ADMIN_ROLE,
            permissions=discord.Permissions(manage_events=True),
            colour=discord.Colour.gold(),
            reason="Role for the CTF bot's admin commands",
        )
        save_setting("admin_role", role.id)
    return role


async def _get_or_create_admin_channel(
    guild: discord.Guild, role: discord.Role
) -> discord.TextChannel:
    channel = _find(guild.text_channels, "admin_channel", ADMIN_CHANNEL)
    if channel is None:
        visible = discord.PermissionOverwrite(read_messages=True, send_messages=True)
        guide = _find(guild.text_channels, "guide_channel", GUIDE_CHANNEL)
        channel = await guild.create_text_channel(
            name=ADMIN_CHANNEL,
            category=guide.category if guide else None,
            overwrites={
                guild.default_role: discord.PermissionOverwrite(read_messages=False),
                role: visible,
                guild.me: visible,
            },
            reason="Channel for the CTF bot's admin commands",
        )
        save_setting("admin_channel", channel.id)
    return channel


async def _keep_message(
    channel: discord.TextChannel,
    setting: str,
    embed: discord.Embed,
    view: Optional[discord.ui.View] = None,
) -> None:
    """Keep a single message up to date in a channel, sending it if it's gone."""
    if view is not None and not view.children:
        view = None
    if message_id := get_setting(setting):
        try:
            await channel.get_partial_message(message_id).edit(embed=embed, view=view)
            return
        except discord.NotFound:
            pass
    options = {"view": view} if view else {}
    message = await channel.send(embed=embed, silent=True, **options)
    save_setting(setting, message.id)
