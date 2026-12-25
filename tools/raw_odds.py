import json
from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage

from tools.shared import MARKETS, NOTHING, REPLY_BUDGET, fit, need, rows_wanted, spend, split


class RawOddsTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage]:
        p = tool_parameters
        limit = rows_wanted(p, 10)
        # A page can be bought whole and still be too long for one reply. The next call then asks for the events left
        # over by id, as many as fitted last time (one more when half the reply was free), and pays for those alone.
        # When none is left, the API's cursor goes on.
        # Our cursor is "<how many>|<ids left, separated by commas>|<the API's cursor>".
        count, ids, cursor = (str(p.get("cursor") or "").strip().split("|") + ["", ""])[:3]
        if not ids:
            count, cursor = "0", cursor or count
        waiting, now = split(ids) or [], min(int(count) if count.isdecimal() else 1, limit, 50) or 1  # the API takes 50 ids

        def shape(body: dict[str, Any]) -> dict[str, Any]:
            shown, rest = fit(body["data"], limit)
            left = waiting[now:] + [event["id"] for event in rest]  # a long one goes to the back
            following = cursor if waiting else body["meta"].get("next_cursor") or ""
            out = {key: body["meta"].get(key) for key in ("region", "processed_at")} | {"events": shown}
            if not waiting:
                out["total"] = body["meta"].get("total")
            if left:
                more = not rest and 2 * len(json.dumps(shown)) <= REPLY_BUDGET
                out["next_cursor"] = f"{len(shown) + more}|{','.join(left)}|{following}"
            elif following:
                out["next_cursor"] = following
            elif not shown:
                out["note"] = "The events left over are no longer on the board." if waiting else NOTHING
            held = {market["key"] for event in body["data"] for book in event["bookmakers"] for market in book["markets"]}
            if shown and (lost := [key for key in need(p, "markets", "h2h") if key.lower() not in held]):
                out["note"] = f"None of these events has: {', '.join(lost)}. {MARKETS}"
            return out

        yield self.create_json_message(
            spend(
                self,
                p,
                lambda client, **price: client.raw(
                    region=split(str(p.get("region") or "").lower()),
                    sports=need(p, "sports", "soccer"),
                    bookmakers=split(p.get("bookmakers")),
                    markets=need(p, "markets", "h2h"),
                    in_play=p.get("in_play") or None,
                    commence_time_from=p.get("commence_from") or None,
                    commence_time_to=p.get("commence_to") or None,
                    event_ids=waiting[:now] or None,
                    limit=limit,
                    cursor=None if waiting else cursor or None,
                    **price,
                ),
                shape,
                "Naming fewer bookmakers, markets or regions, or a smaller limit, lowers the price.",
            )
        )
