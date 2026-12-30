"""Tests for importing, claiming and solving challenges."""

import asyncio
from types import SimpleNamespace

import discord
import pytest
import pytest_asyncio
from aiohttp.test_utils import TestServer
from commands.admin import AdminMenu, DeleteChallengeForm, DeleteForm, admin
from commands.challenges import chal, solved, status
from commands.new import new
from components.challenge_buttons import ChallengeButton, FlagForm, ProgressForm
from components.connect import ConnectForm
from components.ctf_buttons import JoinButton
from components.menu import Menu
from config import DBNAME, GUILD_ID, MONGO
from db.challenge_repository import ChallengeRepository
from db.ctf_repository import CTFRepository
from platforms import PlatformError
from services import challenges as tracker, ctfs, server, site_sync
from utils.discord import _background_tasks

from tests.fakes import Category, Channel, FakeSite, Guild, Interaction, Member, Role

ctf_repo, repo = CTFRepository(), ChallengeRepository()


@pytest.fixture
def guild():
    return Guild()


@pytest.fixture
def ctf(guild):
    MONGO.drop_database(DBNAME)
    category, role = Category(guild, "🔴 Test CTF"), Role(guild, "Test CTF")
    guild.categories.append(category)
    guild.roles.append(role)
    channels = {}
    for name in ("general", "announcements", "solves", "scoreboard"):
        channels[name] = Channel(guild, name, category)
        guild.text_channels.append(channels[name])
    document = {
        "name": "Test CTF",
        "archived": False,
        "ended": False,
        "private": False,
        "credentials": {"url": None},
        "challenges": [],
        "guild_role": role.id,
        "guild_category": category.id,
        "guild_channels": {
            name: channel.id for name, channel in channels.items() if name != "general"
        },
    }
    ctf_repo.insert_one(document)
    return document


@pytest.fixture
def alice(guild, ctf):
    member = Member(guild, "alice99", global_name="Alice")
    member.roles.append(guild.roles[0])
    return member


@pytest.fixture
def bob(guild, ctf):
    member = Member(guild, "bob")
    member.roles.append(guild.roles[0])
    return member


@pytest_asyncio.fixture
async def site():
    site = FakeSite()
    site.server = TestServer(site.app)
    await site.server.start_server()
    site.url = str(site.server.make_url("")).rstrip("/")
    yield site
    await site.server.close()


@pytest.fixture
def connected(ctf, site):
    ctf_repo.update_credentials(ctf["_id"], {"url": site.url, "token": site.token})
    return lambda: ctf_repo.find_by_id(ctf["_id"])


def channel(guild, name):
    return next(c for c in guild.text_channels if c.name == name)


async def press(action, challenge, guild, user):
    interaction = Interaction(guild, user)
    await ChallengeButton(action, str(challenge["_id"])).callback(interaction)
    await settle()
    return interaction


async def found(guild, ctf, challenge, user, flag=""):
    form, interaction = FlagForm(ctf, challenge), Interaction(guild, user)
    form.flag._value = flag
    await form.on_submit(interaction)
    await settle()
    return interaction


async def note(guild, ctf, challenge, user, text):
    form = ProgressForm(ctf, challenge)
    form.note._value = text
    await form.on_submit(Interaction(guild, user))


async def settle():
    await asyncio.gather(*_background_tasks)


class TestImport:
    async def test_imports_everything_once(self, guild, connected, site):
        site.add(1, "Cookies")
        site.add(2, "RSA", "crypto")
        result = await site_sync.sync_with_site(guild, connected())
        assert (result.added, result.solved, result.failed) == (2, 0, 0)
        assert [t.name for t in guild.threads] == ["❌-cookies", "❌-rsa"]
        assert "Find **it**" in guild.threads[0].messages[0].embed.description
        assert guild.threads[0].messages[0].pinned
        assert guild.threads[0].kind is discord.ChannelType.public_thread

        announcements = channel(guild, "announcements").messages
        assert [m.buttons for m in announcements] == [["Claim"], ["Claim"], []]
        pings = [m for m in announcements if m.content and "<@&" in m.content]
        assert len(pings) == 1 and "2 new challenges" in pings[0].content

        again = await site_sync.sync_with_site(guild, connected())
        assert again.added == 0
        assert len(guild.threads) == 2
        assert len(announcements) == 3

    async def test_details_are_only_fetched_once(self, guild, connected, site):
        site.add(1, "Cookies")
        await site_sync.sync_with_site(guild, connected())
        site.requests.clear()
        await site_sync.sync_with_site(guild, connected())
        assert [path for _, path in site.requests] == [
            "/api/v1/challenges",
            "/api/v1/teams/me/solves",
        ]

    async def test_only_reads_the_site(self, guild, connected, site):
        site.add(1, "Cookies")
        site.solves = {1: "Alice"}
        await site_sync.sync_with_site(guild, connected())
        assert {method for method, _ in site.requests} == {"GET"}

    async def test_already_solved_ones_come_in_quietly(self, guild, connected, site):
        site.add(1, "Cookies")
        site.solves = {1: "Alice"}
        await site_sync.sync_with_site(guild, connected())
        assert guild.threads[0].name == "✅-cookies"
        assert channel(guild, "solves").messages == []
        assert not any(m.content for m in channel(guild, "announcements").messages)

    async def test_takes_over_challenges_added_by_hand(
        self, guild, ctf, connected, site, alice
    ):
        interaction = Interaction(guild, alice, guild.text_channels[0])
        await chal.callback(interaction, "Cookies", "Web")
        site.add(1, "cookies", "web")
        result = await site_sync.sync_with_site(guild, connected())
        assert result.added == 0
        assert repo.find_by_ctf(connected())[0]["id"] == "1"

    async def test_same_names_with_different_ids(self, guild, connected, site):
        site.add(1, "Baby")
        site.add(2, "Baby")
        assert (await site_sync.sync_with_site(guild, connected())).added == 2
        assert (await site_sync.sync_with_site(guild, connected())).added == 0

    async def test_same_challenge_in_two_ctfs(self, guild, ctf, connected, site):
        repo.create({"id": "1", "name": "Cookies", "category": "Web", "solved": True})
        site.add(1, "Cookies")
        assert (await site_sync.sync_with_site(guild, connected())).added == 1

    async def test_one_failure_does_not_stop_the_rest(self, guild, connected, site):
        site.add(1, "Broken")
        site.add(2, "Fine")
        guild.fail_on = "broken"
        result = await site_sync.sync_with_site(guild, connected())
        assert (result.added, result.failed) == (1, 1)
        guild.fail_on = None
        assert (await site_sync.sync_with_site(guild, connected())).added == 1

    async def test_deleted_challenges_stay_deleted(self, guild, connected, site):
        site.add(1, "Cookies")
        await site_sync.sync_with_site(guild, connected())
        challenge = repo.find_by_ctf(connected())[0]
        await tracker.delete_challenge(guild, connected(), challenge)
        assert guild.threads == []
        assert (await site_sync.sync_with_site(guild, connected())).added == 0

    async def test_concurrent_syncs(self, guild, connected, site):
        site.add(1, "Cookies")
        ctf = connected()
        results = await asyncio.gather(
            *(site_sync.sync_with_site(guild, ctf) for _ in range(4))
        )
        assert sum(r.added for r in results) == 1

    async def test_not_started(self, guild, connected, site):
        site.started = False
        with pytest.raises(PlatformError, match="CTF has not started yet"):
            await site_sync.sync_with_site(guild, connected())

    async def test_warns_once_when_it_keeps_failing(self, guild, connected, site):
        site.token = "changed"
        for _ in range(8):
            await site_sync.sync_quietly(guild, connected())
        assert len(channel(guild, "general").messages) == 1
        site.token = "ctfd_good"
        await site_sync.sync_quietly(guild, connected())
        assert connected()["sync_failures"] == 0


class TestSolves:
    async def test_credits_the_player_and_those_who_claimed(
        self, guild, connected, site, alice, bob
    ):
        site.add(1, "Cookies")
        await site_sync.sync_with_site(guild, connected())
        await press("workon", repo.find_by_ctf(connected())[0], guild, bob)

        site.solves = {1: "Alice"}
        result = await site_sync.sync_with_site(guild, connected())
        await settle()
        assert result.solved == 1
        [message] = channel(guild, "solves").messages
        assert f"by {alice.mention} (with {bob.mention})" in message.embed.description
        assert guild.threads[0].name == "✅-cookies"
        assert guild.threads[0].parent.name == "🎯-web"
        assert channel(guild, "announcements").messages[0].buttons == ["Open thread"]

        assert (await site_sync.sync_with_site(guild, connected())).solved == 0
        assert len(channel(guild, "solves").messages) == 1

    async def test_unknown_site_name(self, guild, connected, site):
        site.add(1, "Cookies")
        await site_sync.sync_with_site(guild, connected())
        site.solves = {1: "x_*hacker*_x"}
        await site_sync.sync_with_site(guild, connected())
        text = channel(guild, "solves").messages[0].embed.description
        assert r"x\_\*hacker\*\_x" in text

    async def test_user_mode_and_first_blood(self, guild, connected, site):
        site.team_mode = False
        site.add(1, "Cookies")
        await site_sync.sync_with_site(guild, connected())
        site.solves, site.challenges[0]["solves"] = {1: None}, 1
        await site_sync.sync_with_site(guild, connected())
        await settle()
        assert guild.threads[0].name == "🩸-cookies"

    async def test_reopened_ones_are_left_alone(self, guild, connected, site, bob):
        site.add(1, "Cookies")
        site.solves = {1: "Alice"}
        await site_sync.sync_with_site(guild, connected())
        await press("reopen", repo.find_by_ctf(connected())[0], guild, bob)
        assert guild.threads[0].name == "❌-cookies"
        assert (await site_sync.sync_with_site(guild, connected())).solved == 0

    async def test_solved_command(self, guild, ctf, alice, bob):
        await chal.callback(
            Interaction(guild, alice, guild.text_channels[0]), "Pwn me", "Pwn"
        )
        thread = guild.threads[0]
        interaction = Interaction(guild, alice, thread)
        await solved.callback(interaction, by=bob, flag="llc{x}")
        challenge = repo.find_by_thread(thread.id)
        assert challenge["solver"] == "bob" and challenge["flag"] == "llc{x}"
        assert any(m.content == "🚩 ||llc{x}||" for m in thread.messages)
        await solved.callback(interaction)
        assert "already solved" in interaction.reply

    async def test_two_people_at_once(self, guild, ctf, alice, bob):
        await chal.callback(
            Interaction(guild, alice, guild.text_channels[0]), "Pwn me", "Pwn"
        )
        challenge = repo.find_by_thread(guild.threads[0].id)
        await asyncio.gather(
            found(guild, ctf, challenge, alice),
            found(guild, ctf, challenge, bob),
        )
        assert len(channel(guild, "solves").messages) == 1


class TestSubmission:
    @pytest_asyncio.fixture
    async def challenge(self, guild, connected, site):
        site.add(1, "Cookies")
        await site_sync.sync_with_site(guild, connected())
        return lambda: repo.find_by_ctf(connected())[0]

    async def status(self, guild, user):
        interaction = Interaction(guild, user, guild.text_channels[0])
        await status.callback(interaction)
        return "".join(reply.embed.description for reply in interaction.replies)

    async def test_found_then_submitted(
        self, guild, connected, site, challenge, alice, bob
    ):
        await found(guild, connected(), challenge(), alice, "llc{x}")
        thread, [solve] = guild.threads[0], channel(guild, "solves").messages
        announcement = channel(guild, "announcements").messages[0]
        assert thread.name == "🚩-cookies"
        assert "Flag found" in solve.embed.title
        assert "isn't submitted yet" in announcement.embed.description
        assert thread.messages[-2].buttons == ["Submitted", "Not solved after all"]
        assert thread.messages[-1].content == "🚩 ||llc{x}||"
        text = await self.status(guild, bob)
        assert "**0/1** solved · **1** to submit" in text
        assert "**Flag found, not submitted yet**\n🚩 Cookies" in text

        # The site doesn't know about it yet, which changes nothing.
        result = await site_sync.sync_with_site(guild, connected())
        assert (result.solved, result.submitted) == (0, 0)

        site.solves = {1: "bob"}
        result = await site_sync.sync_with_site(guild, connected())
        await settle()
        assert (result.solved, result.submitted) == (0, 1)
        assert thread.name == "✅-cookies"
        assert [solve] == channel(guild, "solves").messages
        assert "Challenge solved" in solve.embed.title
        # Whoever found the flag gets the credit, even if someone else submitted it.
        assert alice.mention in solve.embed.description
        assert "**1/1** solved" in await self.status(guild, bob)
        assert (await site_sync.sync_with_site(guild, connected())).submitted == 0

    async def test_submitted_button(self, guild, connected, challenge, alice):
        reply = (await press("submitted", challenge(), guild, alice)).reply
        assert "isn't solved" in reply and not challenge()["solved"]
        await found(guild, connected(), challenge(), alice)
        await press("submitted", challenge(), guild, alice)
        assert challenge()["submitted"] and guild.threads[0].name == "✅-cookies"

    async def test_solves_from_before_count_as_submitted(self, guild, challenge):
        old = {**challenge(), "solved": True}
        del old["submitted"]
        assert tracker.is_submitted(old) and tracker.status_icon(old) == "✅"

    async def test_reopen_then_found_again(
        self, guild, connected, site, challenge, alice
    ):
        await found(guild, connected(), challenge(), alice)
        await press("reopen", challenge(), guild, alice)
        assert not challenge()["submitted"] and guild.threads[0].name == "❌-cookies"
        site.solves = {1: "Alice"}
        await site_sync.sync_with_site(guild, connected())
        assert not challenge()["solved"]
        await found(guild, connected(), challenge(), alice)
        assert (await site_sync.sync_with_site(guild, connected())).submitted == 1

    async def test_pings_those_who_claimed(
        self, guild, connected, site, challenge, alice, bob
    ):
        dave = Member(guild, "dave")
        for member in (alice, bob, dave):
            await press("workon", challenge(), guild, member)
        site.solves = {1: "Alice"}
        await site_sync.sync_with_site(guild, connected())
        message = guild.threads[0].messages[-1]
        assert message.kwargs["allowed_mentions"].users == [bob, dave]
        assert f"{bob.mention} {dave.mention} you can stop" in message.content

    async def test_progress(self, guild, connected, challenge, alice, bob):
        for i in range(7):
            text = f"step {i}\n" + "x" * 900
            await note(guild, connected(), challenge(), alice, text)
        thread = guild.threads[0]
        [field] = thread.messages[0].embed.fields
        assert field.name == "Progress so far" and len(field.value) <= 1024
        assert field.value.index("step 6") < field.value.index("step 5")
        assert "Find **it**" in thread.messages[0].embed.description
        latest = channel(guild, "announcements").messages[0].embed.description
        assert "step 6" in latest and alice.mention in latest
        assert "step 6" in await self.status(guild, bob)

        reply = (await press("workon", challenge(), guild, bob)).reply
        assert "**Progress so far**" in reply and "step 6" in reply
        assert len(reply) <= 2000
        # Leaving a challenge doesn't erase what was found.
        await press("unclaim", challenge(), guild, bob)
        assert len(challenge()["notes"]) == 7


class TestClaims:
    async def test_claim_and_unclaim(self, guild, connected, site, bob):
        site.add(1, "Cookies")
        await site_sync.sync_with_site(guild, connected())
        challenge = repo.find_by_ctf(connected())[0]
        announcement = channel(guild, "announcements").messages[0]

        interaction = await press("workon", challenge, guild, bob)
        assert guild.threads[0].mention in interaction.reply
        assert f"Claimed by {bob.mention}" in announcement.embed.description
        assert bob in guild.threads[0].users
        assert "already claimed" in (await press("workon", challenge, guild, bob)).reply

        await press("unclaim", challenge, guild, bob)
        assert "Nobody is on it yet" in announcement.embed.description
        assert "hadn't" in (await press("unclaim", challenge, guild, bob)).reply

    async def test_opening_a_solved_one_is_not_a_claim(
        self, guild, connected, site, bob
    ):
        site.add(1, "Cookies")
        site.solves = {1: "Alice"}
        await site_sync.sync_with_site(guild, connected())
        await press("workon", repo.find_by_ctf(connected())[0], guild, bob)
        assert repo.find_by_ctf(connected())[0]["players"] == []
        assert bob in guild.threads[0].users

    async def test_buttons_survive_restarts(self):
        pattern = ChallengeButton.__discord_ui_compiled_template__
        oid = "a" * 24
        assert pattern.fullmatch(f"workon::{oid}")["action"] == "workon"
        assert JoinButton.__discord_ui_compiled_template__.fullmatch(f"join::{oid}")

    async def test_missing_challenge(self, guild, ctf, bob):
        interaction = await press("workon", {"_id": "b" * 24}, guild, bob)
        assert "No such challenge" in interaction.reply


class TestCTFs:
    async def test_join_and_leave(self, guild, ctf, connected, site):
        carol = Member(guild, "carol")
        await JoinButton(str(ctf["_id"])).callback(Interaction(guild, carol))
        assert carol.roles == guild.roles
        site.add(1, "Cookies")
        await site_sync.sync_with_site(guild, connected())
        await press("workon", repo.find_by_ctf(connected())[0], guild, carol)
        await ctfs.leave(guild, connected(), carol)
        assert carol.roles == [] and repo.find_by_ctf(connected())[0]["players"] == []

    async def test_private(self, guild, ctf):
        ctf_repo.set_privacy(ctf["_id"], True)
        carol = Member(guild, "carol")
        interaction = Interaction(guild, carol)
        await JoinButton(str(ctf["_id"])).callback(interaction)
        assert "private" in interaction.reply and carol.roles == []

    async def test_archive_keeps_challenges_and_forgets_the_token(
        self, guild, connected, site
    ):
        site.add(1, "Cookies")
        await site_sync.sync_with_site(guild, connected())
        await ctfs.archive(guild, connected())
        await settle()
        assert connected()["archived"] and not site_sync.is_connected(connected())
        assert "ctfd_good" not in str(connected())
        assert len(repo.find_by_ctf(connected())) == 1
        assert guild.categories[0].name == "🔒 Test CTF"
        assert channel(guild, "general").overwrites == {}
        role = guild.roles[0]
        assert channel(guild, "solves").overwrites[role].send_messages is False

    async def test_delete_needs_the_name(self, guild, ctf, alice):
        form = DeleteForm(ctf)
        interaction = Interaction(guild, alice)
        form.name._value = "wrong"
        await form.on_submit(interaction)
        assert ctf_repo.find_by_id(ctf["_id"])
        form.name._value = "test ctf"
        await form.on_submit(Interaction(guild, alice))
        assert not ctf_repo.find_by_id(ctf["_id"])
        assert guild.text_channels == guild.categories == guild.roles == []

    async def test_menus(self, guild, ctf, connected):
        def labels(menu):
            return {button.label for button in menu.children}

        assert labels(Menu(ctf)) == {"Connect the CTF site", "Leave the CTF"}
        assert labels(Menu(connected())) == {"Check the site now", "Leave the CTF"}
        assert {"Change token", "Archive", "Delete the CTF"} <= labels(
            AdminMenu(connected())
        )
        archived = {**ctf, "archived": True}
        assert labels(AdminMenu(archived)) == {"Delete the CTF"}

    async def test_status(self, guild, connected, site, alice, bob):
        for i in range(120):
            site.add(i, f"Challenge number {i}", ("web", "pwn")[i % 2])
        site.solves = {0: "Alice"}
        await site_sync.sync_with_site(guild, connected())
        interaction = Interaction(guild, bob, guild.text_channels[0])
        await status.callback(interaction)
        pages = [reply.embed for reply in interaction.replies]
        assert len(pages) > 1
        assert all(len(page.description) <= 4096 for page in pages)
        assert "**1/120** solved" in pages[0].description
        text = "".join(page.description for page in pages)
        assert all(f"Challenge number {i}" in text for i in range(120))


class TestAdmins:
    @pytest_asyncio.fixture
    async def ready(self, guild, ctf):
        guild.text_channels.append(Channel(guild, "ctfbot-commands"))
        await server.set_up(guild)
        return channel(guild, "ctfbot-admin")

    async def test_set_up_only_creates_things_once(self, guild, ready):
        await server.set_up(guild)
        [role] = [r for r in guild.roles if r.name == "CTF Admin"]
        # It must not hand out power over the server.
        assert role.permissions == discord.Permissions(manage_events=True)
        assert [c.name for c in guild.text_channels].count("ctfbot-admin") == 1
        assert ready.overwrites[guild.default_role].read_messages is False
        assert ready.overwrites[role].read_messages is True
        for name in ("ctfbot-admin", "ctfbot-commands"):
            assert len(channel(guild, name).messages) == 1

        role.name = ready.name = "renamed"
        await server.set_up(guild)
        assert "CTF Admin" not in [r.name for r in guild.roles]
        assert "ctfbot-admin" not in [c.name for c in guild.text_channels]

    async def test_guide(self, guild, ctf, ready):
        [message] = channel(guild, "ctfbot-commands").messages
        for command in ("status", "chal", "import", "progress", "solved", "manage"):
            assert f"`/{command}`" in message.embed.description
        assert message.buttons == ["Join Test CTF"]
        ctf_repo.set_privacy(ctf["_id"], True)
        await server.refresh_guide(guild)
        assert message.buttons == []

        ctf_repo.set_privacy(ctf["_id"], False)
        await server.refresh_guide(guild)
        assert message.buttons == ["Join Test CTF"]
        # Deleted by hand on Discord, but still in the database.
        for things in (guild.roles, guild.categories):
            thing = things.pop(0)
            await server.refresh_guide(guild)
            assert message.buttons == []
            carol = Member(guild, "carol")
            interaction = Interaction(guild, carol)
            await JoinButton(str(ctf["_id"])).callback(interaction)
            assert "deleted" in interaction.reply and carol.roles == []
            things.insert(0, thing)

        await message.delete()
        await server.refresh_guide(guild)
        assert len(channel(guild, "ctfbot-commands").messages) == 1

    async def allowed(self, command, guild, user, where):
        interaction = Interaction(guild, user, where)
        try:
            for check in command.checks:
                if check.__qualname__.startswith("admin_only"):
                    check(interaction)
        except discord.app_commands.CheckFailure as err:
            return str(err)
        return True

    async def test_who_can_run_admin_commands_and_where(self, guild, ready, alice):
        from commands.ctftime import CTFTime

        boss = Member(guild, "boss", server_admin=True)
        helper = Member(guild, "helper")
        helper.roles.append(discord.utils.get(guild.roles, name="CTF Admin"))
        general = channel(guild, "general")
        group = CTFTime()
        commands = [
            new,
            admin,
            group.get_command("pull"),
            group.get_command("setchannel"),
        ]
        for command in commands:
            assert await self.allowed(command, guild, boss, ready) is True
            assert await self.allowed(command, guild, helper, ready) is True
            assert "CTF Admin" in await self.allowed(command, guild, alice, ready)
            assert ready.mention in await self.allowed(command, guild, helper, general)
            assert ready.mention in await self.allowed(command, guild, boss, general)
            nobody = SimpleNamespace(name="dm")
            assert "CTF Admin" in await self.allowed(command, guild, nobody, None)
        for command in (chal, solved, status):
            assert await self.allowed(command, guild, alice, general) is True

    async def test_menu_stops_working_without_the_role(self, guild, ctf, ready):
        helper, role = Member(guild, "helper"), guild.roles[-1]
        helper.roles.append(role)
        menu, interaction = AdminMenu(ctf), Interaction(guild, helper, ready)
        assert await menu.interaction_check(interaction)
        helper.roles.remove(role)
        assert not await menu.interaction_check(interaction)

    async def test_deleting_a_challenge_by_name(self, guild, ctf, ready, alice):
        for category in ("Rev", "Pwn"):
            await chal.callback(
                Interaction(guild, alice, guild.text_channels[0]), "Baby", category
            )

        async def submit(name):
            form = DeleteChallengeForm(ctf_repo.find_by_id(ctf["_id"]))
            form.name._value = name
            interaction = Interaction(guild, alice, ready)
            await form.on_submit(interaction)
            return interaction.reply

        assert "Several" in await submit("baby")
        assert "No such" in await submit("adult")
        assert "Delete **Baby** (Pwn)" in await submit("pwn/baby")


class TestConnect:
    async def submit(self, guild, ctf, user, url, token):
        form, interaction = ConnectForm(ctf), Interaction(guild, user)
        form.url._value, form.token._value = url, token
        await form.on_submit(interaction)
        return interaction

    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1:27017",
            "http://localhost",
            "http://10.0.0.2",
            "http://172.16.0.5",
            "http://100.64.0.1",
            "http://[::1]/",
            "file:///etc/passwd",
            "http://",
        ],
    )
    async def test_refuses_private_addresses(self, guild, ctf, alice, url):
        interaction = await self.submit(guild, ctf, alice, url, "x")
        assert "can't open" in interaction.reply
        assert not site_sync.is_connected(ctf_repo.find_by_id(ctf["_id"]))

    async def test_connect(self, guild, ctf, alice, site, monkeypatch):
        async def anything(_):
            return True

        monkeypatch.setattr("components.connect.is_public_url", anything)
        interaction = await self.submit(guild, ctf, alice, site.url, "ctfd_bad")
        assert "refused" in interaction.reply
        assert not site_sync.is_connected(ctf_repo.find_by_id(ctf["_id"]))

        site.add(1, "Cookies")
        interaction = await self.submit(
            guild, ctf, alice, f"{site.url}/challenges", "ctfd_good "
        )
        assert "Connected as **alice**" in interaction.replies[0].content
        assert "1 new" in interaction.reply
        said = [m.content for c in guild.text_channels for m in c.messages]
        assert "ctfd_good" not in str(said)

    async def test_old_password_logins_are_not_used(self, ctf):
        old = {"url": "https://x.example", "username": "LLC", "password": "p"}
        assert not site_sync.is_connected({**ctf, "credentials": old})


class TestRCTF:
    async def test_sync(self, guild, ctf, bob):
        from aiohttp import web

        posts = []

        async def handle(request):
            if request.method == "POST":
                posts.append(request.path)
            replies = {
                "/api/v1/auth/login": ("goodLogin", {"authToken": "a"}),
                "/api/v1/challs": (
                    "goodChallenges",
                    [
                        dict(id="u1", name="A", category="rev", points=9, solves=1),
                        dict(id="u2", name="B", category="rev", points=9, solves=5),
                    ],
                ),
                "/api/v1/users/me": (
                    "goodUserData",
                    dict(id="t", name="LLC", score=9, solves=solves),
                ),
            }
            kind, data = replies[request.path]
            return web.json_response({"kind": kind, "message": "ok", "data": data})

        solves = []
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", handle)
        async with TestServer(app) as server:
            url = str(server.make_url("")).rstrip("/")
            ctf_repo.update_credentials(ctf["_id"], {"url": url, "teamToken": "t"})

            def now():
                return ctf_repo.find_by_id(ctf["_id"])

            assert (await site_sync.sync_with_site(guild, now())).added == 2
            await press("workon", repo.find_by_ctf(now())[1], guild, bob)
            solves.append(dict(id="u2", name="B", category="rev", points=9, solves=5))
            assert (await site_sync.sync_with_site(guild, now())).solved == 1
        text = channel(guild, "solves").messages[0].embed.description
        assert text == f"**B** (Rev) by {bob.mention}"
        assert set(posts) == {"/api/v1/auth/login"}


async def test_commands_register():
    """Discord's rules on names, descriptions and options are checked on creation."""
    from main import CTFBot

    bot = CTFBot()
    bot._register_commands()
    guild = SimpleNamespace(id=GUILD_ID)
    here = {c.name for c in bot.tree.get_commands(guild=guild, type=None)}
    everywhere = {c.name for c in bot.tree.get_commands()}
    assert {
        "new",
        "admin",
        "chal",
        "import",
        "progress",
        "solved",
        "status",
        "manage",
    } <= here
    assert everywhere == {"help", "ctftime"}
    for command in bot.tree.get_commands(guild=guild):
        # discord.py silently cuts the descriptions that are too long.
        assert "…" not in str(command.to_dict(bot.tree))
    await bot.close()
