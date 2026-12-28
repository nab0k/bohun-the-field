"""Automatic admission of pilot syntheses to the feed (D-20261030-AUTO-ADMISSION): no owner step.

For each held pilot synthesis (HOLD owner_review or run_limit, generator kb-pilot|…):
1. code checks: the parts the code wrote (context, policy direction, supply chain) come from verified rows; every
   number in the parts a model wrote (headline, what happened, bigger picture, why it matters) must be in the sources;
2. a free reviewer checks model-written sentences against the sources and every context and supply-chain line
   against the event in the original news;
3. self-correction: a rejected sentence is replaced by the reviewer's fix when the fix passes the number check and a
   second review; otherwise the sentence is dropped. Rejected background lines are dropped without rewriting,
   and surviving prose is reviewed again against the remaining evidence;
4. decision: PUBLISH when the reviewer finds the brief relevant to the defence or dual-use industry (the pilot does
   not filter news before research, D-20261029-EXP028-COST; the feed does), the headline stands, "what happened" and "why it matters" keep text, at most half of the
   sentences were dropped, the story is not already in the feed and the run's limit is not reached; otherwise HOLD
   with the reasons. A changed text becomes version 2; nothing is edited in place.
Free providers only; when none answers, the synthesis stays held and the next run retries it.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

from ..synthesis.contracts import canonical, sha
from .extract import WEAK_JUDGES
from .pilot import clean_signal_marker, is_non_english, numbers_in, strip_inline_refs
from .publish import clean_sources, headline_of
from .prompts import REVIEW_SCHEMA, REVIEW_SYSTEM

RULES = "auto-admission-v2"
MODEL_SECTIONS = ("what_happened", "bigger_picture", "why_it_matters")
BACKGROUND_SECTIONS = ("context", "supply_chain")
CODE_SECTIONS = ("policy_direction", *BACKGROUND_SECTIONS)
MAX_DROP_SHARE = 0.5
MAX_PUBLISH = 30
MAX_REVIEW = 60
FIRST_PASS_LIMIT = 5
SOURCE_CHARS = 6000
SENTENCE = re.compile(r"(?<=[a-z0-9)%”\"'])[.!?]\s+(?=[A-Z“\"'])")


def sentences(text):
    out = []
    for line in (text or "").split("\n"):
        out += [s.strip() for s in SENTENCE.split(line.strip()) if s.strip()]
    return out


def numbers_ok(sentence, source_numbers):
    return all(n in source_numbers for n in numbers_in(sentence))


def review_items(version):
    """Numbered prose sentences and whole background lines; n = 0 is the headline."""
    items = [(0, "headline", version["headline"])]
    for section in MODEL_SECTIONS:
        for s in sentences(version.get(section)):
            items.append((len(items), section, s))
    for section in BACKGROUND_SECTIONS:
        for line in (version.get(section) or "").splitlines():
            if line.strip():
                items.append((len(items), section, line.strip()))
    return items


def review_packet(sources_text, version, items):
    database = "\n".join(version.get(s) or "" for s in CODE_SECTIONS if version.get(s))
    return {"sources": sources_text[:SOURCE_CHARS], "database": database[:3000],
            "sentences": [{"n": n, "section": sec, "text": t} for n, sec, t in items]}


def verdicts_of(answer, items, require_relevance):
    if not isinstance(answer, dict) or (require_relevance and type(answer.get("defence_relevant")) is not bool):
        return None
    verdicts = answer.get("verdicts")
    if not isinstance(verdicts, list) or not verdicts:
        return None
    expected = {n for n, _, _ in items}
    background = {n for n, section, _ in items if section in BACKGROUND_SECTIONS}
    by_number = {}
    for verdict in verdicts:
        if not isinstance(verdict, dict):
            return None
        n = verdict.get("n")
        if type(n) is not int or n not in expected or n in by_number or type(verdict.get("ok")) is not bool:
            return None
        fix = verdict.get("fix")
        if fix is not None and not isinstance(fix, str):
            return None
        by_number[n] = verdict
    if any(type(by_number.get(n, {}).get("event_relevant")) is not bool for n in background):
        return None
    return by_number


def relevant_background(verdict):
    return verdict.get("ok") is True and verdict.get("event_relevant") is True


def corrected(items, verdicts, source_numbers):
    """Sentences kept as they are, fixes to re-check, and n of the dropped ones."""
    keep, fixes, dropped = {}, {}, []
    for n, sec, text in items:
        v = verdicts.get(n)
        if sec in BACKGROUND_SECTIONS:
            if relevant_background(v or {}):
                keep[n] = text
            else:
                dropped.append(n)
        elif v and v.get("ok") is True and numbers_ok(text, source_numbers):
            keep[n] = text
        elif v and (v.get("fix") or "").strip() and numbers_ok(v["fix"], source_numbers) and len(v["fix"]) >= 20:
            fixes[n] = v["fix"].strip()
        else:
            dropped.append(n)
    return keep, fixes, dropped


def rebuild(version, items, texts):
    """The version with only the accepted sentences (texts: n → sentence)."""
    out = dict(version)
    out["headline"] = headline_of(texts.get(0, ""))
    for section in MODEL_SECTIONS:
        joined = " ".join(texts[n] for n, sec, _ in items if sec == section and n in texts) or None
        if joined:
            joined = strip_inline_refs(joined)
        if section == "bigger_picture" and joined:
            joined = clean_signal_marker(joined)
        out[section] = joined
    for section in BACKGROUND_SECTIONS:
        out[section] = "\n".join(texts[n] for n, sec, _ in items if sec == section and n in texts) or None
    retained_context = set((out["context"] or "").splitlines())
    out["context_sources"] = [
        source for source in version.get("context_sources") or []
        if isinstance(source, dict) and source.get("line") in retained_context
    ]
    out["why_it_matters"] = out["why_it_matters"] or ""
    out["sources"] = clean_sources(version.get("sources"))
    return out


def has_non_english_background(version):
    for section in BACKGROUND_SECTIONS:
        for line in (version.get(section) or "").splitlines():
            if is_non_english(line):
                return True
    return False


def decide(version, items, texts, already_in_feed, published_so_far, max_publish=MAX_PUBLISH, relevant=True):
    reasons = [] if relevant else ["not_defence_relevant"]
    if has_non_english_background(version):
        reasons.append("non_english_background")
    if not version.get("sources"):
        reasons.append("no_real_source")
    if not texts.get(0):
        reasons.append("headline_unsupported")
    # Check the final rebuilt payload, not the pre-correction source version.
    # A reviewer can drop every sentence in a mandatory section while leaving
    # the original version populated. Such a payload must remain HOLD.
    if not (version.get("what_happened") or "").strip():
        reasons.append("what_happened_empty")
    if not (version.get("why_it_matters") or "").strip():
        reasons.append("why_it_matters_empty")
    prose = [n for n, sec, _ in items if sec not in BACKGROUND_SECTIONS]
    if sum(n not in texts for n in prose) > MAX_DROP_SHARE * len(prose):
        reasons.append("too_many_unsupported")
    if not (version.get("context") or version.get("supply_chain") or version.get("policy_direction")):
        reasons.append("no_background")
    if already_in_feed:
        reasons.append("story_already_in_feed")
    if not reasons and published_so_far >= max_publish:
        reasons.append("run_limit")
    return ("PUBLISH" if not reasons else "HOLD"), reasons


def ask_reviewer(cheap, packet, items, max_output, require_relevance=False):
    request = cheap.request(REVIEW_SYSTEM, packet, REVIEW_SCHEMA, max_output=max_output, step="review")
    request["accept_answer"] = lambda answer: verdicts_of(answer, items, require_relevance) is not None
    result = cheap.free_many([request], exclude=[WEAK_JUDGES])[0]
    if result[0] != "ok":
        return None
    _, answer, info = result
    provider = info.get("model")
    if not provider or provider in WEAK_JUDGES:
        return None  # a weak judge never publishes (run 41132169743)
    verdicts = verdicts_of(answer, items, require_relevance)
    if verdicts is None:
        return None
    return verdicts, provider, answer.get("defence_relevant")


def review(cheap, sources_text, version, items):
    """Two review rounds with fixes; returns (texts n → sentence, provider, stats) or None if nobody answered."""
    packet = review_packet(sources_text, version, items)
    first = ask_reviewer(cheap, packet, items, max_output=4000, require_relevance=True)
    if first is None:
        return None  # incomplete relevance coverage leaves the draft eligible for another run
    verdicts, provider, relevant = first
    background = {n: text for n, sec, text in items if sec in BACKGROUND_SECTIONS}
    retained = [text for n, text in background.items() if relevant_background(verdicts[n])]
    # Numbers from rejected background must not support any other part of the summary.
    policy = (version.get("policy_direction") or "")[:3000]
    source_numbers = set(numbers_in("\n".join([packet["sources"], policy, *retained])))
    keep, fixes, dropped = corrected(items, verdicts, source_numbers)
    fixed = 0
    removed_background = len(retained) != len(background)
    recheck = dict(fixes)
    if removed_background:
        recheck.update((n, text) for n, text in keep.items() if n not in background)
    if recheck:
        again = [(n, sec, recheck[n]) for n, sec, _ in items if n in recheck]
        reviewed_version = rebuild(version, items, keep)
        second = ask_reviewer(cheap, review_packet(sources_text, reviewed_version, again), again, max_output=4000)
        if second is None and removed_background:
            return None  # surviving prose must be reviewed without the discarded evidence
        checked = second[0] if second else {}
        for n, _, text in again:
            if checked.get(n, {}).get("ok") is True:
                keep[n] = text
                fixed += n in fixes
            else:
                keep.pop(n, None)
                dropped.append(n)
    return keep, provider, {"sentences": len(items), "fixed": fixed, "dropped": len(set(dropped)),
                            "relevant": relevant}


def held(cur, limit, skip_ids=()):
    cur.execute("""SELECT s.id, s.event_id, v.version, v.headline, v.what_happened, v.context, v.policy_direction,
                          v.bigger_picture, v.supply_chain, v.why_it_matters, v.sources, v.context_sources,
                          EXTRACT(EPOCH FROM (now() - a.decided_at))
                     FROM knowledge.synthesis s
                     JOIN knowledge.synthesis_version v ON v.synthesis_id = s.id AND v.version = s.active_version
                     JOIN knowledge.synthesis_admission a ON a.synthesis_id = s.id AND a.version = s.active_version
                    WHERE a.decision = 'HOLD' AND NOT s.is_hidden
                      AND ('owner_review' = ANY(a.reason_codes) OR a.reason_codes = ARRAY['run_limit'])
                      AND v.generator LIKE 'kb-pilot|%%'
                      AND NOT (s.id = ANY(%s))
                 ORDER BY CASE WHEN a.reason_codes = ARRAY['run_limit'] THEN 0 ELSE 1 END,
                          CASE WHEN a.reason_codes = ARRAY['run_limit'] THEN a.decided_at END,
                          s.id DESC LIMIT %s""", (list(skip_ids), limit))
    keys = ("headline", "what_happened", "context", "policy_direction", "bigger_picture", "supply_chain",
            "why_it_matters", "sources", "context_sources")
    return [{"synthesis_id": r[0], "event_id": r[1], "version": r[2], "v": dict(zip(keys, r[3:-1])),
             "hold_seconds": int(r[-1]) if r[-1] is not None else None}
            for r in cur.fetchall()]


def sources_text(cur, event_id):
    cur.execute("""SELECT i.title, left(i.raw_data->'content_capture'->>'text', 3000)
                     FROM knowledge.event_document d JOIN intelligence.items i ON i.id = d.item_id
                    WHERE d.event_id = %s ORDER BY i.published_at, i.id""", (event_id,))
    return "\n\n".join((t or "") + "\n" + (b or "") for t, b in cur.fetchall())


def in_feed(cur, event_id):
    """True when an item of this event (or a reprint of it) is already behind a published synthesis."""
    cur.execute("""SELECT EXISTS (
                     SELECT 1 FROM knowledge.event_document d
                       JOIN knowledge.item_embedding e ON e.item_id = d.item_id
                       JOIN knowledge.item_embedding e2 ON e2.origin_item_id = e.origin_item_id
                       JOIN knowledge.event_document d2 ON d2.item_id = e2.item_id AND d2.event_id <> d.event_id
                       JOIN knowledge.synthesis s2 ON s2.event_id = d2.event_id AND NOT s2.is_hidden
                       JOIN knowledge.synthesis_admission a2 ON a2.synthesis_id = s2.id AND a2.version = s2.active_version
                      WHERE d.event_id = %s AND a2.decision = 'PUBLISH' AND a2.public_release)""", (event_id,))
    return cur.fetchone()[0]


def write(cur, row, new, decision, reasons, provider, run_ref):
    sid, old = row["synthesis_id"], row["version"]
    changed = any((new.get(k) or None) != (row["v"].get(k) or None)
                  for k in ("headline", "sources") + MODEL_SECTIONS + BACKGROUND_SECTIONS)
    version = old
    if changed and decision == "PUBLISH":  # a held text is not stored: only the decision and its reasons

        version = old + 1
        cur.execute("""INSERT INTO knowledge.synthesis_version (synthesis_id, version, headline, what_happened, context,
                         policy_direction, bigger_picture, supply_chain, why_it_matters, sources, context_sources, content_hash,
                         origin, generator) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,'machine',%s)""",
                    (sid, version, new["headline"], new["what_happened"], new["context"], new["policy_direction"],
                     new["bigger_picture"], new["supply_chain"], new["why_it_matters"],
                     json.dumps(new["sources"], ensure_ascii=False),
                     json.dumps(new.get("context_sources") or [], ensure_ascii=False),  # the line links stay (v21)
                     sha(canonical({k: v for k, v in new.items() if k != "context_sources"})),
                     RULES + "|" + (provider or "") + "|" + (run_ref or "local")))
        cur.execute("""INSERT INTO knowledge.synthesis_admission (synthesis_id, version, decision, reason_codes,
                         rules_version, checker, public_release, published_at)
                       VALUES (%s,%s,%s,%s,%s,'auto-admission',%s, CASE WHEN %s THEN now() END)""",
                    (sid, version, decision, reasons, RULES, decision == "PUBLISH", decision == "PUBLISH"))
        cur.execute("UPDATE knowledge.synthesis SET active_version = %s WHERE id = %s", (version, sid))
    else:
        cur.execute("""UPDATE knowledge.synthesis_admission SET decision = %s, reason_codes = %s, rules_version = %s,
                         public_release = %s, published_at = CASE WHEN %s THEN now() END, decided_at = now()
                       WHERE synthesis_id = %s AND version = %s""",
                    (decision, reasons, RULES, decision == "PUBLISH", decision == "PUBLISH", sid, version))
    return version


def run(conn, cheap, limit=MAX_REVIEW, max_publish=MAX_PUBLISH, run_ref=None, dry_run=False, skip_ids=()):
    stats = {"rules": RULES, "held": 0, "published": 0, "kept_held": 0, "no_reviewer": 0, "missing_source_text": 0,
             "fixed": 0, "dropped": 0, "reasons": {}, "published_ids": [], "dry_run": dry_run}
    with conn.cursor() as cur:
        rows = held(cur, limit, skip_ids)
    stats["held"] = len(rows)
    stats["attempted_ids"] = [row["synthesis_id"] for row in rows]
    stats["oldest_hold_seconds"] = max(
        (row["hold_seconds"] for row in rows if row["hold_seconds"] is not None), default=None
    )
    for row in rows:
        with conn.cursor() as cur:
            text = sources_text(cur, row["event_id"])
            if not text.strip():
                stats["missing_source_text"] += 1
                stats["no_reviewer"] += 1
                continue
            items = review_items(row["v"])
            result = review(cheap, text, row["v"], items)
            if result is None:
                stats["no_reviewer"] += 1
                continue  # stays eligible for the next run
            texts, provider, rs = result
            stats["fixed"] += rs["fixed"]
            stats["dropped"] += rs["dropped"]
            new = rebuild(row["v"], items, texts)
            decision, reasons = decide(new, items, texts, in_feed(cur, row["event_id"]), stats["published"],
                                       max_publish, rs["relevant"])
            for r in reasons:
                stats["reasons"][r] = stats["reasons"].get(r, 0) + 1
            if not dry_run:
                write(cur, row, new, decision, reasons, provider, run_ref)
        if dry_run:
            conn.rollback()
        else:
            conn.commit()
        if decision == "PUBLISH":
            stats["published"] += 1
            stats["published_ids"].append(row["synthesis_id"])
        else:
            stats["kept_held"] += 1
    return stats


def read_first_pass(path, run_ref):
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(receipt, dict) or receipt.get("run_ref") != run_ref:
        return None
    ids, published = receipt.get("attempted_ids"), receipt.get("published")
    if not isinstance(ids, list) or not all(type(sid) is int and sid > 0 for sid in ids):
        return None
    if len(set(ids)) != len(ids) or len(ids) > FIRST_PASS_LIMIT:
        return None
    if type(published) is not int or not 0 <= published <= len(ids):
        return None
    return ids, published


def write_first_pass(path, run_ref, attempted_ids, published):
    with path.open("x", encoding="utf-8") as file:
        file.write(canonical({"run_ref": run_ref, "attempted_ids": attempted_ids, "published": published}))


def main(argv=None):
    from ..synthesis.live import connect
    from .free import FreeModel
    from .gemini import Gemini, Ledger
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--run-ref", default=os.environ.get("GITHUB_RUN_ID"))
    parser.add_argument("--no-dossier-write", action="store_true", help="dry run: decide and print, write nothing")
    passes = parser.add_mutually_exclusive_group()
    passes.add_argument("--first-pass", type=Path, help="review the first five and save a runner-local receipt")
    passes.add_argument("--after-pass", type=Path, help="use the remaining review and publication allowances")
    args, _ = parser.parse_known_args(argv)  # the workflow passes the pilot's flags too
    if (args.first_pass or args.after_pass) and (not args.run_ref or args.no_dossier_write):
        parser.error("two-pass admission requires a run reference and writes")
    max_publish = args.limit if args.limit and args.limit <= MAX_PUBLISH else MAX_PUBLISH
    review_limit = MAX_REVIEW
    skip_ids, prior_published = [], 0
    if args.first_pass:
        review_limit = FIRST_PASS_LIMIT
        max_publish = min(max_publish, FIRST_PASS_LIMIT)
    if args.after_pass:
        prior = read_first_pass(args.after_pass, args.run_ref)
        if prior is None:
            print("KB_ADMIT_RESULT " + canonical({"stop": "FIRST_PASS_RECEIPT_MISSING_OR_INVALID"}))
            return 1
        skip_ids, prior_published = prior
        review_limit -= len(skip_ids)
        max_publish -= prior_published
    cheap = FreeModel(Gemini(None, Ledger(), request_only=True), paid=False)
    if not cheap.enabled:
        if args.first_pass:
            write_first_pass(args.first_pass, args.run_ref, [], 0)
        print("KB_ADMIT_RESULT " + canonical({"stop": "NO_FREE_PROVIDER"}))
        return 1
    with connect() as conn:
        stats = run(conn, cheap, limit=review_limit, max_publish=max_publish, run_ref=args.run_ref,
                    dry_run=args.no_dossier_write, skip_ids=skip_ids)
    attempted_ids = stats.pop("attempted_ids")
    if args.first_pass:
        write_first_pass(args.first_pass, args.run_ref, attempted_ids, stats["published"])
    stats["prior_published"] = prior_published
    stats["free"] = cheap.stats
    if not (stats["published"] or stats["kept_held"]) and stats["no_reviewer"] > stats["missing_source_text"]:
        stats["stop"] = "NO_USABLE_REVIEW"
    print("KB_ADMIT_RESULT " + canonical(stats))
    return int("stop" in stats)


if __name__ == "__main__":
    sys.exit(main())
