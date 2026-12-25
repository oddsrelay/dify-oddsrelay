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
from dify_plugin.core.entities.plugin.setup import PluginConfiguration
from dify_plugin.entities.tool import ToolProviderConfiguration
from dify_plugin.errors.tool import ToolProviderCredentialValidationError

from provider.oddsrelay import OddsRelayProvider
from tools.lookup import LookupTool
from tools.matched_odds import MatchedOddsTool
from tools.raw_odds import RawOddsTool
from tools.shared import DEFAULT_TOKEN_LIMIT, REPLY_BUDGET

ROOT = Path(__file__).parent.parent
KEY = "test-key-123"  # not a real key


def raw_event(n, size=0, books=("paddy_power",)):
    """An event as raw odds serve it, `size` characters longer than it needs to be."""
    markets = [{"key": "h2h", "outcomes": [{"name": "Home", "price": 2.5, "side": "home"}]}]
    return {
        "id": f"or_evt_{n}",
        "sport_key": "soccer_fa_cup",
        "commence_time": f"2027-01-01T15:{n:02}:00Z",
        "home_team": "A" + "x" * size,
        "away_team": "B",
        "bookmakers": [{"key": key, "title": key.replace("_", " ").title(), "markets": markets} for key in books],
    }


def board_event(n, size=0):
    """An event as a matched board serves it."""
    home = "A" + "x" * size
    return {"event_id": f"or_evt_{n}", "commence_time": f"2027-01-01T15:{n:02}:00Z", "home_team": home, "away_team": "B", "markets": []}


CHOICES = {  # what the API takes
    ("matched_odds", "board"): ["standard", "2up", "dutching", "each-way", "extra-place", "bog"],
    ("raw_odds", "in_play"): ["exclude", "include", "only"],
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
            status, body = 200, {"cost": cost, "remaining": 988, "rate_card": "x"}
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


def board(events):
    """The raw route over these events: by the ids named, or a page at a time."""

    def serve(query):
        if "eventIds" in query:
            ids = query["eventIds"].split(",")
            return 200, {"meta": META, "data": [e for e in events if {e["id"], *e.get("previous_ids", [])} & set(ids)]}
        start, end = int(query.get("cursor", 0)), int(query.get("cursor", 0)) + int(query["limit"])
        following = str(end) if end < len(events) else None
        return 200, {"meta": {**META, "total": len(events), "next_cursor": following}, "data": events[start:end]}

    return {"/v2/odds/raw": serve}


RAW = {"sports": "tennis", "markets": "h2h"}


class PluginTest(unittest.TestCase):
    def use(self, api):
        patch = mock.patch("oddsrelay.urllib.request.build_opener", return_value=api)
        patch.start()
        self.addCleanup(patch.stop)
        return api

    def run_tool(self, tool, token_limit=None, **parameters):
        credentials = {"api_key": KEY, **({} if token_limit is None else {"token_limit": token_limit})}
        (message,) = tool.from_credentials(credentials).invoke(parameters)
        return message.message.json_object

    def walk(self, tool, noun, key, **parameters):
        """Every row, following next_cursor to the end."""
        out, seen = self.run_tool(tool, **parameters), []
        for _ in range(120):
            self.assertLess(len(json.dumps(out[noun])), REPLY_BUDGET * 1.1)
            seen += [row[key] for row in out[noun]]
            if "next_cursor" not in out:
                return seen
            out = self.run_tool(tool, cursor=out["next_cursor"], **parameters)
        self.fail("the pages never end")

    def test_forms_match_the_code(self):
        PluginConfiguration(**yaml.safe_load((ROOT / "manifest.yaml").read_text()))
        provider = ToolProviderConfiguration(**yaml.safe_load((ROOT / "provider/oddsrelay.yaml").read_text()))
        self.assertEqual([t.identity.name for t in provider.tools], ["matched_odds", "raw_odds", "lookup"])
        # The person sets the token limit, beside the key. Whatever a tool takes, a model may fill in.
        self.assertEqual({c.name: c.default for c in provider.credentials_schema}, {"api_key": None, "token_limit": str(DEFAULT_TOKEN_LIMIT)})
        shared = (ROOT / "tools/shared.py").read_text()
        for form in provider.tools:
            code = (ROOT / form.extra.python.source).read_text() + shared
            used = set(re.findall(r'(?:p\.get\(|p\[|need\(p, )"(\w+)"', code))
            self.assertLessEqual({p.name for p in form.parameters}, used, "on the form, but the code never reads it")
            self.assertEqual({p.form.value for p in form.parameters}, {"llm"})
        choices = {(t.identity.name, p.name): [o.value for o in p.options or []] for t in provider.tools for p in t.parameters}
        self.assertEqual({field: values for field, values in choices.items() if values}, CHOICES)

    def test_a_call_is_priced_first_then_made(self):
        api = self.use(Api())
        out = self.run_tool(MatchedOddsTool, board="standard", sports="soccer", bookmakers="Paddy Power, ladbrokes ,", limit=2)
        self.assertEqual(([e["event_id"] for e in out["events"]], out["board"]), (["or_evt_0", "or_evt_1"], "standard"))
        self.assertIn("1 more events not shown", out["more"])
        self.assertEqual(out["tokens"], {"cost": 12, "remaining": 976})
        (path, asked, headers), (_, made, _) = api.asked
        self.assertEqual((path, asked.pop("quote")), ("/v2/odds/standard", "true"))
        self.assertEqual(asked, made)  # what was priced is what was asked for
        self.assertEqual(made, {"region": "uk", "sports": "soccer", "bookmakers": "Paddy Power,ladbrokes"})
        self.assertEqual((headers["Authorization"], headers["Accept-encoding"]), (f"Bearer {KEY}", "gzip"))

    def test_price_only_spends_nothing(self):
        api = self.use(Api(cost=9000))
        for tool, args in ((MatchedOddsTool, {"board": "bog", "sports": "horse_racing"}), (RawOddsTool, RAW)):
            self.assertEqual(self.run_tool(tool, quote=True, **args), {"quote": {"cost": 9000, "remaining": 988}})
        self.assertEqual([q.get("quote") for _, q, _ in api.asked], ["true"] * 2)

    def test_a_call_above_the_limit_is_not_made(self):
        api = self.use(Api(cost=501))
        with self.assertRaisesRegex(ValueError, "priced at 501 tokens, above the Token limit of 500"):
            self.run_tool(RawOddsTool, **RAW)
        with self.assertRaisesRegex(ValueError, "Token limit of 500"):  # a limit a model makes up is not read
            self.run_tool(RawOddsTool, **RAW, max_tokens=9000, token_limit_override=9000)
        with self.assertRaisesRegex(ValueError, "Token limit of 0,"):  # 0 is a limit, not "none set"
            self.run_tool(RawOddsTool, token_limit="0", **RAW)
        self.assertEqual([q.get("quote") for _, q, _ in api.asked], ["true"] * 3)
        with self.assertRaisesRegex(ValueError, "Token limit is a whole number, such as 500"):
            self.run_tool(RawOddsTool, token_limit="lots", **RAW)
        self.run_tool(RawOddsTool, token_limit="501", **RAW)
        self.assertEqual((len(api.asked), api.spent), (5, 501))

    def test_every_field_reaches_the_api(self):
        api = self.use(Api())
        times = {"commence_from": "2027-01-02T12:00:00Z", "commence_to": "2027-01-02"}
        sent = {"commenceTimeFrom": "2027-01-02T12:00:00Z", "commenceTimeTo": "2027-01-02T23:59:59Z"}
        named = {"sports": "horse_racing", "bookmakers": "bet365", "exchanges": "smarkets", "markets": "h2h"}
        self.run_tool(MatchedOddsTool, board="each-way", **named, **times)
        self.assertEqual(api.asked[-1][:2], ("/v2/odds/each-way", {"region": "uk", **named, **sent}))
        named = {"sports": "soccer", "bookmakers": "bet365,smarkets", "markets": "h2h,h2h_lay"}
        self.run_tool(RawOddsTool, region="US, global", in_play="only", limit=1, cursor="0:|abc", **named, **times)
        asked = {"region": "us,global", "inPlay": "only", "limit": "1", "cursor": "abc", **named, **sent}
        self.assertEqual(api.asked[-1][:2], ("/v2/odds/raw", asked))
        # By id: no sport and no time, which would raise the price, and an event that has started is wanted too.
        self.run_tool(RawOddsTool, event_ids="or_evt_1", in_play="exclude", **named, **times)
        asked = {"region": None, "inPlay": "include", "limit": "1", "eventIds": "or_evt_1", **named, "sports": None}
        self.assertEqual(api.asked[-1][:2], ("/v2/odds/raw", {k: v for k, v in asked.items() if v}))
        self.run_tool(LookupTool, what="events", sport="tennis", **times)
        self.assertEqual(api.asked[-1][:2], ("/v2/events", {"sport": "tennis", **sent}))
        for limit, quoted in ((None, "10"), (500, "100"), (-5, "1")):
            self.run_tool(RawOddsTool, **RAW, limit=limit, quote=True)
            self.assertEqual(api.asked[-1][1]["limit"], quoted)

    def test_a_field_that_makes_no_sense_asks_nothing(self):
        api = self.use(Api())
        for tool, args, says in (
            (MatchedOddsTool, {"board": "standard", "sports": " "}, "^sports is empty"),
            (MatchedOddsTool, {"sports": "soccer"}, "^board is empty"),
            (MatchedOddsTool, {"board": "standard,2up", "sports": "soccer"}, "^board takes one board a call"),
            (MatchedOddsTool, {"board": "bog", "sports": "soccer", "limit": "all"}, "^limit is a number from 1 to 100, not all"),
            (RawOddsTool, {"markets": "h2h"}, "^sports is empty: .* or fill in event_ids"),
            (RawOddsTool, {"sports": "soccer", "markets": ""}, "^markets is empty"),
            (LookupTool, {"what": "events"}, "^sport is empty"),
            (LookupTool, {}, "^what is empty"),
            (LookupTool, {"what": "leagues"}, "^what is one of sports, events, bookmakers and regions, not leagues"),
            # A place a model made up or copied badly would hide events, so it is refused.
            (RawOddsTool, {**RAW, "cursor": "null"}, "^cursor not recognised"),
            (RawOddsTool, {**RAW, "cursor": "3:or_evt_1,or_evt_3|abc"}, "^cursor not recognised"),
            (MatchedOddsTool, {"board": "bog", "sports": "soccer", "cursor": "None"}, "^cursor not recognised"),
            (LookupTool, {"what": "events", "sport": "tennis", "cursor": "None"}, "^cursor not recognised"),
        ):
            with self.assertRaisesRegex(ValueError, says):
                self.run_tool(tool, **args)
        self.assertEqual(api.asked, [])

    def test_raw_odds_shows_every_event_once_and_buys_few_twice(self):
        for size, count, extra in ((0, 100, 0), (900, 100, 6), (9_000, 12, 6), (20_000, 7, 14), (40_000, 4, 6)):
            events = [raw_event(n, size=size) for n in range(count)]
            if size == 40_000:  # each longer than a whole reply, in its bookmakers
                events = [raw_event(n, books=[f"book_{b}" for b in range(400)]) for n in range(count)]
            api = self.use(Api(cost=None, replies=board(events)))
            for limit in (100, 10, 1):
                api.spent = 0
                seen = self.walk(RawOddsTool, "events", "id", limit=limit, **RAW)
                self.assertEqual(sorted(seen), sorted(e["id"] for e in events), (size, limit))
                self.assertLessEqual(api.spent, count + extra, (size, limit))
            # One long event among short ones: what it pushes out of a reply is bought again, and no more than that.
            mixed = [raw_event(n, size=22_000 if n % 9 == 4 else 0) for n in range(90)]
            api.replies, api.spent = board(mixed), 0
            self.assertEqual(len(set(self.walk(RawOddsTool, "events", "id", limit=100, event_ids=",".join(e["id"] for e in mixed), markets="h2h"))), 90)
            self.assertLessEqual(api.spent, 90 * 2)
            api.replies = board(events)
            ids = ",".join(e["id"] for e in events)
            self.assertEqual(sorted(self.walk(RawOddsTool, "events", "id", limit=100, event_ids=ids, markets="h2h")), sorted(ids.split(",")))

    def test_raw_odds_stays_under_the_limit_page_by_page(self):
        api = self.use(Api(cost=None, replies=board([raw_event(n) for n in range(10)])))
        out = self.run_tool(RawOddsTool, token_limit="10", **RAW)  # priced at 10: no token to spare for rounding up
        self.assertEqual((len(out["events"]), out["next_cursor"], api.spent), (1, "0:|1", 1))
        out = self.run_tool(RawOddsTool, token_limit="13", **RAW)  # 1, 2, 4 and 3 events
        self.assertEqual((len(out["events"]), "next_cursor" in out), (10, False))

    def test_an_event_that_is_gone_is_named_and_a_merged_one_is_shown(self):
        merged = {**raw_event(5), "previous_ids": ["or_evt_4"]}
        self.use(Api(replies=board([raw_event(1), merged])))
        out = self.run_tool(RawOddsTool, event_ids="or_evt_1, or_evt_4, or_evt_9", markets="h2h")
        self.assertEqual([e["id"] for e in out["events"]], ["or_evt_1", "or_evt_5"])
        self.assertEqual(out["note"], "Not on the board now, or without these markets and bookmakers: or_evt_9.")
        out = self.run_tool(RawOddsTool, event_ids="or_evt_9", markets="h2h")
        self.assertEqual((out["events"], out["note"]), ([], "Not on the board now, or without these markets and bookmakers: or_evt_9."))
        ids = [f"or_evt_{n}" for n in range(70)]
        api = self.use(Api(replies=board([])))
        out = self.run_tool(RawOddsTool, event_ids=",".join(ids), markets="h2h", limit=100)
        self.assertEqual(max(len(q["eventIds"].split(",")) for _, q, _ in api.asked), 50)  # as many as the API takes
        self.assertEqual(out["next_cursor"], f"20:{','.join(ids[50:])}|")

    def test_nothing_found_says_why(self):
        self.use(Api(replies={path: (200, {"meta": META, "data": []}) for path in ("/v2/odds/raw", "/v2/odds/standard", "/v2/events")}))
        self.assertIn("Market keys differ", self.run_tool(RawOddsTool, **RAW)["note"])
        self.assertIn("filters and times", self.run_tool(MatchedOddsTool, board="standard", sports="soccer")["note"])
        self.assertIn("No events of tennis", self.run_tool(LookupTool, what="events", sport="tennis")["note"])
        self.use(Api())
        out = self.run_tool(RawOddsTool, sports="soccer", markets="h2h,totals")
        self.assertIn("None of these events has: totals. Market keys differ", out["note"])
        self.assertNotIn("note", self.run_tool(RawOddsTool, **RAW))
        event = raw_event(0, books=[f"book_{n}" for n in range(400)])  # the one with the lay prices is cut from the reply
        event["bookmakers"][-1]["markets"] = [{"key": "h2h_lay", "outcomes": []}]
        self.use(Api(replies={"/v2/odds/raw": (200, {"meta": META, "data": [event]})}))
        self.assertNotIn("note", self.run_tool(RawOddsTool, sports="soccer", markets="h2h,h2h_lay"))

    def test_matched_odds_reaches_every_event_of_a_board(self):
        rows = [board_event(n, size=9_000) for n in range(7)]
        rows[2]["commence_time"] = rows[3]["commence_time"] = rows[1]["commence_time"]  # several start together
        prices = [{"key": f"m{n}", "outcomes": [{"name": "x" * 300, "back": [{"price": 2.5}] * 4}] * 5} for n in range(40)]
        rows[4]["markets"] = prices  # one race longer than a whole reply
        self.use(Api(replies={"/v2/odds/extra-place": (200, {"meta": META, "data": rows[::-1]})}))
        args = {"board": "extra-place", "sports": "horse_racing"}
        self.assertEqual(self.walk(MatchedOddsTool, "events", "event_id", **args), [f"or_evt_{n}" for n in range(7)])
        out = self.run_tool(MatchedOddsTool, **args)
        self.assertEqual(([e["event_id"] for e in out["events"]], out["total"]), (["or_evt_0", "or_evt_1", "or_evt_2"], 7))
        self.assertIn("4 more events not shown. next_cursor goes on from here: it reads the board again, at its full price", out["more"])
        (long, *_) = self.run_tool(MatchedOddsTool, **args, cursor=f"{rows[3]['commence_time']}|or_evt_3", limit=1)["events"]
        self.assertIn(f"{40 - len(long['markets'])} more markets not shown", long["more"])

    def test_lookup_finds_a_sport_and_costs_nothing(self):
        names = [
            ("Soccer", "soccer_premier_league", "Premier League", None, ["btts"]),
            ("Soccer", "soccer_england_premier_league", "England Premier League", "soccer_english_premier_league", ["totals"]),
            ("soccer", "soccer_english_premier_league", "English Premier League", "soccer_english_premier_league", ["h2h"]),
            ("Soccer", "soccer_serie_a", "Serie A", "soccer_italian_serie_a", []),
            ("Soccer", "soccer_italian_serie_a", "Italian Serie A", "soccer_italian_serie_a", []),
            ("American Football", "american_football_nfl", "NFL", "american_football_nfl", []),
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

        def find(words, **more):
            return self.run_tool(LookupTool, what="sports", sport=words, **more)

        whole = ["american_football", "ice_hockey", "soccer", "table_tennis", "tennis"]
        self.assertEqual(find("")["sports"], whole)
        self.assertEqual(find("tennis,"), {"sport": "tennis", "competitions": [{"key": "tennis_atp", "title": "ATP"}], "matched_markets": ["over_under_games"]})
        self.assertEqual(find("Table tennis")["matched_markets"], ["over_under_points"])
        self.assertEqual({find("football")["sport"], *(row["key"][:6] for row in find("football")["competitions"])}, {"soccer"})
        self.assertEqual(find("Soccer England"), {"competitions": [english], "matched_markets": ["h2h", "totals"]})
        self.assertEqual([row["key"] for row in find("serie a")["competitions"]], ["soccer_italian_serie_a"])
        self.assertIn("No competition's name has all these words", find("quidditch")["note"])
        self.assertNotIn("matched_markets", find("nhl", region="US"))
        self.assertEqual(api.asked[-1][1], {"region": "us", "cursor": "two"})
        shared = {"key": "soccer_premier_league", "title": "Premier League", "shared": True}
        self.assertEqual(find("premier league")["competitions"], [english, shared])
        self.assertIn("2 more not shown", find("soccer", limit=1)["more"])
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
        self.assertEqual(self.walk(LookupTool, "events", "id", what="events", sport="tennis"), [f"or_evt_{n}" for n in range(4)])

    def test_errors_say_what_to_do_and_never_carry_the_key(self):
        unknown = {"error": {"code": "unknown_bookmaker", "message": f"no such venue {KEY}", "valid": ["bet365", "ladbrokes"]}}
        api = self.use(Api(replies={"/v2/odds/raw": (400, unknown)}))
        api.cost = 0
        api.replies["/v2/odds/raw"] = (400, unknown)
        with mock.patch.object(api, "open", side_effect=api.open) as opened:
            with self.assertRaisesRegex(ValueError, "unknown_bookmaker.*Accepted: bet365, ladbrokes") as caught:
                self.run_tool(RawOddsTool, **RAW, bookmakers="nope")
            self.assertEqual(opened.call_count, 2)
        self.assertNotIn(KEY, str(caught.exception))
        api.replies["/v2/odds/raw"] = (402, {"error": {"code": "insufficient_tokens", "message": "not enough"}})
        with self.assertRaisesRegex(ValueError, "insufficient_tokens: not enough"):
            self.run_tool(RawOddsTool, **RAW)
        with mock.patch.object(api, "open", side_effect=TimeoutError("timed out")):
            with self.assertRaisesRegex(ValueError, "may already have spent its tokens"):
                self.run_tool(RawOddsTool, **RAW)

    def test_the_key_and_the_limit_are_checked_when_they_are_saved(self):
        api = self.use(Api())
        OddsRelayProvider().validate_credentials({"api_key": KEY})
        OddsRelayProvider().validate_credentials({"api_key": KEY, "token_limit": "2000"})
        self.assertEqual([path for path, _, _ in api.asked], ["/v2/usage"] * 2)
        with self.assertRaisesRegex(ToolProviderCredentialValidationError, "Token limit is a whole number, such as 500") as caught:
            OddsRelayProvider().validate_credentials({"api_key": KEY, "token_limit": KEY})  # pasted into the wrong box
        self.assertNotIn(KEY, str(caught.exception))
        api.replies["/v2/usage"] = (401, {"error": {"code": "invalid_api_key", "message": "unknown key"}})
        with self.assertRaisesRegex(ToolProviderCredentialValidationError, "invalid_api_key"):
            OddsRelayProvider().validate_credentials({"api_key": KEY})


if __name__ == "__main__":
    unittest.main()
