"""What the three tools share: reading the form, pricing a call before it is made, and fitting a reply to a model."""

import json
import re
from collections.abc import Callable
from typing import Any

from dify_plugin import Tool
from oddsrelay import APIError, OddsRelay, OddsRelayError, Result

DEFAULT_TOKEN_LIMIT = 500  # when the setting beside the API key is empty
REPLY_BUDGET = 30_000  # characters of rows per reply, so one reply fits in a model's context
PARTS = ("bookmakers", "markets", "outcomes", "back")
MARKETS = (
    "Market keys differ: raw_odds takes keys such as h2h, h2h_lay, handicap and over_under, and outright_winner for "
    "racing and golf. For matched_odds they change with the sport: lookup lists them when the sport is named."
)
NOTHING = (
    "Nothing on the board matches these filters and times now. Lookup lists the sports and bookmakers of each region at "
    "no cost. " + MARKETS
)


def split(value: Any) -> list[str] | None:
    """The values typed in one field, separated by commas. None when there are none, which means no filter."""
    return [part.strip() for part in str(value or "").split(",") if part.strip()] or None


def need(p: dict[str, Any], field: str, example: str) -> list[str]:
    """A field the call makes no sense without. An agent can leave one out, or send it blank."""
    if values := split(p.get(field)):
        return values
    raise OddsRelayError(f"{field} is empty: name at least one, such as {example}. Nothing was asked and nothing spent.")


def rows_wanted(p: dict[str, Any], default: int) -> int:
    try:
        return min(max(int(p.get("limit") or default), 1), 100)
    except ValueError:
        raise OddsRelayError(f"limit is a number from 1 to 100, not {p['limit']}. Nothing was asked and nothing spent.") from None


def place(p: dict[str, Any], pattern: str) -> tuple[str, ...] | None:
    """Where the last reply stopped, read from its next_cursor. None on a first call; anything else is refused."""
    cursor = str(p.get("cursor") or "").strip()
    if not cursor:
        return None
    if found := re.fullmatch(pattern, cursor):
        return found.groups()
    raise lost_place()


def lost_place() -> OddsRelayError:
    return OddsRelayError(
        "cursor not recognised: pass next_cursor exactly as the last reply gave it, or leave it out to start at the "
        "beginning. Nothing was asked and nothing spent."
    )


def until(value: Any) -> str | None:
    """A latest start time. A date alone means the end of that day; the API would read it as its first moment."""
    text = str(value or "").strip()
    return f"{text}T23:59:59Z" if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else text or None


def token_limit(credentials: dict[str, Any]) -> int:
    """The most one call may cost. It is kept beside the API key, where a model cannot change it."""
    text = str(credentials.get("token_limit") or DEFAULT_TOKEN_LIMIT).strip()
    if text.isdecimal():
        return int(text)
    # The text is not repeated: somebody may have pasted the key into the wrong box.
    raise OddsRelayError(f"Token limit is a whole number, such as {DEFAULT_TOKEN_LIMIT}: change it beside the API key.")


def read(tool: Tool, work: Callable[[OddsRelay], dict[str, Any]]) -> dict[str, Any]:
    """Do one tool's work. A failure fails the node, in words a person or an agent can act on."""
    try:
        # A fresh client per call, so nothing is shared between Dify users and a repeated call is priced again.
        return work(OddsRelay(tool.runtime.credentials["api_key"]))
    except Exception as err:
        raise ValueError(explain(err)) from None


def price(tool: Tool, p: dict[str, Any], call: Callable[..., Result], narrow: str) -> dict[str, Any]:
    """Ask what a call costs, which is free. Above the limit that ends it, unless the price was all that was wanted."""
    limit = token_limit(tool.runtime.credentials)
    asked = call(quote=True).data
    if asked["cost"] > limit and not p.get("quote"):
        raise OddsRelayError(
            f"over_token_limit: this call is priced at {asked['cost']} tokens, above the Token limit of {limit}, so it was "
            f"not made and nothing was spent. {narrow} Only the person who set up OddsRelay in Dify can raise the limit, "
            "beside the API key."
        )
    return {"cost": asked["cost"], "remaining": asked["remaining"]}


def explain(err: Exception) -> str:
    """What went wrong and what the API sent with it. The client never puts the key in an error."""
    if not isinstance(err, OddsRelayError):  # the network, or a reply cut off on the way
        return (
            f"The call to api.oddsrelay.io failed before a usable reply came back ({type(err).__name__}: {err}). An "
            "odds call that reached the API may already have spent its tokens."
        )
    text = str(err)
    if isinstance(err, APIError):
        if valid := err.error.get("valid"):  # the accepted values, after an unknown one
            text += f" Accepted: {', '.join(map(str, valid))}."
    return text


def size(row: Any) -> int:
    return len(json.dumps(row))


def fit(rows: list[Any], limit: int, room: int = REPLY_BUDGET) -> int:
    """How many of the first rows go in this reply: those that fit, and never more than `limit`."""
    n = 0
    for row in rows[:limit]:
        room -= size(row)
        if room < 0:
            break
        n += 1
    return n


def shorten(row: dict[str, Any], room: int = REPLY_BUDGET) -> dict[str, Any]:
    """A row too long for a whole reply, with as many of its bookmakers, markets or outcomes as fit, and a count of the rest."""
    part = next((name for name in PARTS if isinstance(row.get(name), list)), None)
    if size(row) <= room or not part:
        return row
    room -= size({**row, part: []})
    kept = max(fit(row[part], len(row[part]), room), 1)
    out = {**row, part: [shorten(each, room) for each in row[part][:kept]]}
    if left := len(row[part]) - kept:
        out["more"] = f"{left} more {part} not shown, to keep the reply short: name the bookmakers and markets you want."
    return out
