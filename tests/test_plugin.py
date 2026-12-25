"""Runs the plugin on stubbed replies: no test reaches the API. From the repo root: python -m unittest tests/test_plugin.py"""

import gzip
import io
import json
import re
import unittest
import urllib.error
import urllib.parse
from email.message import Message
from pathlib import Path
from unittest import mock

import yaml
from dify_plugin.entities.tool import ToolProviderConfiguration
from dify_plugin.errors.tool import ToolProviderCredentialValidationError

from provider.oddsrelay import OddsRelayProvider
from tools.event_odds import EventOddsTool
from tools.lookup import LookupTool
from tools.matched_odds import MatchedOddsTool
from tools.raw_odds import RawOddsTool
from tools.shared import DEFAULT_MAX_TOKENS

ROOT = Path(__file__).parent.parent
KEY = "test-key-123"  # not a real key


def raw_event(n, size=0, books=("paddy_power",)):
    """An event as raw odds serve it, `size` characters longer than it needs to be."""
    markets = [{"key": "h2h", "outcomes": [{"name": "Home", "price": 2.5, "side": "home"}]}]
    return {
        "id": f"or_evt_{n}",
        "sport_key": "soccer_fa_cup",
        "commence_time": f"2027-01-0{n + 1}T15:00:00Z",
        "home_team": "A" + "x" * size,
        "away_team": "B",
        "bookmakers": [{"key": key, "title": key.replace("_", " ").title(), "markets": markets} for key in books],
    }


def board_event(n, size=0):
    """An event as a matched board serves it."""
    return {"event_id": f"or_evt_{n}", "home_team": "A" + "x" * size, "away_team": "B", "markets": []}


EVENT = raw_event(1, books=("paddy_power", "ladbrokes"))
EVENT["bookmakers"][1]["markets"] = [{"key": "over_under", "outcomes": []}]
CHOICES = {  # what the API takes
    ("matched_odds", "board"): ["standard", "2up", "dutching", "each-way", "extra-place", "bog"],
    ("raw_odds", "in_play"): ["exclude", "include", "only"],
    ("event_odds", "in_play"): ["exclude", "include", "only"],
    ("lookup", "what"): ["sports", "events", "bookmakers", "regions"],
}
META = {"region": "uk", "processed_at": "now", "total": 3, "next_cursor": None}


class Api:
    """Stands in for urllib's opener. `replies` holds a path's (status, body), or a function of its query that gives one."""

    def __init__(self, cost=12, replies=None):
        self.cost, self.replies, self.asked, self.spent = cost, replies or {}, [], 0

    def open(self, req, timeout=None):
        url = urllib.parse.urlsplit(req.full_url)
        query = dict(urllib.parse.parse_qsl(url.query, keep_blank_values=True))
        self.asked.append((url.path, query, dict(req.header_items())))
        rows = raw_event if "/raw" in url.path or "/event" in url.path else board_event
        reply = self.replies.get(url.path, (200, {"meta": META, "data": [rows(n) for n in range(3)]}))
        status, body = reply(query) if callable(reply) else reply
        cost = self.cost if self.cost is not None else len(body["data"])  # None: one token an event
        if query.get("quote") == "true":
            status, body = 200, {"cost": cost, "remaining": 988}
        else:
            self.spent += cost
        headers = Message()
        headers["Content-Type"], headers["Content-Encoding"] = "application/json", "gzip"
        headers["X-Tokens-Cost"], headers["X-Tokens-Remaining"] = str(cost), "976"
        raw = io.BytesIO(gzip.compress(json.dumps(body).encode()))
        if status >= 300:
            raise urllib.error.HTTPError(req.full_url, status, "", headers, raw)
        raw.status, raw.headers = status, headers
        return raw


RAW = {"sports": "tennis", "markets": "h2h"}


class PluginTest(unittest.TestCase):
    def use(self, api):
        patch = mock.patch("oddsrelay.urllib.request.build_opener", return_value=api)
        patch.start()
        self.addCleanup(patch.stop)
        return api

    def run_tool(self, tool, **parameters):
        (message,) = tool.from_credentials({"api_key": KEY}).invoke(parameters)
        return message.message.json_object

    def test_forms_match_the_code(self):
        provider = ToolProviderConfiguration(**yaml.safe_load((ROOT / "provider/oddsrelay.yaml").read_text()))
        self.assertEqual([t.identity.name for t in provider.tools], ["matched_odds", "raw_odds", "event_odds", "lookup"])
        shared = (ROOT / "tools/shared.py").read_text()
        for form in provider.tools:
            used = set(re.findall(r'(?:p\.get\(|p\[|need\(p, )"(\w+)"', (ROOT / form.extra.python.source).read_text() + shared))
            priced = {"quote", "max_tokens"} if form.identity.name != "lookup" else set()
            self.assertEqual({p.name for p in form.parameters} & {"quote", "max_tokens"}, priced)
            self.assertLessEqual({p.name for p in form.parameters}, used, "on the form, but the code never reads it")
            # The person sets the token limit. Whatever a model may fill in is on the model's side of the form.
            hidden = {p.name: p.default for p in form.parameters if p.form.value == "form"}
            self.assertEqual(hidden, {"max_tokens": DEFAULT_MAX_TOKENS} if priced else {})
        choices = {(t.identity.name, p.name): [o.value for o in p.options or []] for t in provider.tools for p in t.parameters}
        self.assertEqual({field: values for field, values in choices.items() if values}, CHOICES)

    def test_a_call_is_priced_first_then_made(self):
        api = self.use(Api())
        out = self.run_tool(MatchedOddsTool, board="standard", sports="soccer", bookmakers="Paddy Power, ladbrokes ,", limit=2)
        self.assertEqual([e["event_id"] for e in out["events"]], ["or_evt_0", "or_evt_1"])
        self.assertIn("1 more events not shown", out["more"])
        self.assertEqual(out["tokens"], {"cost": 12, "remaining": 976})
        (path, asked, headers), (_, made, _) = api.asked
        self.assertEqual((path, asked.pop("quote")), ("/v2/odds/standard", "true"))
        self.assertEqual(asked, made)  # what was priced is what was asked for
        self.assertEqual(made, {"region": "uk", "sports": "soccer", "bookmakers": "Paddy Power,ladbrokes"})
        self.assertEqual((headers["Authorization"], headers["Accept-encoding"]), (f"Bearer {KEY}", "gzip"))

    def test_quote_spends_nothing(self):
        api = self.use(Api(cost=9000))
        for tool, args in ((MatchedOddsTool, {"board": "bog", "sports": "horse_racing"}), (RawOddsTool, RAW), (EventOddsTool, {"event_id": "or_evt_1", "markets": "h2h"})):
            self.assertEqual(self.run_tool(tool, quote=True, **args), {"quote": {"cost": 9000, "remaining": 988}})
        self.assertEqual([q.get("quote") for _, q, _ in api.asked], ["true"] * 3)

    def test_a_call_above_the_limit_is_not_made(self):
        api = self.use(Api(cost=501))
        with self.assertRaisesRegex(ValueError, "priced at 501 tokens, above this tool's Token limit of 500"):
            self.run_tool(RawOddsTool, **RAW)
        with self.assertRaisesRegex(ValueError, "Token limit of 0,"):  # 0 is a limit, not "none set"
            self.run_tool(RawOddsTool, **RAW, max_tokens=0)
        self.assertEqual([q.get("quote") for _, q, _ in api.asked], ["true"] * 2)
        self.run_tool(RawOddsTool, **RAW, max_tokens=501)
        self.assertEqual(len(api.asked), 4)

    def test_every_field_reaches_the_api(self):
        api = self.use(Api(replies={"/v2/odds/event/or_evt_1": (200, EVENT)}))
        times = {"commence_from": "2027-01-02T12:00:00Z", "commence_to": "2027-01-02T18:00:00Z"}
        sent = {"commenceTimeFrom": "2027-01-02T12:00:00Z", "commenceTimeTo": "2027-01-02T18:00:00Z"}
        named = {"sports": "horse_racing", "bookmakers": "bet365", "exchanges": "smarkets", "markets": "h2h"}
        self.run_tool(MatchedOddsTool, board="each-way", **named, **times)
        self.assertEqual(api.asked[-1][:2], ("/v2/odds/each-way", {"region": "uk", **named, **sent}))
        named = {"sports": "soccer", "bookmakers": "bet365,smarkets", "markets": "h2h,h2h_lay"}
        self.run_tool(RawOddsTool, region="US, global", in_play="only", limit=7, cursor="abc", **named, **times)
        asked = {"region": "us,global", "inPlay": "only", "limit": "7", "cursor": "abc", **named, **sent}
        self.assertEqual(api.asked[-1][:2], ("/v2/odds/raw", asked))
        self.run_tool(EventOddsTool, event_id="or_evt_1", region="US", in_play="include", markets="h2h")
        self.assertEqual(api.asked[-1][:2], ("/v2/odds/event/or_evt_1", {"region": "us", "inPlay": "include"}))
        for limit, asked in ((None, "10"), (500, "100"), (-5, "1")):
            self.run_tool(RawOddsTool, **RAW, limit=limit)
            self.assertEqual(api.asked[-1][1]["limit"], asked)

    def test_a_required_field_left_out_asks_nothing(self):
        api = self.use(Api())
        for tool, args, field in (
            (MatchedOddsTool, {"board": "standard", "sports": " "}, "sports"),
            (RawOddsTool, {"markets": "h2h"}, "sports"),
            (RawOddsTool, {"sports": "soccer", "markets": ""}, "markets"),
            (EventOddsTool, {"markets": "h2h"}, "event_id"),
            (EventOddsTool, {"event_id": "or_evt_1"}, "markets"),
            (LookupTool, {"what": "events"}, "sport"),
            (LookupTool, {}, "what"),
            (MatchedOddsTool, {"sports": "soccer"}, "board"),
        ):
            with self.assertRaisesRegex(ValueError, f"^{field} is empty"):
                self.run_tool(tool, **args)
        with self.assertRaisesRegex(ValueError, "^what is one of sports, events, bookmakers and regions, not leagues"):
            self.run_tool(LookupTool, what="leagues")
        self.assertEqual(api.asked, [])

    def test_raw_odds_shows_every_event_once_and_buys_none_again(self):
        board = [raw_event(n, size=20_000) for n in range(5)]  # one fits in a reply

        def serve(query):
            if "eventIds" in query:
                return 200, {"meta": META, "data": [e for e in board if e["id"] in query["eventIds"].split(",")]}
            start = int(query.get("cursor", 0))
            following = str(start + 3) if start + 3 < len(board) else None
            return 200, {"meta": {**META, "total": len(board), "next_cursor": following}, "data": board[start : start + 3]}

        api = self.use(Api(cost=None, replies={"/v2/odds/raw": serve}))
        out = self.run_tool(RawOddsTool, limit=3, **RAW)
        seen, total = [e["id"] for e in out["events"]], out["total"]
        while cursor := out.get("next_cursor"):
            out = self.run_tool(RawOddsTool, limit=3, cursor=cursor, **RAW)
            seen += [e["id"] for e in out["events"]]
            self.assertLess(len(api.asked), 30, "the pages never end")
        self.assertEqual((seen, total), ([f"or_evt_{n}" for n in range(5)], 5))
        self.assertEqual(api.spent, 3 + 1 + 1 + 2 + 1)  # two pages bought whole, then what was left of each, one by one
        for asked, size, fitted, following in ((1, 20_000, 1, "1|"), (1, 9_000, 1, "2|"), (2, 9_000, 2, "2|"), (2, 20_000, 1, "1|")):
            board[:] = [raw_event(n, size=size) for n in range(5)]  # one more next time, if half the reply was free
            out = self.run_tool(RawOddsTool, limit=3, cursor=f"{asked}|{','.join(seen)}|", **RAW)
            self.assertEqual((len(out["events"]), out["next_cursor"][:2]), (fitted, following))
        board[:2] = [raw_event(0, size=9_000), raw_event(1, size=25_000)]
        out = self.run_tool(RawOddsTool, limit=3, cursor=f"2|{','.join(seen)}|", **RAW)
        self.assertEqual((len(out["events"]), out["next_cursor"][:2]), (1, "1|"))  # no more than fitted, though half was free

        board[:] = [raw_event(n, size=20_000) for n in range(5)]
        out = self.run_tool(RawOddsTool, limit=3, **RAW)
        del board[1]  # it starts, and leaves the board, before the next call
        out = self.run_tool(RawOddsTool, limit=3, cursor=out["next_cursor"], **RAW)
        self.assertEqual(out["events"], [])
        out = self.run_tool(RawOddsTool, limit=3, cursor=out["next_cursor"], **RAW)
        self.assertEqual([e["id"] for e in out["events"]], ["or_evt_2"])
        out = self.run_tool(RawOddsTool, limit=3, cursor="1|or_evt_1|", **RAW)
        self.assertEqual((out["events"], out["note"]), ([], "The events left over are no longer on the board."))

    def test_a_next_page_asks_for_no_more_ids_than_the_api_takes(self):
        api = self.use(Api())
        ids = [f"or_evt_{n}" for n in range(70)]
        out = self.run_tool(RawOddsTool, limit=100, cursor=f"60|{','.join(ids)}|abc", **RAW)
        self.assertEqual((api.asked[-1][1]["eventIds"].split(","), "cursor" in api.asked[-1][1]), (ids[:50], False))
        self.assertEqual(out["next_cursor"], f"4|{','.join(ids[50:])}|abc")
        self.run_tool(RawOddsTool, limit=5, cursor=f"0|{','.join(ids)}|abc", **RAW)  # a count a model made up
        self.assertEqual(api.asked[-1][1]["eventIds"], "or_evt_0")

    def test_nothing_found_says_why(self):
        self.use(Api(replies={path: (200, {"meta": META, "data": []}) for path in ("/v2/odds/raw", "/v2/odds/standard")}))
        self.assertIn("Market keys differ", self.run_tool(RawOddsTool, **RAW)["note"])
        self.assertIn("Market keys differ", self.run_tool(MatchedOddsTool, board="standard", sports="soccer")["note"])
        self.use(Api())
        out = self.run_tool(RawOddsTool, sports="soccer", markets="h2h,totals")
        self.assertIn("None of these events has: totals. Market keys differ", out["note"])
        self.assertNotIn("note", self.run_tool(RawOddsTool, **RAW))
        event = raw_event(0, books=[f"book_{n}" for n in range(400)])  # the one with the lay prices is cut from the reply
        event["bookmakers"][-1]["markets"] = [{"key": "h2h_lay", "outcomes": []}]
        self.use(Api(replies={"/v2/odds/raw": (200, {"meta": META, "data": [event]})}))
        self.assertNotIn("note", self.run_tool(RawOddsTool, sports="soccer", markets="h2h,h2h_lay"))

    def test_a_row_too_long_is_passed_over(self):
        rows = [board_event(0, size=40_000), board_event(1), board_event(2)]
        self.use(Api(replies={"/v2/odds/extra-place": (200, {"meta": META, "data": rows})}))
        out = self.run_tool(MatchedOddsTool, board="extra-place", sports="horse_racing")
        self.assertEqual([e["event_id"] for e in out["events"]], ["or_evt_1", "or_evt_2"])
        self.assertIn("1 more events not shown; to keep the reply short", out["more"])
        del rows[1:]  # with nothing shorter to show, it goes in whole
        out = self.run_tool(MatchedOddsTool, board="extra-place", sports="horse_racing")
        self.assertEqual(([e["event_id"] for e in out["events"]], "more" in out), (["or_evt_0"], False))
        books = [f"book_{n}" for n in range(400)]  # 40,000 characters of prices in one event
        self.use(Api(replies={"/v2/odds/raw": (200, {"meta": META, "data": [raw_event(0, books=books)]})}))
        (event,) = self.run_tool(RawOddsTool, **RAW)["events"]
        self.assertLess(len(json.dumps(event)), 31_000)
        self.assertIn(f"{400 - len(event['bookmakers'])} more bookmakers not shown", event["more"])

    def test_one_event_is_narrowed_by_key_or_name(self):
        self.use(Api(replies={"/v2/odds/event/or_evt_1": (200, EVENT)}))
        out = self.run_tool(EventOddsTool, event_id=" or_evt_1 ", bookmakers="Paddy Power", markets="h2h")
        self.assertEqual(([b["key"] for b in out["bookmakers"]], "note" in out), (["paddy_power"], False))
        out = self.run_tool(EventOddsTool, event_id="or_evt_1", markets="h2h")  # a venue without the market is left out
        self.assertEqual(([b["key"] for b in out["bookmakers"]], out["region"], "note" in out), (["paddy_power"], "uk", False))
        both = {"event_id": "or_evt_1", "region": "US", "markets": "h2h,over_under"}
        out = self.run_tool(EventOddsTool, **both, bookmakers="ladbrokes")
        self.assertEqual(([b["key"] for b in out["bookmakers"]], out["region"]), (["ladbrokes"], "us"))
        out = self.run_tool(EventOddsTool, **both, limit=1)
        self.assertEqual(([b["key"] for b in out["bookmakers"]], out["more"][:17]), (["paddy_power"], "1 more bookmakers"))
        out = self.run_tool(EventOddsTool, event_id="or_evt_1", bookmakers="ladbrokes", markets="h2h")
        self.assertEqual((out["bookmakers"], out["note"]), ([], "Pricing this event, but not these markets: ladbrokes."))
        out = self.run_tool(EventOddsTool, event_id="or_evt_1", bookmakers="paddy_power,wiliam_hill", markets="h2h,totals")
        self.assertEqual([b["key"] for b in out["bookmakers"]], ["paddy_power"])
        self.assertIn("Not pricing this event: wiliam_hill. Pricing it: ladbrokes, paddy_power.", out["note"])
        self.assertIn("Not among this event's markets: totals. Its markets: h2h, over_under.", out["note"])

    def test_lookup_finds_a_sport_and_costs_nothing(self):
        names = [
            ("Soccer", "soccer_premier_league", "Premier League", None, ["btts"]),
            ("Soccer", "soccer_england_premier_league", "England Premier League", "soccer_english_premier_league", ["totals"]),
            ("soccer", "soccer_english_premier_league", "English Premier League", "soccer_english_premier_league", ["h2h"]),
            ("Ice Hockey", "ice_hockey_nhl", "NHL", "ice_hockey_nhl", []),
            ("Table Tennis", "table_tennis_cup", "Cup", "table_tennis_cup", ["over_under_points"]),
            ("Tennis", "tennis_atp", "ATP", "tennis_atp", ["over_under_games"]),
        ]
        rows = [{"group": g, "key": k, "title": t, "competition_key": c, "markets": m} for g, k, t, c, m in names]
        english = {"key": "soccer_english_premier_league", "title": "English Premier League"}
        pages = {None: (rows[:2], "two"), "two": (rows[2:], None)}
        regions = {"regions": [{"code": "us", "name": "United States", "bookmakers": 9}]}

        def sports(query):
            data, following = pages[query.get("cursor")]
            return 200, {"meta": {"next_cursor": following}, "data": data}

        api = self.use(Api(replies={"/v2/sports": sports, "/v2/regions": (200, regions)}))
        self.assertEqual(self.run_tool(LookupTool, what="sports")["sports"], ["ice_hockey", "soccer", "table_tennis", "tennis"])
        out = self.run_tool(LookupTool, what="sports", sport="tennis")  # a whole sport, so not the table tennis too
        self.assertEqual(out, {"sports": [{"key": "tennis_atp", "title": "ATP"}], "matched_markets": ["over_under_games"]})
        self.assertEqual(self.run_tool(LookupTool, what="sports", sport="Table tennis")["matched_markets"], ["over_under_points"])
        out = self.run_tool(LookupTool, what="sports", sport="Soccer England")
        self.assertEqual(out, {"sports": [english], "matched_markets": ["h2h", "totals"]})
        self.assertNotIn("matched_markets", self.run_tool(LookupTool, what="sports", sport="nhl", region="US"))
        self.assertEqual(api.asked[-1][1], {"region": "us", "cursor": "two"})
        out = self.run_tool(LookupTool, what="sports", sport="premier")
        self.assertEqual(out["sports"], [english, {"key": "soccer_premier_league", "title": "Premier League", "shared": True}])
        self.assertIn("1 more not shown", self.run_tool(LookupTool, what="sports", sport="soccer", limit=1)["more"])
        self.assertEqual(self.run_tool(LookupTool, what="regions"), {"regions": [{"code": "us", "name": "United States"}]})
        self.assertEqual(len(self.run_tool(LookupTool, what="bookmakers", region="us")["bookmakers"]), 3)
        self.assertEqual(api.asked[-1][:2], ("/v2/bookmakers", {"region": "us"}))

    def test_lookup_walks_the_events_of_a_sport(self):
        events = [raw_event(n) for n in range(5)]
        pages = {None: "two", "two": None}

        def serve(query):
            at = query.get("cursor")
            return 200, {"meta": {"next_cursor": pages[at]}, "data": events[:-2] if at is None else events[-2:]}

        api = self.use(Api(replies={"/v2/events": serve}))
        out = self.run_tool(LookupTool, what="events", sport="tennis", region="US", limit=2)
        self.assertEqual(api.asked[-1][1], {"sport": "tennis", "region": "us"})
        seen = [e["id"] for e in out["events"]]
        del events[0]  # it starts, and leaves the list, before the next call
        while cursor := out.get("next_cursor"):
            out = self.run_tool(LookupTool, what="events", sport="tennis", limit=1, cursor=cursor)
            seen += [e["id"] for e in out["events"]]
            self.assertLess(len(api.asked), 30, "the pages never end")
        self.assertEqual(seen, [f"or_evt_{n}" for n in range(5)])
        events[:] = [raw_event(n, size=20_000) for n in range(4)]
        out = self.run_tool(LookupTool, what="events", sport="tennis")
        self.assertEqual([e["id"] for e in out["events"]], ["or_evt_0"])  # two of these are too long for a reply
        out = self.run_tool(LookupTool, what="events", sport="tennis", cursor=out["next_cursor"])
        self.assertEqual([e["id"] for e in out["events"]], ["or_evt_1"])

    def test_errors_say_what_to_do_and_never_carry_the_key(self):
        unknown = {"error": {"code": "unknown_bookmaker", "message": f"no such venue {KEY}", "valid": ["bet365", "ladbrokes"]}}
        empty = {"error": {"code": "insufficient_tokens", "message": "not enough"}}
        api = self.use(Api(replies={"/v2/odds/raw": (400, unknown)}))
        with self.assertRaisesRegex(ValueError, "unknown_bookmaker.*Accepted: bet365, ladbrokes") as caught:
            self.run_tool(RawOddsTool, **RAW, bookmakers="nope")
        self.assertNotIn(KEY, str(caught.exception))
        api.replies["/v2/odds/event/or_evt_1"] = (404, {"error": {"code": "unknown_event", "message": "No such event"}})
        with self.assertRaisesRegex(ValueError, "unknown_event.*looked for in uk: name the region"):
            self.run_tool(EventOddsTool, event_id="or_evt_1", markets="h2h")
        running = {"code": "unknown_event", "message": "Event 'or_evt_1' is in play: ask with inPlay=include."}
        api.replies["/v2/odds/event/or_evt_1"] = (404, {"error": running})
        with self.assertRaisesRegex(ValueError, "inPlay=include.$"):  # the region was right
            self.run_tool(EventOddsTool, event_id="or_evt_1", markets="h2h")
        api.replies["/v2/odds/raw"] = (402, empty)
        with self.assertRaisesRegex(ValueError, "insufficient_tokens: not enough"):
            self.run_tool(RawOddsTool, **RAW)
        with mock.patch.object(api, "open", side_effect=TimeoutError("timed out")):
            with self.assertRaisesRegex(ValueError, "may already have spent its tokens"):
                self.run_tool(RawOddsTool, **RAW)

    def test_the_key_is_checked_when_it_is_saved(self):
        api = self.use(Api())
        OddsRelayProvider().validate_credentials({"api_key": KEY})
        self.assertEqual([path for path, _, _ in api.asked], ["/v2/usage"])
        api.replies["/v2/usage"] = (401, {"error": {"code": "invalid_api_key", "message": "unknown key"}})
        with self.assertRaisesRegex(ToolProviderCredentialValidationError, "invalid_api_key"):
            OddsRelayProvider().validate_credentials({"api_key": KEY})


if __name__ == "__main__":
    unittest.main()
