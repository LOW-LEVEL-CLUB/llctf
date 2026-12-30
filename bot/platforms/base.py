import io
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import AsyncIterator, Callable, Collection, Optional

from pydantic import field_validator


class PlatformError(Exception):
    """The CTF platform answered, but not with what we asked for."""


@dataclass
class Session:
    """A session representation.

    Attributes:
        token: The authorization token.
        cookies: The session cookies.

    Methods:
        validate: Check the validity of this session.
    """

    token: Optional[str] = None
    cookies: dict[str, str] = field(default_factory=dict)

    def validate(self) -> bool:
        return len(self.cookies) > 0 or self.token is not None


@dataclass
class ChallengeSolver:
    """A class for representing a challenge solver.

    Attributes:
        team: The team that solved a challenge.
        solved_at: The solve time.
    """

    team: "Team"
    solved_at: datetime


@dataclass
class ChallengeFile:
    """A class representing a challenge file attachment.

    Attributes:
        url: The file attachment's URL.
        name: The file name.
    """

    url: str
    name: Optional[str] = None


@dataclass
class Challenge:
    """A class representing a CTF challenge.

    Attributes:
        id: The challenge ID (could be either numerical or in another form such as a
            UUID).
        tags: The challenge tags.
        category: The challenge category.
        name: The challenge name.
        description: The challenge description.
        value: The challenge value (i.e., number of awarded points) at the time of
            its creation (this may change if the scoring is dynamic).
        files: A list of file attachments associated to this challenge.
        connection_info: The challenge connection info.
        solves: The number of solves on this challenge.
        solved_by: List of solvers who solved this challenge.
        solved_by_me: Whether our team solved this challenge.

    TODO:
        Add max_attempts/attempts
        Add hints
        Add connection_info

    Notes:
        Some fields can remain unset depending on the platform.
        Not all platforms use a numerical ID for the challenges, for example, rCTF uses
        a UUID while CTFd prefers numerical identifiers. It is thus important to convert
        the ID to an integer before using it with CTFd for example.
    """

    id: str
    name: str
    category: str
    description: str
    tags: Optional[list[str]] = None
    value: Optional[int] = None
    files: Optional[list[ChallengeFile]] = None
    images: Optional[list[ChallengeFile]] = None
    connection_info: Optional[str] = None
    solves: Optional[int] = None
    solved_by: Optional[list[ChallengeSolver]] = None
    solved_by_me: bool = False

    @classmethod
    @field_validator("solved_by", mode="before")
    def validate_solved_by(
        cls, value: Optional[list[ChallengeSolver]]
    ) -> Optional[list[ChallengeSolver]]:
        if value is None:
            return value

        # Sort the solvers by their solve time
        value.sort(key=lambda x: x.solved_at)
        return value


@dataclass
class Team:
    """A class representing CTF team information as returned by the CTF platform.

    Attributes:
        id: The team ID.
        name: The team name.
        score: The current team score.
        invite_token: The team invite token (only used for rCTF.)
        solves: A list of challenges that this team solved (only used for rCTF).
    """

    id: str
    name: str
    score: Optional[int] = None
    invite_token: Optional[str] = None
    solves: Optional[list[Challenge]] = None

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Team):
            return NotImplemented
        return self.id == other.id or self.name == other.name


@dataclass
class TeamScoreHistory:
    """A class representing CTF team score history.

    Attributes:
        name: The team name.
        is_me: Set to true if this team is the team that we're currently authorized as.
        history: Score history.
    """

    @dataclass
    class HistoryItem:
        time: datetime
        score: int

    name: str
    is_me: bool = False
    history: list[HistoryItem] = field(default_factory=list)


@dataclass
class CategoryStats:
    """Statistics for a single challenge category.

    Attributes:
        category: The category name.
        total: Total number of challenges in this category.
        solved: Number of solved challenges in this category.
    """

    category: str
    total: int
    solved: int


@dataclass
class TeamCategoryStats:
    """Category statistics for a team.

    Attributes:
        team_name: The team name.
        is_me: Whether this is our team.
        stats: List of category statistics for this team.
    """

    team_name: str
    is_me: bool
    stats: list[CategoryStats]


@dataclass
class PlatformCTX:
    """A class representing a platform context.

    Attributes:
        base_url: The platform base URL.
        args: A custom set of arguments, such as `email`, `login`, `password`, `token`,
            and so on. None of these are required by default and everything should be
            checked within the platform itself.
        session: The session object for accessing private sections of a platform.

    Properties:
        url_stripped: Return the base URL without a trailing slash.

    Methods:
        get_args: Get arguments from the set of custom arguments, optionally extending
            them with additional items.
        is_authorized: Check if our session is valid for querying private sections of
            the platform.
        login: Login to the CTF platform and store the login session.

    Notes:
        Ideally we should have automatic validation for the attributes (e.g., Pydantic).
    """

    base_url: str
    args: dict[str, str] = field(default_factory=dict)
    session: Optional[Session] = None

    @property
    def url_stripped(self) -> str:
        return self.base_url.strip("/")

    @staticmethod
    def from_credentials(credentials: dict[str, str]) -> "PlatformCTX":
        """Custom constructor that initializes a class instance from a set of
        credentials.

        Args:
            credentials: A dictionary of credentials. It must contain at least at the
            URL of the CTF platform.
        """
        return PlatformCTX(
            base_url=credentials["url"],
            args=credentials,
        )

    def get_args(self, *required_fields: str, **kwargs: str) -> dict[str, str]:
        """Get arguments from the set of custom arguments (i.e., self.args), optionally
        extending them with additional items.

        Args:
            required_fields: A set of required field names.
            kwargs: Additional (key, value) pairs to include in the result.

        Returns:
            A dictionary of arguments (e.g., email, password, etc.).
        """
        result: dict[str, str] = {
            key: value for key, value in self.args.items() if key in required_fields
        }

        for k, v in kwargs.items():
            result[k] = v

        return result

    def is_authorized(self) -> bool:
        """Check whether our session is authorized.

        Returns:
            True if our session is authorized, False otherwise.
        """
        return self.session is not None and self.session.validate()

    async def login(self, login_routine: Callable) -> bool:
        """Attempt to log in to the CTF platform using the platform-specific login
        routine if the current session is unauthorized.

        Args:
            login_routine: The function that handles the login routine.

        Returns:
            A boolean representing whether we've been authorized.
        """
        if not self.is_authorized():
            self.session = await login_routine(self)

        return self.is_authorized()


class PlatformABC(ABC):
    """An abstract base class representing a CTF platform.

    Platforms are only ever read. Players submit flags on the CTF site themselves, with
    their own account, so there is deliberately no way to submit a flag or register.

    Notes:
        If some methods return None instead of the result, it means that
        something went horribly wrong within the communication logic, it might be worth
        to try again.
    """

    name: str = "ABC"

    @classmethod
    @abstractmethod
    async def match_platform(cls, ctx: PlatformCTX) -> bool:
        pass

    @classmethod
    @abstractmethod
    async def login(cls, ctx: PlatformCTX) -> Optional[Session]:
        pass

    @classmethod
    @abstractmethod
    async def fetch(cls, ctx: PlatformCTX, url: str) -> Optional[io.BytesIO]:
        pass

    @classmethod
    @abstractmethod
    async def pull_challenges(
        cls, ctx: PlatformCTX, known: Collection[str] = ()
    ) -> AsyncIterator[Challenge]:
        """Yield every visible challenge.

        Challenges whose ID is in `known` may come without their description and
        files, which saves one request each on platforms that need it.

        Raises:
            PlatformError: if the platform refuses to list its challenges.
        """
        yield Challenge(id="", name="", category="", description="")

    @classmethod
    @abstractmethod
    async def get_solves(cls, ctx: PlatformCTX) -> dict[str, Optional[str]]:
        """Map the ID of each challenge our team solved to the name of the player who
        solved it, or to None if the platform doesn't track players.

        Raises:
            PlatformError: if the solves can't be read.
        """

    @classmethod
    @abstractmethod
    async def whoami(cls, ctx: PlatformCTX) -> Optional[str]:
        """Return the account name behind the credentials, None if they're invalid."""

    @classmethod
    @abstractmethod
    async def pull_scoreboard(
        cls, ctx: PlatformCTX, max_entries_count: int = 20
    ) -> AsyncIterator[Team]:
        yield Team(id="", name="")

    @classmethod
    @abstractmethod
    async def pull_scoreboard_datapoints(
        cls, ctx: PlatformCTX, count: int = 10
    ) -> Optional[list[TeamScoreHistory]]:
        pass

    @classmethod
    @abstractmethod
    async def get_challenge(
        cls, ctx: PlatformCTX, challenge_id: str
    ) -> Optional[Challenge]:
        pass

    @classmethod
    @abstractmethod
    async def pull_challenge_solvers(
        cls, ctx: PlatformCTX, challenge_id: str, limit: int = 10
    ) -> AsyncIterator[ChallengeSolver]:
        yield ChallengeSolver(team=Team(id="", name=""), solved_at=datetime.utcnow())

    @classmethod
    @abstractmethod
    async def get_me(cls, ctx: PlatformCTX) -> Optional[Team]:
        pass
