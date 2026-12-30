"""Stand-ins for Discord and for the CTF sites."""

import itertools
from types import SimpleNamespace

import discord
from aiohttp import web

_ids = itertools.count(1000)


class Message:
    def __init__(self, channel, content=None, embed=None, view=None, **kwargs):
        self.id = next(_ids)
        self.channel, self.content = channel, content
        self.embed, self.view, self.kwargs = embed, view, kwargs
        self.pinned = False

    async def pin(self):
        self.pinned = True

    async def edit(self, **kwargs):
        if self not in self.channel.messages:
            raise discord.NotFound(SimpleNamespace(status=404, reason=""), "gone")
        for key, value in kwargs.items():
            setattr(self, key, value)

    async def delete(self):
        self.channel.messages.remove(self)

    @property
    def embeds(self):
        return [self.embed] if self.embed else []

    @property
    def buttons(self):
        return [item.item.label for item in self.view.children] if self.view else []


class Channel:
    def __init__(self, guild, name, category=None, parent=None):
        self.id = next(_ids)
        self.guild, self.name, self.category, self.parent = (
            guild,
            name,
            category,
            parent,
        )
        self.messages, self.users, self.overwrites = [], [], {}
        self.mention = f"<#{self.id}>"

    @property
    def category_id(self):
        return self.category.id if self.category else None

    async def send(self, content=None, **kwargs):
        self.messages.append(Message(self, content, **kwargs))
        return self.messages[-1]

    def get_partial_message(self, message_id):
        for message in self.messages:
            if message.id == message_id:
                return message
        return Message(self)

    async def fetch_message(self, message_id):
        return self.get_partial_message(message_id)

    async def create_thread(self, name, type):
        if self.guild.fail_on and self.guild.fail_on in name:
            raise discord.HTTPException(SimpleNamespace(status=500, reason=""), "no")
        thread = Thread(self.guild, name, self.category, self)
        thread.kind = type
        self.guild.threads.append(thread)
        return thread

    async def edit(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)

    async def set_permissions(self, target, overwrite):
        self.overwrites[target] = overwrite

    async def add_user(self, member):
        self.users.append(member)

    async def purge(self, limit):
        del self.messages[-limit:]

    async def delete(self):
        for channels in (self.guild.text_channels, self.guild.threads):
            if self in channels:
                channels.remove(self)


class Thread(Channel, discord.Thread):
    """Passes for a real thread in isinstance checks."""

    __slots__ = ("__dict__",)

    id = name = guild = category = parent = category_id = mention = None

    @property
    def category_id(self):  # noqa: F811
        return self.category.id


class Category:
    def __init__(self, guild, name):
        self.id, self.guild, self.name = next(_ids), guild, name

    @property
    def text_channels(self):
        return [c for c in self.guild.text_channels if c.category is self]

    channels = text_channels

    async def edit(self, **kwargs):
        self.name = kwargs["name"]

    async def delete(self):
        self.guild.categories.remove(self)


class Role:
    def __init__(self, guild, name):
        self.id, self.guild, self.name = next(_ids), guild, name
        self.mention = f"<@&{self.id}>"

    @property
    def members(self):
        return [m for m in self.guild.members if self in m.roles]

    async def edit(self, name):
        self.name = name

    async def delete(self):
        self.guild.roles.remove(self)


class Member:
    def __init__(self, guild, name, global_name=None, nick=None, server_admin=False):
        self.guild_permissions = discord.Permissions(administrator=server_admin)
        self.id, self.name = next(_ids), name
        self.global_name, self.nick, self.roles = global_name, nick, []
        self.mention = f"<@{self.id}>"
        self.display_avatar = SimpleNamespace(url="https://cdn.example.com/a.png")
        guild.members.append(self)

    async def add_roles(self, role):
        self.roles.append(role)

    async def remove_roles(self, role):
        self.roles.remove(role)


class Guild:
    def __init__(self):
        self.text_channels, self.threads, self.categories = [], [], []
        self.roles, self.members, self.scheduled_events = [], [], []
        self.fail_on = None
        self.default_role, self.me = object(), object()

    async def create_role(self, name, permissions=None, **_):
        self.roles.append(Role(self, name))
        self.roles[-1].permissions = permissions
        return self.roles[-1]

    async def create_text_channel(self, name, category=None, overwrites=None, **_):
        self.text_channels.append(Channel(self, name, category))
        self.text_channels[-1].overwrites = overwrites or {}
        return self.text_channels[-1]

    def get_thread(self, thread_id):
        return next((t for t in self.threads if t.id == thread_id), None)

    async def fetch_channel(self, _):
        raise discord.NotFound(SimpleNamespace(status=404, reason=""), "gone")

    def get_role(self, role_id):
        return next((r for r in self.roles if r.id == role_id), None)


class Response:
    def __init__(self, interaction):
        self.interaction, self.done, self.modal = interaction, False, None

    def is_done(self):
        return self.done

    async def defer(self, **_):
        self.done = True

    async def send_message(self, content=None, **kwargs):
        self.done = True
        self.interaction.replies.append(SimpleNamespace(content=content, **kwargs))

    async def send_modal(self, modal):
        self.done, self.modal = True, modal


class Interaction:
    def __init__(self, guild, user, channel=None):
        self.guild, self.user, self.channel = guild, user, channel
        self.channel_id = channel.id if channel else None
        self.replies = []
        self.response = Response(self)
        self.followup = SimpleNamespace(send=self._followup)

    async def _followup(self, content=None, **kwargs):
        self.replies.append(SimpleNamespace(content=content, **kwargs))

    @property
    def reply(self):
        return self.replies[-1].content


class FakeSite:
    """The parts of a CTFd or rCTF site that the bot reads."""

    def __init__(self):
        self.token = "ctfd_good"
        self.challenges, self.solves, self.requests = [], {}, []
        self.team_mode, self.started = True, True
        self.app = web.Application()
        self.app.router.add_route("*", "/{path:.*}", self.handle)

    def add(self, id, name, category="web", **extra):
        self.challenges.append(
            {
                "id": id,
                "type": "standard",
                "name": name,
                "value": 100,
                "category": category,
                "tags": [],
                "solves": 0,
                "solved_by_me": False,
                **extra,
            }
        )

    async def handle(self, request):
        path = request.path
        self.requests.append((request.method, path))
        if path == "/plugins/challenges/assets/view.js":
            return web.Response(text="CTFd._internal")
        # Same as CTFd: the token only counts for requests that claim to be JSON.
        if (
            request.headers.get("Authorization") != f"Token {self.token}"
            or request.content_type != "application/json"
        ):
            return web.json_response({"message": "Invalid token"}, status=401)
        if path == "/api/v1/users/me":
            return self.ok({"id": 1, "name": "alice"})
        if not self.started:
            message = "CTF has not started yet"
            return web.json_response({"message": message}, status=403)
        if path == "/api/v1/challenges":
            return self.ok(self.challenges)
        if path in ("/api/v1/teams/me/solves", "/api/v1/users/me/solves"):
            if ("teams" in path) != self.team_mode:
                return web.Response(text="<html>", status=404, content_type="text/html")
            return self.ok(
                [
                    {"challenge_id": c, "user": u and {"id": 7, "name": u}}
                    for c, u in self.solves.items()
                ]
            )
        if path.startswith("/api/v1/challenges/"):
            for challenge in self.challenges:
                if str(challenge["id"]) == path.rsplit("/", 1)[1]:
                    return self.ok(
                        {"description": "<p>Find <b>it</b></p>", **challenge}
                    )
        return web.json_response({"message": "Not found"}, status=404)

    @staticmethod
    def ok(data):
        return web.json_response({"success": True, "data": data})
