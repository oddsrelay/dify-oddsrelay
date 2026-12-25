"""What the four tools share: reading the form, pricing a call before it is made, and fitting a reply to a model."""

import json
from collections.abc import Callable
from typing import Any

from dify_plugin import Tool
from oddsrelay import APIError, OddsRelay, OddsRelayError, QuoteTooHigh, Result

DEFAULT_MAX_TOKENS = 500  # the limit when max_tokens is left empty: a call priced above it is not made
REPLY_BUDGET = 30_000  # characters of rows per reply, so one reply fits in a model's context
MARKETS = (
    "Market keys differ: raw_odds and event_odds take keys such as h2h, h2h_lay, handicap and over_under, and "
    "outright_winner for racing and golf. For matched_odds they change with the sport: lookup lists them when the sport "
    "is named."
)
NOTHING = (
    "Nothing on the board matches these filters now. Lookup lists the sports and bookmakers of each region at no cost. "
    + MARKETS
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
    return min(max(int(p.get("limit") or default), 1), 100)


def read(tool: Tool, work: Callable[[OddsRelay], dict[str, Any]]) -> dict[str, Any]:
    """Do one tool's work. A failure fails the node, in words a person or an agent can act on."""
    try:
        # A fresh client per call, so nothing is shared between Dify users and a repeated call is priced again.
        return work(OddsRelay(tool.runtime.credentials["api_key"]))
    except Exception as err:
        raise ValueError(explain(err)) from None


def spend(
    tool: Tool, p: dict[str, Any], call: Callable[..., Result], shape: Callable[[Any], dict[str, Any]], narrow: str
) -> dict[str, Any]:
    """Price one call, then stop there (quote), refuse it (above max_tokens) or make it."""

    def work(client: OddsRelay) -> dict[str, Any]:
        if p.get("quote"):
            price = call(client, quote=True).data
            return {"quote": {"cost": price["cost"], "remaining": price["remaining"]}}
        limit = p.get("max_tokens")
        try:
            res = call(client, max_tokens=DEFAULT_MAX_TOKENS if limit is None or limit == "" else int(limit))
        except QuoteTooHigh as err:
            raise OddsRelayError(
                f"over_max_tokens: this call is priced at {err.cost} tokens, above this tool's Token limit of "
                f"{err.max_tokens}, so it was not made and nothing was spent. {narrow} Only the person who set up "
                "this tool can raise the limit, in its settings."
            ) from None
        return {**shape(res.data), "tokens": {"cost": res.tokens.cost, "remaining": res.tokens.remaining}}

    return read(tool, work)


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


def fit(rows: list[Any], limit: int) -> tuple[list[Any], list[Any]]:
    """The rows that go in this reply, and the rest. A row too long for the room left is passed over."""
    shown, rest, size = [], [], 0
    for row in rows:
        length = len(json.dumps(row))
        if len(shown) < limit and size + length <= REPLY_BUDGET:
            shown.append(row)
            size += length
        else:
            rest.append(row)
    if rest and not shown:  # each is too long for a reply, so one goes in, with the bookmakers that fit
        row = rest.pop(0)
        shown.append({**row, **trim(row["bookmakers"], 100, "bookmakers")} if "bookmakers" in row else row)
    return shown, rest


def trim(rows: list[Any], limit: int, noun: str) -> dict[str, Any]:
    """The rows that fit, and a note counting the rest."""
    shown, rest = fit(rows, limit)
    if not rest:
        return {noun: shown}
    why = "to keep the reply short: narrow the filters" if len(shown) < limit else "raise limit (up to 100) or narrow the filters"
    return {noun: shown, "more": f"{len(rest)} more {noun} not shown; {why} (a new call, priced again)."}
