"""C3-04: offline fail-closed regressions for kb_pilot admission.

No DB, HTTP, model API, secrets, workflow or side effects.
"""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from collectors.kb_pilot import admit
from collectors.kb_pilot.free import FreeModel
from collectors.kb_pilot.gemini import Gemini, Ledger


def article():
    return {
        "headline": "ACME delivered equipment to the depot.",
        "what_happened": "ACME delivered equipment to the depot.",
        "bigger_picture": "This extends its manufacturing reach.",
        "why_it_matters": "The delivery increases regional sustainment.",
        "context": "A verified prior contract was signed.",
        "policy_direction": None,
        "supply_chain": None,
        "sources": [{"url": "https://official.example/release"}],
    }


class C304AdmissionGuard(unittest.TestCase):
    def decision(self, original, texts):
        items = admit.review_items(original)
        final = admit.rebuild(original, items, texts)
        return admit.decide(final, items, texts, False, 0)

    def test_complete_verified_payload_can_publish(self):
        original = article()
        items = admit.review_items(original)
        kept = {n: text for n, _section, text in items}
        self.assertEqual(self.decision(original, kept), ("PUBLISH", []))

    def test_removed_what_happened_blocks_even_if_original_present(self):
        original = article()
        items = admit.review_items(original)
        kept = {n: text for n, section, text in items if section != "what_happened"}
        decision, reasons = self.decision(original, kept)
        self.assertEqual(decision, "HOLD")
        self.assertIn("what_happened_empty", reasons)

    def test_removed_why_it_matters_blocks_even_if_original_present(self):
        original = article()
        items = admit.review_items(original)
        kept = {n: text for n, section, text in items if section != "why_it_matters"}
        decision, reasons = self.decision(original, kept)
        self.assertEqual(decision, "HOLD")
        self.assertIn("why_it_matters_empty", reasons)

    def test_removed_headline_blocks_final_payload(self):
        original = article()
        items = admit.review_items(original)
        kept = {n: text for n, section, text in items if n != 0}
        decision, reasons = self.decision(original, kept)
        self.assertEqual(decision, "HOLD")
        self.assertIn("headline_unsupported", reasons)

    def test_rebuilt_version_discards_unverified_context_sentence(self):
        original = article()
        original["what_happened"] = "ACME delivered equipment. Unknown sources claim new production."
        items = admit.review_items(original)
        kept = {n: text for n, sec, text in items if "Unknown sources" not in text}
        final = admit.rebuild(original, items, kept)
        self.assertNotIn("Unknown sources", final["what_happened"])
        self.assertEqual(original["what_happened"],
                         "ACME delivered equipment. Unknown sources claim new production.")

    def test_fake_caseevak_foreign_context_is_not_reintroduced(self):
        original = article()
        original["what_happened"] = ("CaseEvak vehicles were delivered. "
                                    "An unrelated maritime missile sale was also announced.")
        items = admit.review_items(original)
        kept = {n: text for n, _, text in items if "unrelated maritime" not in text}
        final = admit.rebuild(original, items, kept)
        self.assertNotIn("maritime missile", final["what_happened"])
        self.assertIn("CaseEvak", final["what_happened"])

    def test_no_real_source_is_hold(self):
        original = article()
        original["sources"] = []
        items = admit.review_items(original)
        kept = {n: text for n, sec, text in items}
        decision, reasons = self.decision(original, kept)
        self.assertEqual(decision, "HOLD")
        self.assertIn("no_real_source", reasons)

    def test_run_limit_is_hold(self):
        original = article()
        items = admit.review_items(original)
        kept = {n: text for n, sec, text in items}
        result = admit.decide(original, items, kept, False, admit.MAX_PUBLISH)
        self.assertEqual(result, ("HOLD", ["run_limit"]))

    def test_review_numbers_do_not_use_unseen_tail(self):
        original = article()
        original["headline"] = "ACME delivered 999 units of equipment."
        items = admit.review_items(original)

        class Provider:
            name = "strong-test-model"

        class Fake:
            providers = [Provider()]
            off = set()
            def request(self, *args, **kwargs):
                return {}
            def free_many(self, requests, exclude=None):
                return [("ok", {
                    "defence_relevant": True,
                    "verdicts": [{"n": n, "ok": True} for n, _, _ in items]
                }, {"model": "strong-test-model"})]

        evidence = "Source confirmed equipment delivery. " + ("x" * admit.SOURCE_CHARS) + " 999 units"
        reviewed = admit.review(Fake(), evidence, original, items)
        self.assertIsNotNone(reviewed)
        accepted, _, _ = reviewed
        self.assertNotIn(0, accepted)

    def test_malformed_first_review_leaves_draft_eligible(self):
        original = article()
        items = admit.review_items(original)
        answers = (
            {"defence_relevant": True, "verdicts": 8},
            {"defence_relevant": True, "verdicts": [{"n": [], "ok": True}]},
            {"defence_relevant": True, "verdicts": [{"n": False, "ok": True}]},
            {"defence_relevant": True, "verdicts": [{"n": 0, "ok": False, "fix": 8}]},
            {"defence_relevant": True, "verdicts": [{"n": 0, "ok": False}, {"n": 0, "ok": True}]},
            {"defence_relevant": "yes", "verdicts": [{"n": 0, "ok": True}]},
        )
        for answer in answers:
            with self.subTest(answer=answer):
                cheap = MagicMock()
                cheap.free_many.return_value = [("ok", answer, {"model": "groq"})]
                self.assertIsNone(admit.review(cheap, "Confirmed by the source.", original, items))
                self.assertEqual(cheap.free_many.call_args.kwargs["exclude"], [admit.WEAK_JUDGES])

    def test_malformed_second_review_does_not_accept_a_fix(self):
        original = article()
        items = admit.review_items(original)
        first = {
            "defence_relevant": True,
            "verdicts": [{"n": 0, "ok": False, "fix": "The original source confirmed the delivery."},
                         {"n": 1, "ok": True}],
        }
        cheap = MagicMock()
        cheap.free_many.side_effect = [
            [("ok", first, {"model": "groq"})],
            [("ok", {"verdicts": [{"n": {}, "ok": True}]}, {"model": "groq"})],
        ]
        accepted, _, stats = admit.review(cheap, "The original source confirmed the delivery.", original, items)
        self.assertEqual(set(accepted), {1})
        self.assertEqual(stats["fixed"], 0)

    def test_bad_first_provider_falls_back_to_another_eligible_free_reviewer(self):
        original = article()
        items = admit.review_items(original)
        weak = SimpleNamespace(name="cloudflare", call=MagicMock())
        malformed = SimpleNamespace(name="groq", call=MagicMock(
            return_value=({"defence_relevant": True, "verdicts": [{"n": [], "ok": True}]}, {})
        ))
        valid = SimpleNamespace(name="gemini_free", call=MagicMock(
            return_value=({"defence_relevant": True, "verdicts": [{"n": n, "ok": True} for n, _, _ in items]}, {})
        ))
        cheap = FreeModel(Gemini(None, Ledger(), request_only=True), providers=[weak, malformed, valid], paid=False)
        accepted, provider, _ = admit.review(cheap, "Confirmed by the source.", original, items)
        self.assertEqual((provider, len(accepted)), ("gemini_free", len(items)))
        self.assertEqual(cheap.stats["fallback"], {"groq_invalid_response": 1})
        weak.call.assert_not_called()
        malformed.call.assert_called_once()
        valid.call.assert_called_once()

    def test_weak_second_reviewer_cannot_approve_replacement(self):
        original = article()
        items = admit.review_items(original)

        class Provider:
            name = "strong-test-model"

        class Fake:
            providers = [Provider()]
            off = set()
            calls = 0
            def request(self, *args, **kwargs):
                return {}
            def free_many(self, requests, exclude=None):
                self.calls += 1
                if self.calls == 1:
                    return [("ok", {
                        "defence_relevant": True,
                        "verdicts": [{"n": n, "ok": False,
                          "fix": "The depot received equipment confirmed by its operator."}
                          for n, _, _ in items]
                    }, {"model": "strong-test-model"})]
                return [("ok", {"verdicts": [{"n": n, "ok": True} for n, _, _ in items]},
                         {"model": "cloudflare"})]

        accepted, _, stats = admit.review(Fake(), "Source confirms equipment received.", original, items)
        self.assertEqual(accepted, {})
        self.assertEqual(stats["fixed"], 0)


class ContextSourcesCarry(unittest.TestCase):
    """C3-11 v21: admission writes a new version; the line links must come with it."""

    def test_held_reads_and_write_keeps_context_sources(self):
        links = [{"line": "2024: A.", "url": "https://b.example/a"}]

        class Cur:
            def __init__(self):
                self.calls = []

            def execute(self, sql, args=()):
                self.calls.append((" ".join(sql.split()), args))

            def fetchall(self):
                return [(5, 9, 1, "H", "W", "2024: A.", None, None, None, "Y", [{"url": "https://a.example"}], links, 7300)]

        cur = Cur()
        row = admit.held(cur, 1, [4])[0]
        self.assertIn("v.context_sources", cur.calls[0][0])
        self.assertIn("AND NOT (s.id = ANY(%s))", cur.calls[0][0])
        self.assertEqual(cur.calls[0][1], ([4], 1))
        self.assertEqual(row["hold_seconds"], 7300)
        self.assertEqual(row["v"]["context_sources"], links)
        new = admit.rebuild(row["v"], [], {0: "New headline"})
        admit.write(cur, row, new, "PUBLISH", [], "p", "r")
        sql, args = [c for c in cur.calls if c[0].startswith("INSERT INTO knowledge.synthesis_version")][0]
        self.assertIn("context_sources", sql)
        self.assertEqual(json.loads(args[10]), links)


class TwoPassAdmission(unittest.TestCase):
    def test_passes_share_limits_and_do_not_repeat_unreviewed_draft(self):
        def held(_cur, limit, skip_ids):
            return [{"synthesis_id": sid, "event_id": sid, "version": 1, "hold_seconds": 86400 - sid,
                     "v": article()}
                    for sid in range(1, 63) if sid not in skip_ids][:limit]

        def review(_cheap, _text, _version, items):
            return {n: text for n, _, text in items}, "test-model", {"fixed": 0, "dropped": 0, "relevant": True}

        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()) as output, \
                patch("collectors.synthesis.live.connect"), patch("collectors.kb_pilot.free.FreeModel") as cheap, \
                patch.object(admit, "held", side_effect=held) as queue, patch.object(admit, "review", side_effect=review), \
                patch.object(admit, "sources_text", side_effect=lambda _cur, sid: "" if sid == 1 else "Source"), \
                patch.object(admit, "in_feed", return_value=False), patch.object(admit, "write") as write:
            cheap.return_value.stats = {}
            path = Path(tmp) / "first.json"
            self.assertEqual(admit.main(["--first-pass", str(path), "--run-ref", "run-1"]), 0)
            self.assertEqual(admit.read_first_pass(path, "run-1"), ([1, 2, 3, 4, 5], 4))
            self.assertEqual(admit.main(["--after-pass", str(path), "--run-ref", "run-1"]), 0)
        first, late = [json.loads(line.split(" ", 1)[1]) for line in output.getvalue().splitlines()]
        self.assertEqual((first["held"], first["no_reviewer"], first["oldest_hold_seconds"]), (5, 1, 86399))
        self.assertEqual(first["missing_source_text"], 1)
        self.assertEqual((late["held"], late["published"], late["prior_published"]), (55, 26, 4))
        self.assertEqual(late["reasons"], {"run_limit": 29})
        self.assertNotIn("attempted_ids", first)
        self.assertEqual(queue.call_args.args[1:], (55, [1, 2, 3, 4, 5]))
        processed = [call.args[1]["synthesis_id"] for call in write.call_args_list]
        self.assertEqual(processed, list(range(2, 61)))

    def test_missing_or_invalid_first_pass_never_connects(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()) as output, patch(
                "collectors.synthesis.live.connect") as connect:
            path = Path(tmp) / "first.json"
            args = ["--after-pass", str(path), "--run-ref", "run-1"]
            self.assertEqual(admit.main(args), 1)
            for receipt in (
                "{",
                '{"run_ref":"other","attempted_ids":[1],"published":1}',
                '{"run_ref":"run-1","attempted_ids":[1,1],"published":1}',
                '{"run_ref":"run-1","attempted_ids":[1],"published":2}',
                '{"run_ref":"run-1","attempted_ids":[true],"published":1}',
            ):
                with self.subTest(receipt=receipt):
                    path.write_text(receipt, encoding="utf-8")
                    self.assertEqual(admit.main(args), 1)
            connect.assert_not_called()
        self.assertIn("FIRST_PASS_RECEIPT_MISSING_OR_INVALID", output.getvalue())

    def test_no_provider_records_zero_attempts_without_connecting(self):
        cheap = MagicMock(enabled=False)
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()), patch(
                "collectors.synthesis.live.connect") as connect, patch(
                "collectors.kb_pilot.free.FreeModel", return_value=cheap):
            path = Path(tmp) / "first.json"
            self.assertEqual(admit.main(["--first-pass", str(path), "--run-ref", "run-1"]), 1)
            self.assertEqual(admit.read_first_pass(path, "run-1"), ([], 0))
            connect.assert_not_called()

    def test_all_unusable_reviews_fail_but_preserve_first_pass_receipt(self):
        cheap = MagicMock(enabled=True, stats={})
        row = {"synthesis_id": 1, "event_id": 1, "hold_seconds": 10, "v": article()}
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()) as output, \
                patch("collectors.synthesis.live.connect"), patch("collectors.kb_pilot.free.FreeModel", return_value=cheap), \
                patch.object(admit, "held", return_value=[row]) as selected, \
                patch.object(admit, "sources_text", return_value="Source text"), \
                patch.object(admit, "review", return_value=None), patch.object(admit, "write") as write:
            path = Path(tmp) / "first.json"
            args = ["--run-ref", "run-1"]
            self.assertEqual(admit.main(args + ["--first-pass", str(path)]), 1)
            self.assertEqual(admit.read_first_pass(path, "run-1"), ([1], 0))
            selected.return_value = []
            self.assertEqual(admit.main(args + ["--after-pass", str(path)]), 0)
            write.assert_not_called()
        first, late = [json.loads(line.split(" ", 1)[1]) for line in output.getvalue().splitlines()]
        self.assertEqual(first["stop"], "NO_USABLE_REVIEW")
        self.assertNotIn("stop", late)


if __name__ == "__main__":
    unittest.main()

