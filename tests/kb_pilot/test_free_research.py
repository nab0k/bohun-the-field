"""KB_RESEARCH=free: research from free search and a free model, never from paid Gemini (HTTP 402 on 23.11.2026)."""
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from collectors.kb_pilot import free_research, pilot
from collectors.kb_pilot.free import FreeModel
from collectors.kb_pilot.free_research import FreeSearch, exa, tavily
from collectors.kb_pilot.gemini import Gemini, Ledger
from tests.kb_pilot.test_pilot import (DOCTRINE, ITEMS, RESEARCH, SHORT, FakeCursor, Scripted, fake_pages, one_group,
                                       openai_reply)


def paid_402(url, headers, body):
    raise urllib.error.HTTPError(url, 402, "Your prepayment credits are depleted.", {}, None)


SOURCES = [{"uri": "https://www.defense.gov/award", "title": "award", "text": "Multiyear award for PAC-3 MSE."}]


class SearchTest(unittest.TestCase):
    def test_exa_then_tavily_and_cap(self):
        calls = []

        def exa_down(q):
            calls.append("exa"); raise urllib.error.HTTPError("u", 429, "busy", {}, None)

        def tav(q):
            calls.append("tavily"); return SOURCES
        s = FreeSearch([("exa", exa_down), ("tavily", tav)], cap=1)
        self.assertEqual(s("PAC-3"), SOURCES)
        self.assertEqual(s("again"), [])                       # cap reached: no call, no error
        self.assertEqual(calls, ["exa", "tavily"])
        self.assertEqual(s.stats["errors"], {"exa_http_429": 1})
        self.assertEqual(s.stats["skipped_cap"], 1)

    def test_no_keys_means_no_search(self):
        s = FreeSearch.from_env(env={})
        self.assertEqual(s("x"), [])

    def test_provider_shapes(self):
        seen = []

        def t(url, headers, body):
            seen.append((url, sorted(headers), body))
            if "exa" in url:
                return {"results": [{"url": "https://a", "title": "A", "text": "t" * 5000}, {"title": "no url"}]}
            return {"results": [{"url": "https://b", "title": "B", "content": "c"}]}
        self.assertEqual(exa("k", "q", t), [{"uri": "https://a", "title": "A", "text": "t" * 1200}])
        self.assertEqual(tavily("k", "q", t), [{"uri": "https://b", "title": "B", "text": "c"}])
        self.assertEqual(seen[0][1], ["x-api-key"])
        self.assertEqual(seen[1][1], ["Authorization"])


class NoPaidTest(unittest.TestCase):
    def test_unanswered_request_fails_alone_when_paid_is_off(self):
        def busy(url, headers, body):
            raise urllib.error.HTTPError(url, 429, "busy", {}, None)
        gem = Gemini("k", Ledger(), paid_402)
        cheap = FreeModel(gem, account="a", token="t", transport=busy, paid=False)
        out = cheap.many([cheap.request("s", {}, {"type": "object"}, step="writer")])
        self.assertEqual(out[0][0], "error")
        self.assertEqual(cheap.stats["fallback"]["paid_off"], 1)
        self.assertEqual(gem.ledger.calls, 0)


class FreeRouteTest(unittest.TestCase):
    def run_free(self, sources):
        gem = Gemini("k", Ledger(), paid_402)                          # any paid call would stop the run
        free_t = Scripted([openai_reply(one_group()), openai_reply(RESEARCH), openai_reply(SHORT)])
        cheap = FreeModel(gem, account="a", token="t", transport=free_t, paid=False)
        searcher = FreeSearch([("exa", lambda q: sources)], cap=5)
        with tempfile.TemporaryDirectory() as d:
            result = pilot.run(FakeCursor(), gem, ITEMS, {}, DOCTRINE, Path(d), fetcher=fake_pages, cheap=cheap,
                               searcher=searcher)
        return result, free_t, gem

    def test_free_route_reaches_candidate_without_paid_calls(self):
        result, free_t, gem = self.run_free(SOURCES)
        self.assertIsNone(result.get("stop"))
        ev = result["events"][0]
        self.assertEqual(ev["outcome"], "CANDIDATE", ev.get("reasons"))
        self.assertEqual(gem.ledger.calls, 0)
        self.assertEqual(result["research_mode"], "free")
        self.assertEqual(result["free_search"]["by_provider"], {"exa": 1})
        packet = json.loads(free_t.bodies[1]["messages"][1]["content"].split("\n\n", 1)[1])
        self.assertEqual(packet["web_sources"][0]["url"], "https://www.defense.gov/award")
        self.assertIn("do not answer from memory", free_t.bodies[1]["messages"][0]["content"])
        statuses = {f["id"]: f["status"] for f in ev["facts"]}
        self.assertEqual(statuses["T4"], "source_unreachable")       # the code still checks every cited page

    def test_search_failure_does_not_stop_the_run(self):
        result, _, gem = self.run_free([])
        self.assertIsNone(result.get("stop"))
        self.assertEqual(gem.ledger.calls, 0)
        self.assertEqual(free_research.info([], False)["search_queries"], 0)


if __name__ == "__main__":
    unittest.main()


class HardeningTest(unittest.TestCase):
    """05.12.2026: Exa ValueError 20/20 per run, Mistral 402 on every request, a green step with 63 of 63 errors."""

    KEY = "exa_" + "a1b2c3d4" * 4

    def test_key_line_takes_the_key_out_of_notes(self):
        self.assertEqual(free_research.key_line("EXA key\n%s\nfree plan, 1000 searches a month" % self.KEY), self.KEY)
        self.assertEqual(free_research.key_line("  %s \n" % self.KEY), self.KEY)
        self.assertEqual(free_research.key_line("short-key"), "short-key")    # one clean line stays as it is
        self.assertEqual(free_research.key_line("two notes\nno key here"), "")  # no request that can only fail
        self.assertEqual(free_research.key_line(""), "")

    def test_exa_header_carries_only_the_key(self):
        seen = []

        def t(url, headers, body):
            seen.append(headers)
            return {"results": [{"url": "https://a", "title": "A", "text": "t"}]}
        s = FreeSearch.from_env(env={"EXA_API_KEY": "EXA\n%s\nnotes about the plan" % self.KEY}, transport=t)
        self.assertEqual(s("q")[0]["uri"], "https://a")
        self.assertEqual(seen, [{"x-api-key": self.KEY}])
        self.assertEqual(s.stats["errors"], {})

    def test_unusable_key_skips_the_provider(self):
        s = FreeSearch.from_env(env={"EXA_API_KEY": "a note\nanother note"}, transport=lambda *a: self.fail("HTTP"))
        self.assertEqual(s.providers, [])

    def test_payment_required_switches_the_provider_off(self):
        calls = []

        class Provider:
            def __init__(self, name, fn):
                self.name, self.fn = name, fn

            def call(self, req, transport):
                calls.append(self.name)
                return self.fn(), None

        def needs_payment():
            raise urllib.error.HTTPError("u", 402, "payment required", {}, None)
        gem = Gemini("k", Ledger(), paid_402)
        cheap = FreeModel(gem, transport=None, paid=False,
                          providers=[Provider("mistral", needs_payment), Provider("groq", lambda: {"ok": True})])
        reqs = [cheap.request("s", {}, {"type": "object"}, step="writer") for _ in range(3)]
        out = cheap.free_many(reqs)
        self.assertEqual([o[0] for o in out], ["ok"] * 3)
        self.assertIn("mistral", cheap.off)
        self.assertLessEqual(calls.count("mistral"), 3)                 # parallel callers may each see one 402
        cheap.free_many([cheap.request("s", {}, {"type": "object"}, step="writer")])
        self.assertLessEqual(calls.count("mistral"), 3)                 # and none after it is off

    def test_step_fails_only_when_every_event_failed(self):
        self.assertTrue(pilot.all_events_failed({"events": [{"outcome": "error"}] * 63}))
        self.assertFalse(pilot.all_events_failed({"events": [{"outcome": "error"}, {"outcome": "HOLD"}]}))
        self.assertFalse(pilot.all_events_failed({"events": []}))          # empty window stays green
        self.assertFalse(pilot.all_events_failed({"events": [{"outcome": "HOLD"}] * 5}))
