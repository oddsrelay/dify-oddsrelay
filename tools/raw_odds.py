from collections.abc import Generator
from functools import partial
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage
from oddsrelay import OddsRelay, Result

from tools.shared import (
    MARKETS,
    NOTHING,
    REPLY_BUDGET,
    fit,
    lost_place,
    need,
    place,
    price,
    read,
    rows_wanted,
    shorten,
    size,
    split,
    token_limit,
    until,
)

PLACE = r"(\d+):([\w,]*)\|([\w=-]*)"  # next_cursor: "<how many ids>:<ids of events not shown yet>|<the API's cursor>"


class RawOddsTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage]:
        yield self.create_json_message(read(self, lambda client: self.odds(client, tool_parameters)))

    def odds(self, client: OddsRelay, p: dict[str, Any]) -> dict[str, Any]:
        limit, markets, named = rows_wanted(p, 10), need(p, "markets", "h2h"), split(p.get("event_ids"))
        if not named:
            need(p, "sports", "soccer, or fill in event_ids")
        count, ids, cursor = place(p, PLACE) or (len(named or []), ",".join(named or []), "")
        waiting = split(ids) or []
        if len(waiting) != int(count):  # an id lost in the copying would be an event nobody hears of
            raise lost_place()
        playing = p.get("in_play") or None
        same = {"region": split(str(p.get("region") or "").lower()), "bookmakers": split(p.get("bookmakers")), "markets": markets}

        def page(n: int, **quote: Any) -> Result:
            if waiting:
                # An event read by its id costs its own share of the whole board. Naming its sport, a time or "only in
                # play" beside the id would raise that, so none of them is sent.
                state = "include" if named or playing == "only" else playing
                return client.raw(**same, event_ids=waiting[:n], in_play=state, limit=n, **quote)
            return client.raw(
                **same,
                sports=split(p.get("sports")),
                in_play=playing,
                commence_time_from=p.get("commence_from") or None,
                commence_time_to=until(p.get("commence_to")),
                limit=n,
                cursor=cursor or None,
                **quote,
            )

        most = min(limit, len(waiting), 50) if waiting else limit  # the API takes 50 ids
        # The price of every event this call may read. It then buys them a few at a time and stops when the reply is full,
        # so what does not fit is not paid for. Each page rounds its price up, so each one after the first needs a token
        # to spare under the limit.
        asked = price(self, p, partial(page, most), NARROW)
        if p.get("quote"):
            return {"quote": asked}
        spare = token_limit(self.runtime.credentials) - asked["cost"]
        by_id, shown, room, spent, read_so_far, gone, held = bool(waiting), [], REPLY_BUDGET, 0, 0, [], set()
        n = 1
        while True:
            n = min(n, most - read_so_far)
            res = page(n)
            rows, meta = res.data["data"], res.data["meta"]
            read_so_far += n
            spent += res.tokens.cost or 0
            held |= {market["key"] for event in rows for book in event["bookmakers"] for market in book["markets"]}
            if by_id:
                back = {event["id"] for event in rows}.union(*(event.get("previous_ids") or [] for event in rows))
                gone += [id for id in waiting[:n] if id not in back]
                waiting = waiting[n:]
            else:
                cursor = meta.get("next_cursor") or ""
            kept = fit(rows, len(rows), room)
            if rows and not shown and not kept:  # longer than a whole reply
                kept, rows = 1, [shorten(rows[0]), *rows[1:]]
            shown += rows[:kept]
            room -= sum(map(size, rows[:kept]))
            waiting = [event["id"] for event in rows[kept:]] + waiting
            # Next, as many as are likely to fit in the room left, and never more than twice the last lot: one match can be
            # thirty times as long as the next.
            n = min(2 * n, room * len(shown) // (REPLY_BUDGET - room)) if shown else 2 * n
            if kept < len(rows) or n < 1 or spare < 1 or read_so_far >= most or not (waiting if by_id else cursor):
                break
            spare -= 1

        out = {"region": meta.get("region"), "processed_at": meta.get("processed_at"), "events": shown}
        if not by_id:
            out["total"] = meta.get("total")
        if waiting or cursor:
            out["next_cursor"] = f"{len(waiting)}:{','.join(waiting)}|{cursor}"
        notes = []
        if gone:
            notes.append(f"Not on the board now, or without these markets and bookmakers: {', '.join(gone)}.")
        if not shown:
            notes += [] if gone else [NOTHING]
        elif lost := [key for key in markets if key.lower() not in held]:
            notes.append(f"None of these events has: {', '.join(lost)}. {MARKETS}")
        if notes:
            out["note"] = " ".join(notes)
        return {**out, "tokens": {"cost": spent, "remaining": res.tokens.remaining}}


NARROW = (
    "Naming fewer bookmakers, markets or regions, or a smaller limit, lowers the price. One competition, one day or only what "
    "is in play costs as much as the whole sport: list those events with lookup, at no cost, and name them in event_ids."
)
