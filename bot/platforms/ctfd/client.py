import io
import logging
from datetime import datetime
from enum import Enum
from typing import AsyncIterator, Collection, TypeVar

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
from platforms.ctfd.schemas import (
    ChallengeResponse,
    ChallengesResponse,
    MeResponse,
    OwnSolvesResponse,
    ScoreboardResponse,
    SolvesResponse,
    StandingsResponse,
    UserResponse,
)
from pydantic import BaseModel, ValidationError
from utils.http import deserialize_response

_log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class ChallengeType(str, Enum):
    dynamic = "dynamic"
    hidden = "hidden"
    standard = "standard"


def generate_headers(ctx: PlatformCTX) -> dict[str, str]:
    """Generate the headers for an authenticated request."""
    return {
        "Authorization": f"Token {ctx.session.token}",
        # CTFd ignores the access token without this, even on GET requests.
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT(),
    }


class CTFd(PlatformABC):
    name = "CTFd"

    @classmethod
    async def match_platform(cls, ctx: PlatformCTX) -> bool:
        """Check whether a website is using the CTFd framework.

        Args:
            ctx: Platform context.

        Returns:
            True if the platform is using CTFd, else False.

        Raises:
            aiohttp.ClientError: if something goes wrong while communicating with the
                platform.
        """
        async with aiohttp.request(
            method="get",
            url=f"{ctx.url_stripped}/plugins/challenges/assets/view.js",
            headers={"User-Agent": USER_AGENT()},
        ) as response:
            return "CTFd" in await response.text()

    @classmethod
    async def login(cls, ctx: PlatformCTX) -> Optional[Session]:
        """Create a session from a player's CTFd access token.

        Args:
            ctx: Platform context.

        Returns:
            A session object, or None if there's no token.
        """
        token = ctx.args.get("token")
        return Session(token=token) if token else None

    @classmethod
    async def fetch(cls, ctx: PlatformCTX, url: str) -> Optional[io.BytesIO]:
        """Fetch a URL endpoint from the CTFd platform and return its response.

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
        """Pull the challenges from the CTFd platform.

        Args:
            ctx: Platform context.
            known: IDs for which the summary is enough. The others cost one extra
                request each, to get the description and files.

        Yields:
            The parsed challenges.
        """
        data = await cls._get(ctx, "/api/v1/challenges", ChallengesResponse)

        for summary in data.data:
            if summary.type == ChallengeType.hidden:
                continue

            challenge = None
            if str(summary.id) not in known:
                challenge = await cls.get_challenge(ctx, str(summary.id))

            yield challenge or summary.convert(ctx.url_stripped)

    @classmethod
    async def get_solves(cls, ctx: PlatformCTX) -> dict[str, Optional[str]]:
        """Get our solves, along with the player behind each one."""
        try:
            data = await cls._get(ctx, "/api/v1/teams/me/solves", OwnSolvesResponse)
        except PlatformError:
            # Not in team mode.
            data = await cls._get(ctx, "/api/v1/users/me/solves", OwnSolvesResponse)

        return {str(x.challenge_id): x.user_name for x in data.data}

    @classmethod
    async def whoami(cls, ctx: PlatformCTX) -> Optional[str]:
        """Get the name of the account the access token belongs to."""
        try:
            return (await cls._get(ctx, "/api/v1/users/me", MeResponse)).data.name
        except PlatformError:
            return None

    @classmethod
    async def _get(cls, ctx: PlatformCTX, path: str, model: type[T]) -> T:
        """Read an API endpoint.

        Raises:
            PlatformError: if the response isn't the expected one, with the message from
                CTFd when there's one (e.g., "CTF has not started yet").
        """
        if not await ctx.login(cls.login):
            raise PlatformError("no access token")

        async with aiohttp.request(
            method="get",
            url=f"{ctx.url_stripped}{path}",
            headers=generate_headers(ctx),
            allow_redirects=False,
        ) as response:
            try:
                body = await response.json()
            except (aiohttp.ContentTypeError, ValueError):
                body = None

            if response.status == 200:
                try:
                    return model.model_validate(body)
                except ValidationError as err:
                    _log.warning("Unexpected response from %s: %s", path, err)

            message = body.get("message") if isinstance(body, dict) else None
            raise PlatformError(message or f"unexpected answer ({response.status})")

    @classmethod
    async def pull_scoreboard(
        cls, ctx: PlatformCTX, max_entries_count: int = 20
    ) -> AsyncIterator[Team]:
        """Get scoreboard from the CTFd platform.

        Args:
            ctx: Platform context.
            max_entries_count: Max entries count

        Returns:
            A list of teams sorted by rank in descending order.
        """
        if not await ctx.login(cls.login):
            return

        async with aiohttp.request(
            method="get",
            url=f"{ctx.url_stripped}/api/v1/scoreboard",
            headers=generate_headers(ctx),
            allow_redirects=False,
        ) as response:
            # Validate and deserialize response
            data = await deserialize_response(response, model=ScoreboardResponse)
            if not data:
                return

            for team in data.data[:max_entries_count]:
                yield team.convert()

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
                - The change in the number of points (these will add to form the y axis
                  values).
        """
        if not await ctx.login(cls.login):
            return

        me = await cls.get_me(ctx)

        async with aiohttp.request(
            method="get",
            url=f"{ctx.url_stripped}/api/v1/scoreboard/top/{count}",
            headers=generate_headers(ctx),
            allow_redirects=False,
        ) as response:
            # Validate and deserialize response
            data = await deserialize_response(response, model=StandingsResponse)
            if not data or not data.data:
                return

            graphs: list[TeamScoreHistory] = []

            for standing in data.data.values():
                item = TeamScoreHistory(
                    name=standing.name,
                    is_me=standing.name == me.name if me is not None else False,
                )

                score = 0
                for solve in standing.solves:
                    score += solve.value

                    item.history.append(
                        TeamScoreHistory.HistoryItem(
                            time=datetime.strptime(solve.date, "%Y-%m-%dT%H:%M:%S.%fZ"),
                            score=score,
                        )
                    )

                graphs.append(item)

            return graphs[:count]

    @classmethod
    async def pull_challenge_solvers(
        cls, ctx: PlatformCTX, challenge_id: str, limit: int = 10
    ) -> AsyncIterator[ChallengeSolver]:
        if not await ctx.login(cls.login):
            return

        async with aiohttp.request(
            method="get",
            url=f"{ctx.url_stripped}/api/v1/challenges/{challenge_id}/solves",
            headers=generate_headers(ctx),
            allow_redirects=False,
        ) as response:
            # Validate and deserialize response
            data = await deserialize_response(response, model=SolvesResponse)
            if not data:
                return

            for solver in data.data[: limit if limit != 0 else len(data.data)]:
                yield solver.convert()

    @classmethod
    async def get_challenge(
        cls, ctx: PlatformCTX, challenge_id: str
    ) -> Optional[Challenge]:
        """Get a challenge by its ID.

        Args:
            ctx: Platform context.
            challenge_id: Numerical challenge ID.

        Returns:
            Parsed challenge.
        """
        if not await ctx.login(cls.login):
            return None

        async with aiohttp.request(
            method="get",
            url=f"{ctx.url_stripped}/api/v1/challenges/{challenge_id}",
            headers=generate_headers(ctx),
            allow_redirects=False,
        ) as response:
            # Validate and deserialize response
            data = await deserialize_response(response, model=ChallengeResponse)
            if not data:
                return

            return data.data.convert(ctx.url_stripped)

    @classmethod
    async def get_me(cls, ctx: PlatformCTX) -> Optional[Team]:
        """Get our team info.

        Args:
            ctx: Platform context.

        Returns:
            Parsed team info.
        """
        if not await ctx.login(cls.login):
            return None

        async with aiohttp.request(
            method="get",
            url=f"{ctx.url_stripped}/api/v1/teams/me",
            headers=generate_headers(ctx),
            allow_redirects=False,
        ) as response:
            # Validate and deserialize response
            data = await deserialize_response(response, model=UserResponse)
            if not data:
                return

            return data.data.convert()
