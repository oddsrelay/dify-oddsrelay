import json
from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage
from oddsrelay import OddsRelay, OddsRelayError

from tools.shared import REPLY_BUDGET, need, read, rows_wanted, split, trim


def whole_sport(row: dict[str, Any]) -> str:
    """The key of a name's whole sport, as the odds tools take it."""
    return row["group"].lower().replace(" ", "_").replace("-", "_")


class LookupTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage]:
        p = tool_parameters
        region = str(p.get("region") or "").strip().lower() or None

        def sports(client: OddsRelay) -> dict[str, Any]:
            rows, cursor = [], None
            while True:  # the whole list, a few calls that cost nothing
                body = client.sports(region=region, cursor=cursor).data
                rows += body["data"]
                cursor = body["meta"].get("next_cursor")
                if not cursor:
                    break
            words = str(p.get("sport") or "").lower().replace("_", " ").split()
            whole, named = {whole_sport(row) for row in rows}, "_".join(words)
            if not words:
                return {"sports": sorted(whole), "note": "Each is a key the odds tools take. Name one as sport to list its competitions."}
            # One competition goes by several names, and its competition key reads them all. A name without one is shared
            # by several competitions (Premier League), so it comes last and says so.
            titles, markets, found = {row["key"]: row["title"] for row in rows}, {}, {}
            for row in rows:
                markets.setdefault(row["competition_key"] or row["key"], set()).update(row["markets"])
            for row in rows:
                name = f"{row['key']} {row['title']}".lower()
                if whole_sport(row) == named if named in whole else all(word in name for word in words):
                    key = row["competition_key"] or row["key"]
                    found[key] = {"key": key, "title": titles.get(key, row["title"])}
                    if not row["competition_key"]:
                        found[key]["shared"] = True
            out = trim(sorted(found.values(), key=lambda row: "shared" in row), rows_wanted(p, 50), "sports")
            if "more" in out:
                left = len(found) - len(out["sports"])
                out["more"] = f"{left} more not shown: name the country or the league too, such as soccer england."
            if held := set().union(*(markets[key] for key in found)):  # none abroad, where there is no matched board
                out["matched_markets"] = sorted(held)
            return out

        def events(client: OddsRelay) -> dict[str, Any]:
            # Our cursor is "<start>|<id>|<the API's cursor>": the last event shown, as the list is in that order, so an
            # event that starts between two calls moves nothing.
            start, last, cursor = (str(p.get("cursor") or "").strip().split("|") + ["", ""])[:3]
            sport = ",".join(need(p, "sport", "tennis or basketball_nba"))
            body = client.events(sport, region=region, cursor=cursor or None).data
            rows = [e for e in body["data"] if (e["commence_time"], e["id"]) > (start, last)]
            shown = rows[: rows_wanted(p, 50)]
            while len(shown) > 1 and len(json.dumps(shown)) > REPLY_BUDGET:
                shown.pop()
            out: dict[str, Any] = {"events": shown}
            if len(rows) > len(shown):
                out["next_cursor"] = f"{shown[-1]['commence_time']}|{shown[-1]['id']}|{cursor}"
            elif following := body["meta"].get("next_cursor"):
                out["next_cursor"] = f"||{following}"
            return out

        def bookmakers(client: OddsRelay) -> dict[str, Any]:
            return {"bookmakers": client.bookmakers(region=region).data["data"]}  # one short list, always whole

        def regions(client: OddsRelay) -> dict[str, Any]:
            return {"regions": [{"code": r["code"], "name": r["name"]} for r in client.regions().data["regions"]]}

        def work(client: OddsRelay) -> dict[str, Any]:
            what = need(p, "what", "sports")[0]
            lists = {"sports": sports, "events": events, "bookmakers": bookmakers, "regions": regions}
            if what not in lists:
                raise OddsRelayError(f"what is one of sports, events, bookmakers and regions, not {what}.")
            return lists[what](client)

        yield self.create_json_message(read(self, work))
