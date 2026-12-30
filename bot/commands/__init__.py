"""Discord commands."""

from commands.admin import admin
from commands.bookmark import Bookmark
from commands.challenges import chal, import_, progress, solved, status
from commands.ctftime import CTFTime
from commands.help import help_
from commands.manage import manage
from commands.new import new

__all__ = [
    "Bookmark",
    "CTFTime",
    "admin",
    "chal",
    "help_",
    "import_",
    "manage",
    "new",
    "progress",
    "solved",
    "status",
]
