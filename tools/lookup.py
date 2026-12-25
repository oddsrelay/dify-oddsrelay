import re
from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage
from oddsrelay import OddsRelay, OddsRelayError

from tools.shared import fit, need, place, read, rows_wanted, until


def words_in(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower())


def whole_sport(row: dict[str, Any]) -> str:
    """The key of a name's whole sport, as the odds tools take it: Ice Hockey is ice_hockey."""
    return "_".join(words_in(row["group"]))


def find_sports(rows: list[dict[str, Any]], search: str, limit: int) -> dict[str, Any]:
    """The sports list, searched. A competition goes by several names, and its competition key reads them all, so that key
    stands for them. First the competitions whose own name has the words, then those found by another of their names, then
    the names several competitions share."""
    whole, words = {whole_sport(row) for row in rows}, words_in(search)
    if not words:
        return {"sports": sorted(whole), "note": "Each key reads the whole sport. Name one as sport to list its competitions."}
    sport = "soccer" if words == ["football"] else "_".join(words)

    def hit(row: dict[str, Any]) -> bool:
        if sport in whole:
            return whole_sport(row) == sport
        name = words_in(f"{row['key']} {row['title']}")
        # One or two letters are a word of their own (serie a); longer ones may be the start of one.
        found = [any(n == word if len(word) < 3 else n.startswith(word) for n in name) for word in words]
        return all(has or (word == "football" and "soccer" in name) for word, has in zip(words, found, strict=True))

    by_key, found = {row["key"]: row for row in rows}, {}
    for row in filter(hit, rows):
        own, shared = by_key.get(row["competition_key"] or row["key"], row), not row["competition_key"]
        entry = {"key": own["key"], "title": own["title"], **({"shared": True} if shared else {})}
        found[own["key"]] = (2 if shared else 0 if hit(own) else 1, entry)
    markets = {key for row in rows if (row["competition_key"] or row["key"]) in found for key in row["markets"]}
    names = [entry for _, entry in sorted(found.values(), key=lambda ranked: ranked[0])]
    shown = names[: fit(names, limit)]
    out: dict[str, Any] = {**({"sport": sport} if sport in whole else {}), "competitions": shown}  # that key reads them all
    if left := len(names) - len(shown):
        out["more"] = f"{left} more not shown: add a word, such as the country."
    if not names:
        out["note"] = "No competition's name has all these words: try fewer, or leave sport empty to list the sports."
    if markets:  # none abroad, where there is no matched board
        out["matched_markets"] = sorted(markets)
    return out


class LookupTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage]:
        p = tool_parameters
        region = str(p.get("region") or "").strip().lower() or None

        def sports(client: OddsRelay) -> dict[str, Any]:
            limit, rows, cursor = rows_wanted(p, 50), [], None
            while True:  # the whole list, a few calls that cost nothing
                body = client.sports(region=region, cursor=cursor).data
                rows += body["data"]
                cursor = body["meta"].get("next_cursor")
                if not cursor:
                    return find_sports(rows, str(p.get("sport") or ""), limit)

        def events(client: OddsRelay) -> dict[str, Any]:
            # Our cursor is "<start>|<id>|<the API's cursor>": the last event shown, as the list is in that order, so an
            # event that starts between two calls moves nothing.
            limit, sport = rows_wanted(p, 50), ",".join(need(p, "sport", "tennis or basketball_nba"))
            start, last, cursor = place(p, r"([^|]*)\|([^|]*)\|([\w=-]*)") or ("", "", "")
            times = {"commence_time_from": p.get("commence_from") or None, "commence_time_to": until(p.get("commence_to"))}
            body = client.events(sport, region=region, cursor=cursor or None, **times).data
            rows = [event for event in body["data"] if (event["commence_time"], event["id"]) > (start, last)]
            shown = rows[: max(fit(rows, limit), 1)]
            out: dict[str, Any] = {"events": shown}
            if len(rows) > len(shown):
                out["next_cursor"] = f"{shown[-1]['commence_time']}|{shown[-1]['id']}|{cursor}"
            elif following := body["meta"].get("next_cursor"):
                out["next_cursor"] = f"||{following}"
            if not rows and not start:
                out["note"] = f"No events of {sport} are listed now, or none in these times."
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
