"""KB_RESEARCH=free: research from free search and a free model, never from paid Gemini (HTTP 402 on 23.11.2026)."""
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from collectors.kb_pilot import free_research, pilot
from collectors.kb_pilot.free import FreeModel
from collectors.kb_pilot.free_research import FreeSearch, exa, tavily
from collectors.kb_pilot.gemini import BudgetStop, Gemini, Ledger
from tests.kb_pilot.test_pilot import (DOCTRINE, ITEMS, RESEARCH, SHORT, FakeCursor, Scripted, fake_pages, one_group,
                                       openai_reply)


def paid_402(url, headers, body):
    raise urllib.error.HTTPError(url, 402, "Your prepayment credits are depleted.", {}, None)


SOURCES = [{"uri": "https://www.defense.gov/award", "title": "award", "text": "Multiyear award for PAC-3 MSE."}]


class SearchTest(unittest.TestCase):
    def test_exa_then_tavily_and_cap(self):
        calls = []

        def exa_down(q, before=None):
            calls.append("exa"); raise urllib.error.HTTPError("u", 429, "busy", {}, None)

        def tav(q, before=None):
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
        self.assertEqual(s.stats["skipped_unavailable"], 1)

    def test_quota_refusals_stop_each_provider_for_the_rest_of_the_run(self):
        exa_down = Mock(side_effect=urllib.error.HTTPError("exa", 402, "payment required", {}, None))
        tavily_down = Mock(side_effect=urllib.error.HTTPError("tavily", 432, "credit limit", {}, None))
        search = FreeSearch([("exa", exa_down), ("tavily", tavily_down)])
        for n in range(80):
            self.assertEqual(search(f"topic {n}"), [])
        exa_down.assert_called_once()
        tavily_down.assert_called_once()
        self.assertEqual(search.stats["queries"], 1)
        self.assertEqual(search.stats["attempts"], {"exa": 1, "tavily": 1})
        self.assertEqual(search.stats["disabled"], {"exa": 402, "tavily": 432})
        self.assertEqual(search.stats["skipped_unavailable"], 79)
        self.assertEqual(search.stats["skipped_cap"], 0)

    def test_disabled_provider_is_skipped_but_temporary_refusal_is_retried(self):
        exa_down = Mock(side_effect=urllib.error.HTTPError("exa", 402, "payment required", {}, None))
        tavily_search = Mock(side_effect=[urllib.error.HTTPError("tavily", 429, "busy", {}, None), SOURCES])
        search = FreeSearch([("exa", exa_down), ("tavily", tavily_search)])
        self.assertEqual(search("first"), [])
        self.assertEqual(search("second"), SOURCES)
        exa_down.assert_called_once()
        self.assertEqual(search.stats["attempts"], {"exa": 1, "tavily": 2})
        self.assertEqual(search.stats["by_provider"], {"tavily": 1})
        self.assertEqual(search.stats["disabled"], {"exa": 402})

    def test_keyless_firecrawl_is_last_reserve_and_stops_at_its_own_cap(self):
        requests = []

        def transport(url, headers, body):
            requests.append((url, headers, body))
            if url == free_research.EXA_URL:
                raise urllib.error.HTTPError(url, 402, "quota", {}, None)
            if url == free_research.TAVILY_URL:
                raise urllib.error.HTTPError(url, 432, "quota", {}, None)
            return {"success": True, "data": {"web": [
                {"url": "https://example.test/announcement", "title": "Announcement", "description": "Dated record"},
                {"url": "javascript:alert(1)", "title": "Invalid result"},
            ]}}

        search = FreeSearch.from_env(env={"EXA_API_KEY": "fixture-exa", "TAVILY_API_KEY": "fixture-tavily",
                                          "KB_FIRECRAWL_SEARCH_CAP": "2"}, transport=transport)
        expected = [{"uri": "https://example.test/announcement", "title": "Announcement", "text": "Dated record"}]
        self.assertEqual(search("first", before="2026-03-01"), expected)
        self.assertEqual(search("second"), expected)
        self.assertEqual(search("third"), [])
        self.assertEqual([url for url, _, _ in requests], [
            free_research.EXA_URL, free_research.TAVILY_URL, free_research.FIRECRAWL_URL, free_research.FIRECRAWL_URL
        ])
        self.assertEqual(requests[2][1], {})
        self.assertEqual(requests[2][2], {"query": "first", "sources": ["web"], "limit": 5, "lane": "instant",
                                         "date": {"to": "2026-02-28"}})
        self.assertEqual(search.stats["provider_caps"], {"firecrawl": 2})
        self.assertEqual(search.stats["by_provider"], {"firecrawl": 2})
        self.assertEqual(search.stats["skipped_unavailable"], 1)

    def test_firecrawl_is_skipped_when_exa_answers(self):
        transport = Mock(return_value={"results": [{"url": "https://example.test/exa", "text": "Dated record"}]})
        search = FreeSearch.from_env(env={"EXA_API_KEY": "fixture-exa", "KB_FIRECRAWL_SEARCH_CAP": "5"},
                                     transport=transport)
        self.assertEqual(search("q")[0]["uri"], "https://example.test/exa")
        transport.assert_called_once()
        self.assertEqual(search.stats["attempts"], {"exa": 1})

    def test_keyless_rate_limit_stops_firecrawl_for_the_run(self):
        transport = Mock(side_effect=urllib.error.HTTPError(free_research.FIRECRAWL_URL, 429, "IP limit", {}, None))
        search = FreeSearch.from_env(env={"KB_FIRECRAWL_SEARCH_CAP": "5"}, transport=transport)
        self.assertEqual(search("first"), [])
        self.assertEqual(search("second"), [])
        transport.assert_called_once()
        self.assertEqual(search.stats["disabled"], {"firecrawl": 429})

    def test_linkup_uses_standard_prepaid_search_after_firecrawl(self):
        requests = []
        key = "fixture-linkup"

        def transport(url, headers, body):
            requests.append((url, headers, body))
            if url == free_research.EXA_URL:
                raise urllib.error.HTTPError(url, 402, "quota", {}, None)
            if url == free_research.TAVILY_URL:
                raise urllib.error.HTTPError(url, 432, "quota", {}, None)
            if url == free_research.FIRECRAWL_URL:
                raise urllib.error.HTTPError(url, 429, "IP limit", {}, None)
            return {"results": [
                {"url": "https://example.test/award", "name": "Award", "content": "Dated record"},
                {"url": "file:///unusable", "name": "Invalid result"},
            ]}

        search = FreeSearch.from_env(env={"KB_FREE_SEARCH_CAP": "1", "EXA_API_KEY": "fixture-exa",
                                          "TAVILY_API_KEY": "fixture-tavily", "KB_FIRECRAWL_SEARCH_CAP": "5",
                                          "LINKUP_API_KEY": key}, transport=transport)
        self.assertEqual(search("earlier award", before="2026-03-01"),
                         [{"uri": "https://example.test/award", "title": "Award", "text": "Dated record"}])
        self.assertEqual(search("beyond daily cap"), [])
        self.assertEqual([url for url, _, _ in requests], [
            free_research.EXA_URL, free_research.TAVILY_URL, free_research.FIRECRAWL_URL, free_research.LINKUP_URL
        ])
        self.assertEqual(requests[-1], (
            free_research.LINKUP_URL, {"Authorization": f"Bearer {key}"},
            {"q": "earlier award", "depth": "standard", "outputType": "searchResults", "maxResults": 5,
             "includeImages": False, "toDate": "2026-02-28"},
        ))
        self.assertEqual(search.stats["by_provider"], {"linkup": 1})
        self.assertEqual(search.stats["skipped_cap"], 1)

    def test_linkup_quota_refusal_stops_requests_until_next_run(self):
        transport = Mock(side_effect=urllib.error.HTTPError(free_research.LINKUP_URL, 429, "quota", {}, None))
        search = FreeSearch.from_env(env={"LINKUP_API_KEY": "fixture-linkup"}, transport=transport)
        self.assertEqual(search("first"), [])
        self.assertEqual(search("second"), [])
        transport.assert_called_once()
        self.assertEqual(search.stats["disabled"], {"linkup": 429})

    def test_provider_shapes(self):
        seen = []

        def t(url, headers, body):
            seen.append((url, sorted(headers), body))
            if "exa" in url:
                return {"results": [{"url": "https://a", "title": "A", "text": "t" * 5000}, {"title": "no url"}]}
            return {"results": [{"url": "https://b", "title": "B", "content": "c"}]}
        self.assertEqual(exa("k", "q", t), [{"uri": "https://a", "title": "A", "text": "t" * free_research.SNIPPET}])
        self.assertEqual(tavily("k", "q", t), [{"uri": "https://b", "title": "B", "text": "c"}])
        self.assertEqual(seen[0][1], ["x-api-key"])
        self.assertEqual(seen[1][1], ["Authorization"])


class NoPaidTest(unittest.TestCase):
    def test_free_only_pilot_starts_without_paid_gemini(self):
        empty = {"version": "fixture", "items": 0, "groups": 0, "events": [], "stop": "NO_EVENTS_IN_WINDOW"}
        with tempfile.TemporaryDirectory() as output, patch.dict(
            os.environ, {"KB_PAID_GEMINI": "0", "KB_RESEARCH": "free"}, clear=True
        ), patch("collectors.synthesis.live.connect", return_value=MagicMock()), patch.object(
            pilot, "select_input", return_value=[]
        ), patch.object(pilot, "run", return_value=empty) as run, patch("builtins.print"):
            status = pilot.main(["--day-from", "2026-12-14", "--day-to", "2026-12-14", "--out", output])
        self.assertEqual(status, 0)
        self.assertIsNone(run.call_args.args[1].key)
        self.assertFalse(run.call_args.kwargs["cheap"].paid)

    def test_request_only_client_cannot_dispatch_direct_or_batch(self):
        transport = Mock()
        gem = Gemini("ignored-fixture", Ledger(), transport=transport, batch=True, request_only=True)
        request = gem.request("s", {}, {"type": "object"})
        self.assertIn("generationConfig", request["body"])
        with self.assertRaisesRegex(BudgetStop, "GEMINI_PAID_DISABLED"):
            gem.many([request])
        with self.assertRaisesRegex(BudgetStop, "GEMINI_PAID_DISABLED"):
            gem.many([request, request])
        transport.assert_not_called()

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
        searcher = FreeSearch([("exa", lambda q, before=None: sources)], cap=5)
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


class HistorySearchTest(unittest.TestCase):
    """05.12.2026: the headline as the query found the same news; 47 of 50 held events had 0-2 dated steps."""

    EV = {"items": [{"title": "Norway picks AW101 helicopters for its new frigates", "published": "2026-12-04T08:00:00Z"},
                    {"title": "Noruega selecciona el AW101", "published": "2026-12-03T20:00:00Z"}],
          "group": {"programme": "Type 26 frigate helicopter", "organisations": ["Leonardo"],
                    "terms": ["AW101", "Norwegian Navy", "type 26 frigate helicopter"]}}

    def test_query_asks_for_history_of_the_programme(self):
        q = free_research.query_for(self.EV)
        self.assertTrue(q.startswith("Type 26 frigate helicopter AW101 Norwegian Navy"))
        self.assertIn("earlier contracts", q)
        self.assertNotIn("Norway picks", q)                       # not the headline
        self.assertEqual(free_research.before_for(self.EV), "2026-12-03")

    def test_subject_falls_back_to_organisation_then_headline(self):
        ev = {"items": self.EV["items"], "group": {"programme": "", "organisations": ["Leonardo"], "terms": []}}
        self.assertTrue(free_research.query_for(ev).startswith("Leonardo"))
        ev = {"items": self.EV["items"], "group": {"programme": "core defence", "organisations": ["Leonardo"]}}
        self.assertTrue(free_research.query_for(ev).startswith("Leonardo"))  # a generic name is not a programme
        ev = {"items": self.EV["items"], "group": {}}
        self.assertTrue(free_research.query_for(ev).startswith("Norway picks AW101"))

    def test_exa_gets_the_date_and_tavily_does_not(self):
        seen = []

        def t(url, headers, body):
            seen.append(body)
            return {"results": []}
        s = FreeSearch.from_env(env={"EXA_API_KEY": "exa_" + "a1b2c3d4" * 4, "TAVILY_API_KEY": "tvly-" + "x" * 24},
                                transport=t)
        s("q", before="2026-12-03")
        self.assertEqual(seen[0]["endPublishedDate"], "2026-12-03T00:00:00.000Z")
        self.assertNotIn("endPublishedDate", seen[1])
        s("q")
        self.assertNotIn("endPublishedDate", seen[2])


class SkipKindTest(unittest.TestCase):
    def run_kind(self, kind):
        gem = Gemini("k", Ledger(), paid_402)
        free_t = Scripted([openai_reply({"groups": [dict(g, kind=kind) for g in one_group()["groups"]]}),
                           openai_reply(RESEARCH), openai_reply(SHORT)])
        cheap = FreeModel(gem, account="a", token="t", transport=free_t, paid=False)
        calls = []
        searcher = FreeSearch([("exa", lambda q, before=None: calls.append(q) or SOURCES)], cap=5)
        with tempfile.TemporaryDirectory() as d:
            result = pilot.run(FakeCursor(), gem, ITEMS, {}, DOCTRINE, Path(d), fetcher=fake_pages, cheap=cheap,
                               searcher=searcher)
        return result, calls, free_t

    def test_essay_is_held_without_search_or_model(self):
        for kind, reason in (("analysis", "not_an_event"), ("off_topic", "not_defence_relevant")):
            result, calls, free_t = self.run_kind(kind)
            self.assertTrue(result["events"])
            self.assertTrue(all(e["outcome"] == "HOLD" and e["reasons"] == [reason] for e in result["events"]))
            self.assertEqual(calls, [])                                   # no search
            self.assertEqual(len(free_t.bodies), 1)                       # only the grouping call
            self.assertFalse(pilot.all_events_failed(result))

    def test_event_and_unknown_kind_go_on(self):
        for kind in ("event", None, "something"):
            result, calls, free_t = self.run_kind(kind)
            self.assertEqual(len(calls), len(result["events"]))
            self.assertTrue(all("not_an_event" not in (e.get("reasons") or []) for e in result["events"]))


class ResearchDatesTest(unittest.TestCase):
    """08.12.2026: search found the history, but research carried ~2 dated steps from it (3 are needed)."""

    def test_pages_give_the_model_more_text(self):
        self.assertGreaterEqual(free_research.SNIPPET, 3000)
        seen = []

        def t(url, headers, body):
            seen.append(body)
            return {"results": [{"url": "https://a", "title": "A", "text": "t" * 9000}]}
        self.assertEqual(len(exa("k", "q", t)[0]["text"]), free_research.SNIPPET)
        self.assertEqual(seen[0]["contents"]["text"]["maxCharacters"], free_research.SNIPPET)

    def test_research_asks_for_every_dated_step(self):
        self.assertIn("EVERY earlier dated step", free_research.FREE_RESEARCH_SYSTEM)
        self.assertIn("do not stop at one or two", free_research.FREE_RESEARCH_SYSTEM)

    def test_procurement_plans_and_operations_are_events(self):
        from collectors.kb_pilot.prompts import GROUP_SYSTEM
        self.assertIn("is an event even when it is reported as possible", GROUP_SYSTEM)
        self.assertIn("military operation or strike", GROUP_SYSTEM)
