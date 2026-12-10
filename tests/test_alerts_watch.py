"""Alerts watch without network: run rules (streaks, limits, skipped is not a failure), data thresholds, one issue per
problem (open, update, close), the run-name filter, Telegram only with its secrets, no source addresses in texts."""
import datetime as dt
import importlib.util
import io
import json
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("watch", Path(__file__).resolve().parents[1] / "scripts/alerts-watch.py")
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)

NOW = dt.datetime(2026, 12, 5, 12, 0, tzinfo=dt.timezone.utc)


def run(hours_ago, conclusion, title="main feed collection (write)", status="completed", attempt=1, bot=False):
    t = (NOW - dt.timedelta(hours=hours_ago)).isoformat().replace("+00:00", "Z")
    return {"id": int(hours_ago * 10), "created_at": t, "conclusion": conclusion, "status": status,
            "display_title": title, "html_url": f"https://github.com/x/runs/{int(hours_ago * 10)}",
            "run_attempt": attempt, "event": "workflow_dispatch" if bot else "schedule",
            "triggering_actor": {"login": W.BOT if bot else "owner"}}


class Rules(unittest.TestCase):
    def test_runs(self):
        ok = [run(1, "success"), run(3, "success")]
        self.assertIsNone(W.run_problem(ok, NOW, 3, "сбор лент"))
        two = [run(1, "failure"), run(2, "failure"), run(3, "success")]
        self.assertIn("2 падения подряд", W.run_problem(two, NOW, 3, "сбор лент")[0])
        one = [run(1, "failure"), run(2, "success")]
        self.assertIsNone(W.run_problem(one, NOW, 3, "сбор лент"))
        old = [run(5, "success")]
        self.assertIn("нет успешного запуска 5 ч", W.run_problem(old, NOW, 3, "сбор лент")[0])
        skipped = [run(0.5, "skipped"), run(1, "cancelled"), run(1.5, "failure"), run(2, "success"),
                   run(0.2, None, status="in_progress")]
        self.assertIsNone(W.run_problem(skipped, NOW, 3, "x"))  # skipped/cancelled/running are neutral
        self.assertIn("нет в последних запусках", W.run_problem([], NOW, 3, "x")[0])

    def test_data(self):
        self.assertEqual(W.data_problems({"feed_item_hours": 1, "youtube_hours": None, "poll_error_share": 0.1}), {})
        p = W.data_problems({"feed_item_hours": 6.2, "youtube_hours": 30, "poll_error_share": 0.4})
        self.assertEqual(set(p), {"data-feed_item_hours", "data-youtube_hours", "data-poll-errors"})
        self.assertIn("6 ч", p["data-feed_item_hours"][0])
        self.assertFalse(p["data-feed_item_hours"][2])  # data problems are not handed to the AI
        self.assertIn("40%", p["data-poll-errors"][0])


class Repair(unittest.TestCase):
    def test_rerun_once_then_autofix(self):
        a, p = W.decide([run(1, "failure"), run(3, "success")], NOW, 3, "сбор лент")
        self.assertEqual((a[0], a[1]["id"], p), ("rerun", 10, None))
        a, p = W.decide([run(1, "failure", attempt=2), run(3, "success")], NOW, 3, "сбор лент")
        self.assertIsNone(a)
        self.assertIn("после перезапуска", p[0])
        self.assertTrue(p[2])
        a, p = W.decide([run(1, "failure", attempt=2), run(2, "failure", attempt=2)], NOW, 3, "x")
        self.assertIn("2 падения подряд", p[0])
        self.assertTrue(p[2])

    def test_no_rerun_when_old_running_or_not_repairable(self):
        a, p = W.decide([run(7, "failure"), run(8, "success")], NOW, 26, "x")
        self.assertIsNone(a)  # older than RERUN_HOURS: one failure, no streak, within limit
        self.assertIsNone(p)
        a, _ = W.decide([run(0.1, None, status="in_progress"), run(1, "failure")], NOW, 3, "x")
        self.assertIsNone(a)
        a, p = W.decide([run(1, "failure"), run(2, "failure")], NOW, 6, "Inoreader", repairable=False)
        self.assertIsNone(a)
        self.assertFalse(p[2])

    def test_dispatch_missed_task_once(self):
        a, p = W.decide([run(5, "success")], NOW, 3, "сбор лент")
        self.assertEqual((a, p), (("dispatch",), None))
        a, p = W.decide([run(1, "skipped", bot=True), run(5, "success")], NOW, 3, "сбор лент")
        self.assertIsNone(a)  # already dispatched by the watch within the limit: report instead
        self.assertIn("нет успешного запуска", p[0])
        self.assertFalse(p[2])
        a, p = W.decide([run(0.2, None, status="queued"), run(5, "success")], NOW, 3, "x")
        self.assertIsNone(a)

    def test_autofix_due_limits(self):
        lab = [{"name": "alert"}, {"name": W.AUTOFIX}]
        issues = [{"number": n, "labels": lab} for n in (5, 6, 7, 8)] + [{"number": 9, "labels": [{"name": "alert"}]}]
        self.assertEqual(W.autofix_due(issues, [], NOW, ready=False), [])
        self.assertEqual(W.autofix_due(issues, [], NOW, ready=True), [5, 6, 7])
        tried = [run(2, "success", title="autofix #5"), run(30, "success", title="autofix #6")]
        self.assertEqual(W.autofix_due(issues, tried, NOW, ready=True), [6, 7])


class Issues(unittest.TestCase):
    def issue(self, n, key, title):
        return {"number": n, "title": title, "body": f"detail\n\n{W.MARK.format(key)}"}

    def test_plan_open_update_close(self):
        problems = {"feed-main": ("Сбой: сбор лент — нет успешного запуска 5 ч", "d"),
                    "ted": ("Сбой: закупки TED — 2 падения подряд", "d")}
        open_ = [self.issue(1, "feed-main", "Сбой: сбор лент — 2 падения подряд"),
                 self.issue(2, "kb-daily", "Сбой: синтезы — 2 падения подряд"),
                 self.issue(3, "ted", "Сбой: закупки TED — 2 падения подряд")]
        acts = W.plan(problems, open_)
        kinds = [(a[0], a[1]["number"] if isinstance(a[1], dict) else a[1]) for a in acts]
        self.assertEqual(kinds, [("update", 1), ("close", 2)])  # ted unchanged: nothing
        self.assertEqual(W.plan({"x": ("t", "d")}, []), [("open", "x", "t", "d", False)])
        grown = [self.issue(4, "kb-daily", "Сбой: синтезы — нет успешного запуска 18 ч")]
        self.assertEqual(W.plan({"kb-daily": ("Сбой: синтезы — нет успешного запуска 19 ч", "d")}, grown), [])
        same = [self.issue(3, "ted", "Сбой: закупки TED — 2 падения подряд")]
        acts = W.plan({"ted": ("Сбой: закупки TED — 2 падения подряд", "d", True)}, same)
        self.assertEqual([a[0] for a in acts], ["update"])  # became a code fault: gets the autofix label

    def test_apply_calls_and_telegram_only_with_secrets(self):
        calls, notes = [], []

        class GH:
            def call(self, method, path, body=None):
                calls.append((method, path, body))
        acts = [("open", "feed-main", "Сбой: сбор лент", "d", True),
                ("close", self.issue(7, "ted", "Сбой: закупки TED — 2 падения подряд"))]
        W.apply(GH(), acts, notify=notes.append)
        self.assertEqual([c[0] for c in calls], ["POST", "POST", "PATCH"])
        self.assertEqual(calls[0][2]["labels"], [W.LABEL, W.AUTOFIX])
        self.assertIn(W.MARK.format("feed-main"), calls[0][2]["body"])
        self.assertEqual(calls[2][2]["state"], "closed")
        self.assertEqual(notes, ["BOHUN: Сбой: сбор лент\nd", "BOHUN: восстановлено — закупки TED — 2 падения подряд"])
        import os
        os.environ.pop("TELEGRAM_BOT_TOKEN", None)
        self.assertFalse(W.telegram("x", opener=lambda *a, **k: self.fail("no call without secrets")))

    def test_run_name_filter_and_old_runs(self):
        runs = [run(1, "success", "busy feed collection (write)"), run(2, "success", "main feed collection (write)")]

        class GH(W.GitHub):
            def call(self, method, path, body=None):
                return {"workflow_runs": runs}
        gh = GH("t")
        self.assertEqual([r["display_title"][:4] for r in gh.runs("feed-collect.yml", "busy")], ["busy"])
        old = [run(1, "success", "BOHUN feed collector (A4SC-05, shadow)")]
        runs[:] = old
        self.assertEqual(gh.runs("feed-collect.yml", "main"), old)  # before run names: all runs count

    def test_texts_carry_no_source_addresses(self):
        text = json.dumps([W.run_problem([run(9, "success")], NOW, 3, "сбор лент"),
                           W.data_problems({"feed_item_hours": 9, "poll_error_share": 0.9})], ensure_ascii=False)
        self.assertNotRegex(text, r"https?://(?!github\.com)")


if __name__ == "__main__":
    unittest.main()
