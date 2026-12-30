import io
from datetime import datetime
from typing import AsyncIterator, Collection

import aiohttp
from config import USER_AGENT
from platforms.base import (
    Challenge,
    ChallengeSolver,
    Optional,
    PlatformABC,
    PlatformCTX,
    PlatformError,
    Session,
    Team,
    TeamScoreHistory,
)
from platforms.rctf.schemas import (
    AuthResponse,
    ChallengesReponse,
    LeaderboardResponse,
    SolvesResponse,
    StandingsResponse,
    UserResponse,
)
from utils.http import deserialize_response


def generate_headers(ctx: PlatformCTX) -> dict[str, str]:
    if not ctx.session or not ctx.session.validate():
        return {}

    return {
        "Authorization": f'Bearer {ctx.args["authToken"]}',
        "User-Agent": USER_AGENT(),
    }


class RCTF(PlatformABC):
    name = "rCTF"

    @classmethod
    async def match_platform(cls, ctx: PlatformCTX) -> bool:
        """Check whether a website is using the rCTF framework.

        Args:
            ctx: Platform context.

        Returns:
            True if the platform is using rCTF, else False.

        Raises:
            aiohttp.ClientError: if something goes wrong while communicating with the
                platform.
        """
        async with aiohttp.request(
            method="get",
            url=f"{ctx.url_stripped}/api/v1/leaderboard/now?limit=0&offset=0",
            headers={"User-Agent": USER_AGENT()},
        ) as response:
            _text: str = await response.text()

            return "badNotStarted" in _text or "goodLeaderboard" in _text

    @classmethod
    async def login(cls, ctx: PlatformCTX) -> Optional[Session]:
        if ctx.is_authorized():
            return ctx.session

        # Send authentication request
        async with aiohttp.request(
            method="post",
            url=f"{ctx.url_stripped}/api/v1/auth/login",
            json={
                "teamToken": ctx.args.get("teamToken"),
            },
            headers={"User-Agent": USER_AGENT()},
            allow_redirects=False,
        ) as response:
            # Validate and deserialize response
            data = await deserialize_response(response, model=AuthResponse)
            if not data or data.is_not_good():
                return None

            # Save the token
            ctx.args["authToken"] = data.data.authToken
            return Session(token=data.data.authToken)

    @classmethod
    async def fetch(cls, ctx: PlatformCTX, url: str) -> Optional[io.BytesIO]:
        """Fetch a URL endpoint from the rCTF platform and return its response.

        Args:
            ctx: Platform context.
            url: The URL to fetch.

        Returns:
            A file-like object for reading the response data.
        """
        if not await ctx.login(cls.login):
            return None

        if not url.startswith(f"{ctx.url_stripped}/"):
            return None

        async with aiohttp.request(
            method="get",
            url=url,
            headers=generate_headers(ctx),
            allow_redirects=False,
        ) as response:
            if response.status != 200:
                return None
            try:
                content = await response.read()
            except aiohttp.ClientError:
                return None
            return io.BytesIO(content)

    @classmethod
    async def pull_challenges(
        cls, ctx: PlatformCTX, known: Collection[str] = ()
    ) -> AsyncIterator[Challenge]:
        # Authorize if needed
        if not await ctx.login(cls.login):
            raise PlatformError("the team token was refused")

        async with aiohttp.request(
            method="get",
            url=f"{ctx.url_stripped}/api/v1/challs",
            headers=generate_headers(ctx),
        ) as response:
            # Validate and deserialize response
            data = await deserialize_response(response, model=ChallengesReponse)
            if not data or data.is_not_good():
                raise PlatformError(
                    data.message if data else f"unexpected answer ({response.status})"
                )

            # Iterate over challenges and parse them
            for challenge in data.data or []:
                yield challenge.convert(ctx.url_stripped)

    @classmethod
    async def get_solves(cls, ctx: PlatformCTX) -> dict[str, Optional[str]]:
        """Get our solves. The whole team shares one account, so players are unknown."""
        me = await cls.get_me(ctx)
        if me is None:
            raise PlatformError("couldn't read the team's solves")
        return {challenge.id: None for challenge in me.solves or []}

    @classmethod
    async def whoami(cls, ctx: PlatformCTX) -> Optional[str]:
        """Get the name of our team."""
        me = await cls.get_me(ctx)
        return me.name if me else None

    @classmethod
    async def pull_scoreboard(
        cls, ctx: PlatformCTX, max_entries_count: int = 20
    ) -> AsyncIterator[Team]:
        # Authorize if needed
        if not await ctx.login(cls.login):
            return

        async with aiohttp.request(
            method="get",
            url=f"{ctx.url_stripped}/api/v1/leaderboard/now",
            params={"limit": str(max_entries_count), "offset": "0"},
            headers=generate_headers(ctx),
        ) as response:
            # Validate and deserialize response
            data = await deserialize_response(response, model=LeaderboardResponse)
            if not data or data.is_not_good() or not data.data:
                return

            # Iterate over teams and parse them
            for team in data.data.leaderboard[:max_entries_count]:
                yield team.convert(ctx.url_stripped)

    @classmethod
    async def pull_scoreboard_datapoints(
        cls, ctx: PlatformCTX, count: int = 10
    ) -> Optional[list[TeamScoreHistory]]:
        """Get scoreboard data points for the top teams.

        Args:
            ctx: Platform context.
            count: Number of teams to fetch.

        Returns:
            A list where each element is a struct containing:
                - The team name (used as the label in the graph).
                - The timestamps of each solve (as `datetime` objects, these will fill
                  the x axis).
                - The number of accumulated points after each new solve (these will
                  fill the y axis).
        """
        if not await ctx.login(cls.login):
            return

        me = await cls.get_me(ctx)

        async with aiohttp.request(
            method="get",
            url=f"{ctx.url_stripped}/api/v1/leaderboard/graph",
            params={"limit": count, "offset": "0"},
            headers=generate_headers(ctx),
        ) as response:
            # Validate and deserialize response
            data = await deserialize_response(response, model=StandingsResponse)
            if not data or not data.data.graph:
                return

            graphs: list[TeamScoreHistory] = []

            for standing in data.data.graph:
                item = TeamScoreHistory(
                    name=standing.name,
                    is_me=standing.name == me.name if me is not None else False,
                )

                for solve in standing.points:
                    item.history.append(
                        TeamScoreHistory.HistoryItem(
                            time=datetime.fromtimestamp(solve.time // 1e3),
                            score=solve.score,
                        )
                    )

                graphs.append(item)

            return graphs

    @classmethod
    async def get_me(cls, ctx: PlatformCTX) -> Optional[Team]:
        # Authorize if needed
        if not await ctx.login(cls.login):
            return None

        async with aiohttp.request(
            method="get",
            url=f"{ctx.url_stripped}/api/v1/users/me",
            headers=generate_headers(ctx),
        ) as response:
            # Validate and deserialize response
            data = await deserialize_response(response, model=UserResponse)
            if not data or data.is_not_good():
                return

            # Parse as a team
            return data.data.convert(ctx.url_stripped)

    @classmethod
    async def pull_challenge_solvers(
        cls, ctx: PlatformCTX, challenge_id: str, limit: int = 10
    ) -> AsyncIterator[ChallengeSolver]:
        async with aiohttp.request(
            method="get",
            url=f"{ctx.url_stripped}/api/v1/challs/{challenge_id}/solves",
            params={"limit": str(limit), "offset": "0"},
            headers=generate_headers(ctx),
        ) as response:
            # Validate and deserialize response
            data = await deserialize_response(response, model=SolvesResponse)
            if not data or data.is_not_good():
                return

            # Iterate over challenge solvers and deserialize them
            for solver in data.data.solves:
                yield solver.convert()

    @classmethod
    async def get_challenge(
        cls, ctx: PlatformCTX, challenge_id: str
    ) -> Optional[Challenge]:
        """Retrieve a challenge from the rCTF platform.

        Args:
            ctx: Platform context.
            challenge_id: Challenge identifier.

        Returns:
            Parsed challenge.

        Notes:
            Because rCTF doesn't have an API endpoint for fetching a single challenge
            at a time, we need to request all challenges using the `/api/v1/challs`
            endpoint and loop through them in order to fetch a specific challenge.
        """

        # Iterate over unsolved challenges
        async for challenge in cls.pull_challenges(ctx):
            # Compare challenge IDs
            if challenge.id != challenge_id:
                continue

            return challenge

        # Obtain our team object
        our_team: Team = await cls.get_me(ctx)
        if our_team is None:
            return None

        # Iterate over solved challenges
        for challenge in our_team.solves or []:
            # Compare challenge IDs
            if challenge.id != challenge_id:
                continue

            return challenge

        return None
