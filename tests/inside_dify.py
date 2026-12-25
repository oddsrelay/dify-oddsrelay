"""The plugin inside Dify itself: its key form filled in and saved, then a workflow with each tool as a step.

.github/workflows/inside-dify.yml starts Dify Community Edition on the machine and runs this from the repo root, as
`python -m tests.inside_dify`. The plugin runs beside Dify, by remote debugging, on the stubbed replies of test_plugin.py: no
test needs a real API key. Screenshots go to screenshots/."""

import base64
import json
import os
import runpy
import secrets
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from unittest import mock

KEY = "test-key-123"  # not a real key
SHOTS = Path("screenshots")


def plugin():
    """`python -m main`, as Dify's guide starts a plugin, with an API behind it that knows its key."""
    # Imported here, not above: loading dify_plugin changes Python's sockets, and Playwright cannot work after that.
    from tests.test_plugin import META, Api, board, raw_event

    sports = [{"group": "Tennis", "key": "tennis_atp", "title": "ATP", "competition_key": "tennis_atp", "markets": ["h2h"]}]
    replies = {"/v2/sports": (200, {"meta": META, "data": sports}), **board([raw_event(n) for n in range(3)])}
    refused = 401, {"error": {"code": "invalid_api_key", "message": "API key not recognised."}}

    class Feed:
        def open(self, req, timeout=None):
            assert "/odds/" not in req.full_url or "sports=tennis" in req.full_url, req.full_url  # what the start form said
            ours = req.get_header("Authorization") == f"Bearer {KEY}"
            return Api(replies=replies if ours else {urllib.parse.urlsplit(req.full_url).path: refused}).open(req, timeout)

    with mock.patch("oddsrelay.urllib.request.build_opener", return_value=Feed()):
        runpy.run_module("main", run_name="__main__")


def until(what, seconds, ask):
    """The first answer that isn't empty. A failure counts as empty: Dify may still be starting."""
    end, last = time.time() + seconds, "nothing"
    while time.time() < end:
        try:
            if last := ask():
                return last
        except Exception as err:
            last = err
        time.sleep(2)
    sys.exit(f"waited {seconds} seconds for {what}: {last}")


def step(name, tool, provider, **inputs):
    """One tool as a workflow node. `sports` takes its value from the start form."""
    label = tool["label"]["en_US"]
    data = {
        "type": "tool",
        "title": label,
        "tool_name": tool["name"],
        "tool_label": label,
        "provider_id": provider["name"],
        "provider_name": provider["name"],
        "provider_type": "builtin",
        "plugin_unique_identifier": provider["plugin_unique_identifier"],
        "tool_configurations": {},
        "tool_node_version": "2",
        "tool_parameters": {key: {"type": "mixed" if key == "sports" else "constant", "value": value} for key, value in inputs.items()},
    }
    return {"id": name, "type": "custom", "data": data}


def graph(nodes):
    """The nodes in one line, each joined to the next."""
    for n, node in enumerate(nodes):
        node["position"] = {"x": 80 + 300 * n, "y": 280}
    ids = [node["id"] for node in nodes]
    edges = [
        {"id": f"{a}-{b}", "type": "custom", "source": a, "target": b, "sourceHandle": "source", "targetHandle": "target"}
        for a, b in zip(ids, ids[1:], strict=False)
    ]
    return {"nodes": nodes, "edges": edges, "viewport": {"x": 40, "y": 60, "zoom": 0.7}}


def main():
    from playwright.sync_api import sync_playwright

    SHOTS.mkdir(exist_ok=True)
    bad = []

    def check(what, good, seen=None):
        print("ok " if good else "BAD", what, "" if good else str(seen)[:600], flush=True)
        if not good:
            bad.append(what)

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        context = browser.new_context(base_url="http://localhost", locale="en-US", viewport={"width": 1440, "height": 900})
        page = context.new_page()

        def call(method, path, **body):
            token = next((c["value"] for c in context.cookies() if c["name"].endswith("csrf_token")), "")
            res = context.request.fetch(
                f"/console/api{path}", method=method, headers={"X-CSRF-Token": token}, data=body or None, timeout=120_000
            )
            if not res.ok:
                raise RuntimeError(f"{method} {path}: {res.status} {res.text()[:600]}")
            return res

        def shot(name):
            page.wait_for_timeout(1500)
            page.screenshot(path=SHOTS / f"{name}.png")

        until("Dify to answer", 600, lambda: call("GET", "/setup"))
        # An account on this machine only, gone with it.
        email, password = "tester@example.com", f"{secrets.token_urlsafe(16)}a1"
        call("POST", "/setup", name="Tester", language="en-US", email=email, password=password)
        call("POST", "/login", email=email, password=base64.b64encode(password.encode()).decode(), remember_me=True)

        debug = until("its plugin service", 180, lambda: call("GET", "/workspaces/current/plugin/debugging-key").json())
        remote = {"INSTALL_METHOD": "remote", "REMOTE_INSTALL_URL": f"{debug['host']}:{debug['port']}", "REMOTE_INSTALL_KEY": debug["key"]}
        ours = subprocess.Popen([sys.executable, "-m", "tests.inside_dify", "plugin"], env={**os.environ, **remote})
        try:

            def listed():
                every = call("GET", "/workspaces/current/tool-providers?type=builtin").json()
                return next((each for each in every if each["name"].endswith("/oddsrelay/oddsrelay")), None)

            provider = until("the plugin to appear", 120, listed)
            tools = {tool["name"]: tool for tool in call("GET", f"/workspaces/current/tool-provider/builtin/{provider['name']}/tools").json()}
            check("the provider and its three tools appear", set(tools) == {"lookup", "raw_odds", "matched_odds"}, list(tools))

            def panel():
                """Our plugin's own panel, on a fresh page."""
                page.goto("/integrations/tools/built-in")
                page.get_by_role("button", name="OddsRelay").first.click()

            panel()
            page.get_by_role("button", name="API Key Authorization Configuration").click()
            form = page.get_by_role("dialog", name="API Key Authorization Configuration")
            form.get_by_label("Token limit").wait_for()
            shot("1-key-form")

            def save(key, limit):
                """Fill in the form and press Save, as a person would. Gives Dify's answer."""
                form.get_by_label("OddsRelay API key").fill(key)
                form.get_by_label("Token limit").fill(limit)
                with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/add"), timeout=60_000) as answer:
                    form.get_by_role("button", name="Save", exact=True).click()
                return answer.value.ok, answer.value.text()

            ok, text = save("not-the-key", "500")
            check("a wrong key is refused, in the API's words", not ok and "API key not recognised" in text, text)
            ok, text = save(KEY, "lots")
            check("a token limit that is no number is refused", not ok and "Token limit is a whole number" in text and KEY not in text, text)
            ok, text = save(KEY, "40")
            check("the right pair is saved", ok, text)
            panel()
            page.get_by_text("Matched odds", exact=True).wait_for()
            shot("2-saved")
            held = call("GET", f"/workspaces/current/tool-provider/builtin/{provider['name']}/credential/info").text()
            check("Dify holds the pair and shows the key to nobody again", '"40"' in held and KEY not in held, held.replace(KEY, "THE KEY"))

            sport = {"type": "text-input", "variable": "sport", "label": "Sport", "required": True, "max_length": 48, "options": []}
            outputs = [{"variable": name, "value_selector": [name, "json"], "value_type": "array[object]"} for name in tools]
            typed = "{{#start.sport#}}"
            nodes = [
                {"id": "start", "type": "custom", "data": {"type": "start", "title": "Start", "variables": [sport]}},
                step("lookup", tools["lookup"], provider, what="sports"),
                step("raw_odds", tools["raw_odds"], provider, sports=typed, markets="h2h", limit=2),
                step("matched_odds", tools["matched_odds"], provider, sports=typed, board="standard"),
                {"id": "end", "type": "custom", "data": {"type": "end", "title": "End", "outputs": outputs}},
            ]
            app = call("POST", "/apps", name="Odds", mode="workflow", icon_type="emoji", icon="🎾", icon_background="#FFEAD5").json()["id"]
            call("POST", f"/apps/{app}/workflows/draft", graph=graph(nodes), features={}, conversation_variables=[])
            run = call("POST", f"/apps/{app}/workflows/draft/run", inputs={"sport": "tennis"}, files=[]).text()
            events = [json.loads(line[6:]) for line in run.splitlines() if line.startswith("data: {")]
            done = {event["data"]["node_id"]: event["data"] for event in events if event["event"] == "node_finished"}
            for name in tools:
                node = done.get(name, {})
                check(f"{name} runs as a step", node.get("status") == "succeeded", node.get("error") or run[-600:])
            end = next((event["data"] for event in events if event["event"] == "workflow_finished"), {})
            out = {name: (rows or [{}])[0] for name, rows in (end.get("outputs") or {}).items()}
            check("lookup gives the sports", out.get("lookup", {}).get("sports") == ["tennis"], out)
            for name, key, count in (("raw_odds", "id", 2), ("matched_odds", "event_id", 3)):
                reply = out.get(name, {})
                good = [row[key] for row in reply.get("events", [])] == [f"or_evt_{n}" for n in range(count)]
                check(f"{name} gives the events asked for and what they cost", good and reply["tokens"]["cost"], reply)
            check("the key is in no reply", KEY not in run, "the key came back")
            page.goto(f"/app/{app}/workflow")
            page.get_by_text("Matched odds").first.wait_for()
            shot("3-workflow")
        except Exception:
            shot("0-where-it-stopped")
            print(page.url, page.locator("body").inner_text()[:3000], sep="\n")
            raise
        finally:
            ours.terminate()
            browser.close()
    print(f"{len(bad)} bad")
    sys.exit(bool(bad))


if __name__ == "__main__":
    plugin() if sys.argv[1:] == ["plugin"] else main()
