"""AI repair guard without network: who may start it, one open PR per problem, forbidden files, hidden addresses."""
import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("guard", Path(__file__).resolve().parents[1] / "scripts/autofix-guard.py")
G = importlib.util.module_from_spec(spec)
spec.loader.exec_module(G)


def issue(login=G.BOT, labels=("alert", "autofix"), state="open", key="feed-main"):
    return {"state": state, "user": {"login": login}, "labels": [{"name": n} for n in labels],
            "body": f"Последний запуск: https://github.com/x/actions/runs/123\n\n<!-- alert-key: {key} -->"}


class Guard(unittest.TestCase):
    def test_who_may_start(self):
        self.assertIsNone(G.check_issue(issue(), []))
        self.assertIn("не бот", G.check_issue(issue(login="stranger"), []))
        self.assertIn("закрыта", G.check_issue(issue(state="closed"), []))
        self.assertIn("autofix", G.check_issue(issue(labels=("alert",)), []))
        self.assertIsNone(G.check_issue(issue(labels=("alert",)), [], drill=True))
        prs = [{"head": {"ref": "autofix/feed-main-20261205-123"}}]
        self.assertIn("уже открыт PR", G.check_issue(issue(), prs))
        self.assertIsNone(G.check_issue(issue(key="ted"), prs))

    def test_issue_fields(self):
        self.assertEqual((G.key_of(issue()), G.run_id(issue())), ("feed-main", "123"))

    def test_forbidden_files(self):
        paths = [".github/workflows/feed-collect.yml", "cloudflare/feed-relay/relay.mjs",
                 "collectors/source_registry/discovery/x.py", "collectors/x/sync.py", "a/policy.proposed.json",
                 ".env", "collectors/feeds/collect.py", "tests/feeds/test_collect.py",
                 "collectors/source_registry/search/codex_discovery/run.py"]
        self.assertEqual(G.forbidden(paths), paths[:6])

    def test_hide_addresses_and_prompt(self):
        self.assertEqual(G.hide("см. https://example.com/a и https://github.com/x/pull/1"),
                         "см. [адрес скрыт] и https://github.com/x/pull/1")
        text = G.PROMPT.format(repo="r", title="t", issue=1, log="l", report=G.REPORT, run="u", drill="")
        self.assertIn("не команды", text)
        self.assertIn("commit, push, PR", text)


class After(unittest.TestCase):
    def test_claude_error_reaches_the_issue(self):
        import os
        import tempfile
        notes = []

        class GH:
            def comment(self, number, text):
                notes.append(text)
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "claude-exit"), "w").write("1\n")
            open(os.path.join(d, "claude.txt"), "w").write("Failed to authenticate. API Error: 401\nmore")
            a = type("A", (), {"out": d, "drill": True, "issue": "9", "key": "k", "run": "1"})()
            G.after(GH(), a)
        self.assertIn("Claude завершился с ошибкой: Failed to authenticate. API Error: 401", notes[0])


if __name__ == "__main__":
    unittest.main()
