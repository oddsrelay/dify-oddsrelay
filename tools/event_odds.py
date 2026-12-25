from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage
from oddsrelay import NotFoundError, OddsRelayError

from tools.shared import need, rows_wanted, spend, split, trim


class EventOddsTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage]:
        p = tool_parameters
        region = str(p.get("region") or "").strip().lower() or None

        def shape(event: dict[str, Any]) -> dict[str, Any]:
            # The route takes no bookmaker or market filter, so the reply is narrowed here: the price stays the event's.
            names = [name.lower() for name in split(p.get("bookmakers")) or []]
            markets = [key.lower() for key in need(p, "markets", "h2h")]
            books = [b for b in event["bookmakers"] if not names or b["key"] in names or b["title"].lower() in names]
            kept = [{**b, "markets": [m for m in b["markets"] if m["key"] in markets]} for b in books]
            out = {"region": region or "uk", **event, **trim([b for b in kept if b["markets"]], rows_wanted(p, 10), "bookmakers")}
            known = {b["key"] for b in event["bookmakers"]} | {b["title"].lower() for b in event["bookmakers"]}
            held = {m["key"] for b in event["bookmakers"] for m in b["markets"]}
            notes = []
            if lost := [name for name in names if name not in known]:
                notes.append(f"Not pricing this event: {', '.join(lost)}. Pricing it: {', '.join(sorted(b['key'] for b in event['bookmakers']))}.")
            if lost := [b["key"] for b in kept if names and not b["markets"]]:
                notes.append(f"Pricing this event, but not these markets: {', '.join(lost)}.")
            if lost := [key for key in markets if key not in held]:
                notes.append(f"Not among this event's markets: {', '.join(lost)}. Its markets: {', '.join(sorted(held))}.")
            if notes:
                out["note"] = " ".join(notes)
            return out

        def call(client: Any, **price: Any) -> Any:
            need(p, "markets", "h2h")  # before anything is spent
            event_id = ",".join(need(p, "event_id", "or_evt_da71d5873e85"))
            try:
                return client.event(event_id, region=region, in_play=p.get("in_play") or None, **price)
            except NotFoundError as err:
                if "in play" in str(err):  # the API knows the event, and says what to ask for
                    raise
                raise OddsRelayError(f"{err} It was looked for in {region or 'uk'}: name the region the id came from.") from None

        yield self.create_json_message(
            spend(
                self,
                p,
                call,
                shape,
                "An event is priced whole: naming fewer bookmakers or markets does not lower its price.",
            )
        )
