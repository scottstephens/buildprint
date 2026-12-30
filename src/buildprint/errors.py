from __future__ import annotations

import difflib
from collections.abc import Iterable


class BuildError(Exception):
    """A problem the user can fix. The command line prints it without a traceback."""


def suggest(name: str, known: Iterable[str]) -> str:
    """' Did you mean ...?', or nothing when no known name is close."""
    close = difflib.get_close_matches(str(name), list(known), n=3)
    return f" Did you mean {' or '.join(close)}?" if close else ""
