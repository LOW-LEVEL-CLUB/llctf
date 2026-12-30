# llctf

A Discord bot for playing CTFs as a team, by the [Low Level Club](https://lowlevelclub.online).

- Imports the challenges from CTFd and rCTF, and picks up new ones by itself
- Players claim challenges, and leave notes so that nobody starts from zero
- Marks challenges as solved when the CTF site does, credits the right player and pings those who were on it
- Tells flags that were found from flags that were submitted
- **Never submits flags.** Players do that on the CTF site, with their own account

## Playing

1. Press **Join** on a CTF, or use `/status` to see what's running.
2. New challenges appear in the announcements channel. Press **Claim** to say you're on one, and **Unclaim**
   in its thread if you stop. Every challenge has
   a thread in its category's channel, which everyone in the CTF can read.
3. Press **Add progress** when you learn something, so the next person doesn't start from zero. Notes are shown on
   the challenge, in `/status`, and to whoever claims it next.
4. Submit the flag on the CTF site, with your own account.
5. The bot sees the solve within 2 minutes, credits you, and pings everyone else who claimed the challenge.

If you can't submit right away, press **Flag found**: everyone sees that the challenge is done but not submitted.
A connected site confirms the submission by itself. Otherwise, press **Submitted**.

| Icon | Meaning |
|---|---|
| ❌ | Not solved, nobody on it |
| 🔄 | Someone claimed it |
| 🚩 | Flag found, not submitted yet |
| ✅ / 🩸 | Submitted / first blood |

| Command | What it does |
|---|---|
| `/status` | What's solved, who's on what and what's left |
| `/progress` | Write down what you found on a thread's challenge |
| `/solved` | Mark a thread's challenge as solved, optionally with who did it and the flag |
| `/chal` | Add one challenge by hand |
| `/import` | Add all the challenges from a file |
| `/manage` | Connect the CTF site, check it now, or leave |
| `/ctftime` | Upcoming CTFs and rankings |
| `/help` | How to use the bot |

## Admin commands

They only work in `#ctfbot-admin`, for people with the **CTF Admin** role and for server administrators.

| Command | What it does |
|---|---|
| `/new` | Start a CTF |
| `/admin` | Pick a CTF, then connect its site, add people, make it private, rename, archive or delete it |
| `/ctftime pull` | Create Discord events for the CTFs of the coming week |
| `/ctftime setchannel` | Choose where reminders are sent |

The bot creates the role and the channel when it starts. It also keeps a single, up to date guide in
`#ctfbot-commands`, with a button to join each running CTF.

## Connecting a CTF site

`/manage` > **Connect the CTF site**. Works with CTFd and rCTF.

- **CTFd:** any team member's access token (Settings > Access Tokens). Solves are credited to whoever solved them on
  the site, if their name there matches their Discord username, display name or nickname. Otherwise the site name is
  shown.
- **rCTF:** the team's invite link. rCTF has one account per team, so solves are credited to whoever claimed the
  challenge.

The bot only reads the site. It has no code to submit flags or create accounts. The token is stored in its database,
is never posted on Discord, and is deleted when the CTF is archived or disconnected.

For other sites, use `/import` with a text file of `category: name` lines. For a CTFd site that can't be connected,
save the page `/api/v1/challenges` while logged in and import that. Importing it again also picks up new solves.

## Running it

You need Docker, and a Discord server you manage. One copy of the bot serves one server.

1. Create an application in the [Developer Portal](https://discord.com/developers/applications). On its Bot page, turn
   on **Server Members Intent**, turn off **Public Bot**, and copy the token.
2. Invite it with the `bot` and `applications.commands` scopes, and the Administrator permission. It needs that to
   see the private channels it creates.
3. `cp .env.example .env`, then fill in `GUILD_ID` (right-click your server > Copy Server ID), `DISCORD_TOKEN` and
   `TEAM_NAME`.
4. Optional: create a channel called `ctfbot-commands`, where the bot will keep its guide.
5. `docker compose up -d --build`

It runs on a Raspberry Pi 4 with room to spare. MongoDB is pinned to 4.4 for that reason. It isn't reachable from
outside of Docker, and it should stay that way.

### Keep these safe

- **`.env`** holds the bot's token. Whoever has it controls the bot.
- **The database** holds the CTF sites' access tokens, unencrypted, until each CTF is archived or disconnected. So do
  its backups.

## Contributing

Issues and pull requests are welcome. To run the checks:

```bash
pip install -e ".[dev]"
make lint test
```

| Path | What's there |
|---|---|
| `bot/commands/` | Slash commands |
| `bot/components/` | Buttons and forms |
| `bot/services/challenges.py` | Adding, claiming and solving challenges |
| `bot/services/site_sync.py` | Import and solve sync |
| `bot/services/server.py` | The admin role and channel, and the guide |
| `bot/platforms/` | CTFd and rCTF, read-only |
| `tests/` | Tests, with stand-ins for Discord and the CTF sites |

Changes that make the bot submit flags won't be accepted.

## Credits

Built on [Eruditus](https://github.com/hfz1337/Eruditus) by hfz1337. MIT licence.
