from collections.abc import Generator
from functools import partial
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage
from oddsrelay import OddsRelay, OddsRelayError

from tools.shared import NOTHING, fit, need, place, price, read, rows_wanted, shorten, split, until

NARROW = (
    "On the standard and dutching boards, naming fewer sports, bookmakers, exchanges or markets can lower the price. The "
    "other boards cost the same whatever the filters, and the start times and limit never change a price."
)


def at(event: dict[str, Any]) -> tuple[str, str]:
    return event["commence_time"], event["event_id"]


class MatchedOddsTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage]:
        yield self.create_json_message(read(self, lambda client: self.odds(client, tool_parameters)))

    def odds(self, client: OddsRelay, p: dict[str, Any]) -> dict[str, Any]:
        limit, after, boards = rows_wanted(p, 100), place(p, r"([^|]+)\|([^|]+)"), need(p, "board", "standard")
        if len(boards) > 1:
            raise OddsRelayError("board takes one board a call. Nothing was asked and nothing spent.")
        call = partial(
            client.odds,
            boards[0],
            region="uk",  # the only region with matched boards; named, since an account may start in another
            sports=need(p, "sports", "soccer"),
            bookmakers=split(p.get("bookmakers")),
            exchanges=split(p.get("exchanges")),
            markets=split(p.get("markets")),
            commence_time_from=p.get("commence_from") or None,
            commence_time_to=until(p.get("commence_to")),
        )
        asked = price(self, p, call, NARROW)
        if p.get("quote"):
            return {"quote": asked}
        res = call()
        every = sorted(res.data["data"], key=at)
        rows = [event for event in every if not after or at(event) > after]
        kept = fit(rows, limit)
        if rows and not kept:  # longer than a whole reply
            kept, rows = 1, [shorten(rows[0]), *rows[1:]]
        out = {"board": boards[0], "processed_at": res.data["meta"].get("processed_at"), "total": len(every), "events": rows[:kept]}
        if left := len(rows) - kept:
            out["more"] = f"{left} more events not shown. next_cursor goes on from here: it reads the board again, at its full price."
            out["next_cursor"] = "|".join(at(rows[kept - 1]))
        if not every:
            out["note"] = NOTHING
        return {**out, "tokens": {"cost": res.tokens.cost, "remaining": res.tokens.remaining}}
