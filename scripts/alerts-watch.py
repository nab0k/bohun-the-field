"""Hourly watch over the autonomous pipeline (owner 05.12 "Оповещение о сбоях", DESIGN_ALERTS.md in BOHUN-local EXP-034).

Why: the Inoreader collector stood in HOLD from 03.12 16:07 UTC for more than a day and nobody saw it.
What: every hour (schedule relay at :50, GitHub's own cron as a fallback)
- workflow runs (GitHub API, read only): two failures in a row, or no success for longer than the task's limit;
  runs skipped by the schedule relay and cancelled runs are neither failures nor successes;
- data in the base (read only): the newest feed item and YouTube video, the share of failing feed polls.
Repair (owner 05.12 "надо чтоб автоматически происходила починка", DESIGN_SELF_REPAIR.md):
- step 1, no AI: a run that failed once is re-run once (failed jobs only, newer than 6 hours); a task that did not run
  for longer than its limit is dispatched by this watch (same inputs as the schedule relay), once per limit;
- step 2: a run that failed again after the re-run (or two failed runs in a row) is a code fault: its issue gets the
  label `autofix` and the workflow alerts-autofix.yml is dispatched (one attempt per issue a day, three a day in all,
  only with a Claude key); it opens a pull request that waits for the owner's word. Nothing is merged here.
How: one open GitHub issue labelled `alert` per problem; a changed problem gets a comment, a solved one is closed
with "восстановлено". GitHub notifies the owner. If TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID exist, the same text
goes to Telegram. Public repository: issue texts carry task names, numbers and run links only.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

REPO = os.environ.get("GITHUB_REPOSITORY", "nab0k/bohun-the-field")
API = "https://api.github.com"
UA = "bohun-alerts-watch/1.0"
LABEL = "alert"
AUTOFIX = "autofix"
AUTOFIX_WORKFLOW = "alerts-autofix.yml"
AUTOFIX_PER_DAY = 3
RERUN_HOURS = 6
BOT = "github-actions[bot]"
ACTIVE = {"queued", "in_progress", "waiting", "pending", "requested"}
MARK = "<!-- alert-key: {} -->"
FAILED = {"failure", "timed_out", "startup_failure"}
NEUTRAL = {"skipped", "cancelled", "neutral", "action_required", "stale", None, ""}

# (key, workflow file, run-title filter or None, hours without success, name for the owner, dispatch inputs or None
# when the watch must not repair it). The inputs are the schedule relay's (cloudflare/schedule-relay/relay.mjs).
TASKS = [
    ("feed-main", "feed-collect.yml", "main", 3, "сбор лент", {"mode": "write"}),
    ("feed-busy", "feed-collect.yml", "busy", 2, "частые ленты", {"mode": "write", "busy": "true"}),
    ("source-search", "source-search-daily.yml", None, 26, "поиск источников", {"dry_run": "false"}),
    ("kb-daily", "kb-daily.yml", None, 17, "синтезы (kb-daily)", {}),
    ("ted", "ted-daily.yml", None, 26, "закупки TED", {}),
    ("openalex", "research-openalex.yml", None, 26, "исследования OpenAlex", {}),
    ("grants-us", "opportunities-grants-us.yml", None, 26, "гранты США", {}),
    ("inoreader", "inoreader-cloud.yml", None, 6, "Inoreader", None),  # pinned coordinator: never repaired here
]

DATA_SQL = {
    "feed_item_hours": """select extract(epoch from now() - max(i.discovered_at)) / 3600 from intelligence.items i
        join intelligence.sources s on s.id = i.source_id
        where s.name = 'BOHUN feeds (A1SD)' and i.raw_data->>'collector' = 'a4sc-feeds-v1'""",
    "youtube_hours": """select case when exists (select 1 from source_discovery.source_state
                                                  where delivery = 'youtube' and status = 'accepted')
        then (select extract(epoch from now() - max(i.discovered_at)) / 3600 from intelligence.items i
              join intelligence.sources s on s.id = i.source_id
              where s.name = 'BOHUN feeds (A1SD)' and i.raw_data->>'collector' = 'a5tc-youtube-v1') end""",
    "poll_error_share": """select count(*) filter (where error is not null and error <> 'robots')::float
        / nullif(count(*), 0) from source_discovery.feed_poll where polled_at > now() - interval '6 hours'""",
}
DATA_LIMITS = {"feed_item_hours": (4, "новости лент"), "youtube_hours": (26, "ролики YouTube")}
ERROR_SHARE = 0.25


def when(text):
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def run_problem(runs, now, hours, name):
    """runs: GitHub runs newest first ({conclusion, status, created_at, html_url}). -> (title, detail) or None."""
    done = [r for r in runs if r.get("status") == "completed" and r.get("conclusion") not in NEUTRAL]
    last_ok = next((when(r["created_at"]) for r in done if r["conclusion"] == "success"), None)
    streak = 0
    for r in done:
        if r["conclusion"] in FAILED:
            streak += 1
        else:
            break
    if streak >= 2:
        return (f"Сбой: {name} — {streak} падения подряд",
                f"Последний запуск: {done[0]['html_url']}\nПоследний успех: {fmt(last_ok)}")
    age = (now - last_ok).total_seconds() / 3600 if last_ok else None
    if age is None or age > hours:
        shown = f"{age:.0f} ч" if age is not None else "нет в последних запусках"
        link = done[0]["html_url"] if done else "запусков нет"
        return (f"Сбой: {name} — нет успешного запуска {shown}",
                f"Срок без успеха: {hours} ч. Последний завершённый запуск: {link}")
    return None


def by_bot(run):
    return run.get("event") == "workflow_dispatch" and (run.get("triggering_actor") or {}).get("login") == BOT


def decide(runs, now, hours, name, repairable=True):
    """runs newest first -> (action, problem). action: ("rerun", run) | ("dispatch",) | None.
    problem: (title, detail, autofix) or None; autofix marks a code fault (a failure the re-run did not cure)."""
    done = [r for r in runs if r.get("status") == "completed" and r.get("conclusion") not in NEUTRAL]
    active = any(r.get("status") in ACTIVE for r in runs)
    newest = done[0] if done else None
    failed = newest is not None and newest["conclusion"] in FAILED
    if (repairable and failed and int(newest.get("run_attempt") or 1) == 1 and not active
            and (now - when(newest["created_at"])).total_seconds() < RERUN_HOURS * 3600):
        return ("rerun", newest), None
    p = run_problem(runs, now, hours, name)
    if failed and int(newest.get("run_attempt") or 1) >= 2 and p is None:
        p = (f"Сбой: {name} — упал и после перезапуска", f"Запуск: {newest['html_url']}")
    if p is None:
        return None, None
    if failed:
        return None, (*p, repairable)
    # no success for too long, and the last finished run did not fail: the task was not started
    window = dt.timedelta(hours=hours)
    tried = any(by_bot(r) and now - when(r["created_at"]) < window for r in runs)
    if repairable and not active and not tried:
        return ("dispatch",), None
    return None, (*p, False)


def data_problems(values):
    out = {}
    for key, (limit, name) in DATA_LIMITS.items():
        v = values.get(key)
        if v is not None and v > limit:
            out["data-" + key] = (f"Сбой: {name} — нет новых {v:.0f} ч", f"Порог: {limit} ч (данные в базе).", False)
    share = values.get("poll_error_share")
    if share is not None and share > ERROR_SHARE:
        out["data-poll-errors"] = (f"Сбой: ошибки опроса лент — {share:.0%} за 6 ч",
                                   f"Порог: {ERROR_SHARE:.0%} опросов с ошибкой (без закрытых robots).", False)
    return out


def fmt(t):
    return t.strftime("%d.%m %H:%M UTC") if t else "нет"


def key_of(issue):
    body = issue.get("body") or ""
    start = body.find("<!-- alert-key: ")
    return body[start + 16:body.find(" -->", start)] if start >= 0 else None


def plan(problems, open_issues):
    """problems: key -> (title, detail[, autofix]).
    -> list of actions: ("open", key, title, detail, autofix) | ("update", issue, title, detail, autofix) |
    ("close", issue). An issue whose problem became a code fault is updated to get the autofix label."""
    by_key = {key_of(i): i for i in open_issues if key_of(i)}
    acts = []
    for key, value in sorted(problems.items()):
        title, detail, fix = (*value, False)[:3]
        issue = by_key.get(key)
        if issue is None:
            acts.append(("open", key, title, detail, fix))
        elif shape(issue.get("title")) != shape(title) or (fix and not has_label(issue, AUTOFIX)):
            acts.append(("update", issue, title, detail, fix))
    for key, issue in sorted(by_key.items()):
        if key not in problems:
            acts.append(("close", issue))
    return acts


def shape(title):
    """A title without its numbers: "нет успешного запуска 18 ч" and "... 19 ч" are one state (08.12: a comment
    every hour on #312 while only the hour count grew)."""
    return re.sub(r"\d+", "#", title or "")


def has_label(issue, name):
    return any((lb.get("name") if isinstance(lb, dict) else lb) == name for lb in issue.get("labels") or [])


def autofix_due(issues, autofix_runs, now, ready):
    """-> issue numbers to hand to the AI: labelled autofix, no attempt on that issue for a day, at most
    AUTOFIX_PER_DAY attempts a day in all, and only when a Claude key exists."""
    if not ready:
        return []
    day = [r for r in autofix_runs if now - when(r["created_at"]) < dt.timedelta(days=1)]
    tried = {r.get("display_title") for r in day}
    room = AUTOFIX_PER_DAY - len(day)
    out = []
    for i in sorted(issues, key=lambda i: i["number"]):
        if room <= 0:
            break
        if has_label(i, AUTOFIX) and f"autofix #{i['number']}" not in tried:
            out.append(i["number"])
            room -= 1
    return out


class GitHub:
    def __init__(self, token, opener=urllib.request.urlopen):
        self.token, self.open = token, opener

    def call(self, method, path, body=None):
        req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None,
                                     headers={"Authorization": "Bearer " + self.token, "User-Agent": UA,
                                              "Accept": "application/vnd.github+json",
                                              "X-GitHub-Api-Version": "2022-11-28"})
        with self.open(req, timeout=30) as r:
            data = r.read()
            return json.loads(data) if data else None

    def runs(self, workflow, title=None):
        data = self.call("GET", f"/repos/{REPO}/actions/workflows/{workflow}/runs?per_page=40")
        runs = data.get("workflow_runs", [])
        if title:
            named = [r for r in runs if (r.get("display_title") or "").startswith(title + " ")]
            # runs from before the run names existed carry the workflow name: then all runs count
            runs = named or runs
        return runs

    def rerun(self, run):
        self.call("POST", f"/repos/{REPO}/actions/runs/{run['id']}/rerun-failed-jobs")

    def dispatch(self, workflow, inputs=None):
        self.call("POST", f"/repos/{REPO}/actions/workflows/{workflow}/dispatches",
                  {"ref": "main", **({"inputs": inputs} if inputs else {})})

    def open_alerts(self):
        return [i for i in self.call("GET", f"/repos/{REPO}/issues?state=open&labels={LABEL}&per_page=100")
                if "pull_request" not in i]

    def ensure_label(self, name=LABEL, color="d73a4a", text="Сбой автономного контура (alerts-watch)"):
        try:
            self.call("POST", f"/repos/{REPO}/labels", {"name": name, "color": color, "description": text})
        except urllib.error.HTTPError as exc:
            if exc.code != 422:  # 422: the label exists
                raise


def telegram(text, opener=urllib.request.urlopen):
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return False
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                                 data=json.dumps({"chat_id": chat, "text": text, "disable_web_page_preview": True}).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": UA})
    try:
        with opener(req, timeout=20):
            return True
    except (urllib.error.URLError, OSError):
        return False


def apply(gh, acts, notify=telegram):
    done = []
    for act in acts:
        if act[0] == "open":
            _, key, title, detail, fix = act
            gh.call("POST", f"/repos/{REPO}/issues", {"title": title, "labels": [LABEL] + ([AUTOFIX] if fix else []),
                                                      "body": f"{detail}\n\n{MARK.format(key)}"})
            notify(f"BOHUN: {title}\n{detail}")
        elif act[0] == "update":
            _, issue, title, detail, fix = act
            gh.call("PATCH", f"/repos/{REPO}/issues/{issue['number']}", {"title": title})
            gh.call("POST", f"/repos/{REPO}/issues/{issue['number']}/comments", {"body": f"{title}\n\n{detail}"})
            if fix and not has_label(issue, AUTOFIX):
                gh.call("POST", f"/repos/{REPO}/issues/{issue['number']}/labels", {"labels": [AUTOFIX]})
        else:
            _, issue = act
            gh.call("POST", f"/repos/{REPO}/issues/{issue['number']}/comments", {"body": "Восстановлено."})
            gh.call("PATCH", f"/repos/{REPO}/issues/{issue['number']}", {"state": "closed", "state_reason": "completed"})
            notify(f"BOHUN: восстановлено — {issue['title'].removeprefix('Сбой: ')}")
        done.append(act[0])
    return done


def read_data():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "collectors", "source_registry", "search"))
    import pg_sync
    out = {}
    with pg_sync.connect() as pg:
        cur = pg.cursor()
        for key, sql in DATA_SQL.items():
            cur.execute(sql)
            row = cur.fetchone()
            out[key] = float(row[0]) if row and row[0] is not None else None
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--drill", action="store_true", help="add a test problem: opens an issue, the next run closes it")
    a = ap.parse_args(argv)
    now = dt.datetime.now(dt.timezone.utc)
    gh = GitHub(os.environ["GITHUB_TOKEN"])
    problems, checked, repaired = {}, [], []
    paused = os.environ.get("INOREADER_CUTOVER_PAUSED") == "true"
    for key, workflow, title, hours, name, inputs in TASKS:
        if key == "inoreader" and paused:
            continue
        action, p = decide(gh.runs(workflow, title), now, hours, name, repairable=inputs is not None)
        checked.append(key)
        try:
            if action and action[0] == "rerun":
                gh.rerun(action[1])
                repaired.append(f"rerun:{key}")
            elif action:
                gh.dispatch(workflow, inputs)
                repaired.append(f"dispatch:{key}")
        except urllib.error.HTTPError as exc:  # a refused repair is reported, never retried in a loop
            p = (f"Сбой: {name} — автопочинка отклонена GitHub ({exc.code})", "Перезапуск или запуск не принят.", False)
        if p:
            problems[key] = p
    try:
        problems.update(data_problems(read_data()))
        checked.append("data")
    except Exception as exc:  # noqa: BLE001 - an unreadable base is itself a problem to report
        problems["data-unreadable"] = ("Сбой: база недоступна для проверки", f"Ошибка: {type(exc).__name__}")
    if a.drill:
        problems["drill"] = ("Проверка оповещения (учебная)", "Учебная тревога: следующий обычный запуск её закроет.")
    gh.ensure_label()
    gh.ensure_label(AUTOFIX, "5319e7", "Починка ИИ: PR ждёт слова владельца (alerts-autofix)")
    done = apply(gh, plan(problems, gh.open_alerts()))
    ready = os.environ.get("AUTOFIX_READY") == "true"
    handed = autofix_due(gh.open_alerts(), gh.runs(AUTOFIX_WORKFLOW) if ready else [], now, ready)
    for number in handed:
        gh.dispatch(AUTOFIX_WORKFLOW, {"issue": str(number)})
    print(json.dumps({"checked": checked, "problems": sorted(problems), "repaired": repaired, "actions": done,
                      "autofix": handed}))


if __name__ == "__main__":
    main()
