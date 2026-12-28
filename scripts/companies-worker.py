#!/usr/bin/env python3
"""Company worker: one short pass of all the company work, started every 20 minutes (owner 23.11.2026: «нам не
нужна привязка к ночам или дням, нужно просто постоянно работать … сначала крупные компании, но параллельно — всё,
что в новостях и сигналах, синтезах»).

One pass, inside --minutes:
1. new companies from the mentions not settled yet (rules, the free model chain for up to --model unclear names);
3c. in the time left, a slice of the large public lists: EDF participants, TED defence awards since 2016, US DoD prime recipients,
    Prozorro defence awards (EXP-036 lane 2, owner 01.12.2026); new companies are candidates with an award signal;
2. LEI / Wikidata for companies without a register route (route step, a slice);
2b. websites for carded companies without one (registers, Wikidata, then a web search, at most 30 a day; EXP-035);
    the ones found are refilled first in step 3, so their products come in the same pass;
2d. Ukrainian defence media (Defense Express, АрміяInform, «Оборонка», «Мілітарний» one request a pass): a few articles not read yet; the companies they
    name get a defence media signal, new Ukrainian makers become candidates (EXP-036, owner 05.12.2026); step 2c
    takes them first;
2c. brand profiles: a few companies without a card from a defence association or exhibition are triangulated
    (website, country, legal entity of the site, products; EXP-036 DESIGN v4, owner 04.12.2026); fills the gaps of
    the base and writes a brand profile (b4p:, not exported to the site yet);
3. cards: the queue of refresh.py — named in the news / signals / syntheses after the last check first (larger
   first), then the large companies, then the overdue by status; carded ones in refresh mode, candidates with a
   route through the autofill;
3b. contracts of US and Canadian companies (USAspending, Open Government Canada; EXP-035), a slice;
4. EDF project details; then, if anything changed, the cards and the news companies go to the site (published at
   once, D-20261123-COMPANY-CARDS-AUTOPUBLISH);
5. the daily metric.
A failing step never stops the next one. Counts only in the log."""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from collectors.companies import autofill as A  # noqa: E402
from collectors.companies import brand_step as Bp  # noqa: E402
from collectors.companies import contracts as K  # noqa: E402
from collectors.companies import discovery as X  # noqa: E402
from collectors.companies import lists as L  # noqa: E402
from collectors.companies import products as P  # noqa: E402
from collectors.companies import refresh as F  # noqa: E402
from collectors.companies import route as Rt  # noqa: E402
from collectors.companies import ua_media as Um  # noqa: E402
from collectors.companies import website_finder as Wf  # noqa: E402
from collectors.companies.pg_store import connect_params  # noqa: E402


def chain_ask(chain):
    def ask(text):
        last = None
        for p in chain:
            try:
                return P.ask(text, p)
            except Exception as e:  # noqa: BLE001
                last = e
        raise last
    return ask


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--minutes', type=int, default=15)
    ap.add_argument('--contracts', type=int, default=6, help='US / Canadian companies to check for contracts per pass')
    ap.add_argument('--lists', type=float, default=4.0, help='at most these minutes for the large public lists (0 = off)')
    ap.add_argument('--model', type=int, default=40)
    ap.add_argument('--route', type=int, default=25)
    ap.add_argument('--websites', type=int, default=4, help='companies to look for a website per pass')
    ap.add_argument('--media', type=int, default=4, help='Ukrainian defence media articles to read per pass (0 = off)')
    ap.add_argument('--brands', type=int, default=3, help='companies to triangulate for a brand profile per pass (0 = off)')
    ap.add_argument('--out', default='cards', help='directory for the export parts')
    ap.add_argument('--hours', type=int, default=3, help='export the cards and news companies changed in the last N hours')
    ap.add_argument('--write', action='store_true')
    a = ap.parse_args()
    import psycopg
    from psycopg.rows import dict_row
    start, today = time.monotonic(), date.today()
    left = lambda: a.minutes - (time.monotonic() - start) / 60  # noqa: E731
    report, changed = {'write': a.write}, False
    run = 'worker ' + datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
    chain = A.model_chain(os.environ)
    quiet = lambda *m: None  # noqa: E731
    with psycopg.connect(**connect_params(), row_factory=dict_row, autocommit=True) as conn:
        try:  # 1. new companies
            mentions = conn.execute(X.NEW_MENTIONS_SQL).fetchall()[:400]
            decisions = X.plan(mentions, conn.execute(X.COMPANIES_SQL).fetchall())
            if a.model and chain and mentions:
                report['model'] = X.classify_unsure(decisions, chain_ask(chain), {m['id']: m.get('context') or '' for m in mentions},
                                                    limit=a.model, log=quiet)
            if a.write and decisions:
                with conn.cursor() as cur:
                    cur.executemany(X.REVIEW_SQL, [dict(d, run=run, model_country=d.get('model_country') or None)
                                                   for d in decisions])
                w = X.write(conn, decisions, run, conn.execute(X.COMPANIES_SQL).fetchall(), log=quiet)
                report['discovery'] = w
                changed = changed or bool(w.get('created'))
        except Exception as e:  # noqa: BLE001
            report['discovery_error'] = type(e).__name__
        try:  # 2. routes
            report['route'] = Rt.run(conn, write=a.write, limit=a.route, minutes=max(1, min(4, left() * 0.25)))['outcomes']
        except Exception as e:  # noqa: BLE001
            report['route_error'] = type(e).__name__
        found = []
        try:  # 2b. websites
            if a.websites:
                s = Wf.run(conn, search=Wf.web_search(), limit=a.websites, write=a.write, log=quiet)
                report['websites'], found = s['outcomes'], s['found']
        except Exception as e:  # noqa: BLE001
            report['websites_error'] = type(e).__name__
        try:  # 2d. Ukrainian defence media (before 2c: the companies it names are profiled first)
            if a.media and left() > 10:
                s = Um.run(conn, ask=Um.free_ask(os.environ), limit=a.media, write=a.write, today=today, log=quiet,
                           minutes=max(1, min(2.0, left() * 0.12)))
                report['ua_media'] = {k: s[k] for k in ('articles', 'kept', 'signals', 'created', 'errors')}
                changed = changed or bool(s.get('created'))
        except Exception as e:  # noqa: BLE001
            report['ua_media_error'] = type(e).__name__
        try:  # 2c. brand profiles (a country or a Polish number found here gives step 3 a register route)
            if a.brands and left() > 9:
                search, products, gate = Bp.tools(os.environ)
                s = Bp.run(conn, search, products, gate, limit=a.brands, write=a.write, today=today, log=quiet,
                           minutes=max(1, min(2.5, left() * 0.15)))
                report['brands'] = {k: s[k] for k in ('outcomes', 'tiers', 'base', 'claims', 'searches')}
        except Exception as e:  # noqa: BLE001
            report['brands_error'] = type(e).__name__
        try:  # 3. cards
            rows = conn.execute(F.DUE_SQL).fetchall()
            refresh_ids, fill_ids = F.plan(rows, 400, today)
            if a.write and found:  # a new website: the card is filled again at once (products)
                refresh_ids = [i for i, card in found if card] + [i for i in refresh_ids if i not in {x for x, _ in found}]
                fill_ids = [i for i, card in found if not card] + [i for i in fill_ids if i not in {x for x, _ in found}]
            report['due'] = {'refresh': len(refresh_ids), 'fill': len(fill_ids)}
            # keep 4 minutes for the contracts step and 3 for EDF and the site (25.11.2026: once the cards really
            # run, they would otherwise use the whole pass)
            budget = max(1.0, left() - 7)
            # candidates (the news ones lead the list) get most of the pass; carded ones the rest
            fill_min = budget * (0.7 if refresh_ids else 1.0)
            if fill_ids:
                s = A.run(conn, os.environ, limit=len(fill_ids), write=a.write, minutes=max(1, fill_min),
                          log=quiet, only=fill_ids, scheduled=True)
                report['fill'] = s.get('outcomes')
                report['due']['fill_taken'] = s.get('chosen')  # 01.12.2026: due but never taken stayed invisible
                changed = changed or bool((s.get('outcomes') or {}).get('written'))
            if refresh_ids and left() > 8:
                s = A.run(conn, os.environ, limit=len(refresh_ids), write=a.write, minutes=max(1, left() - 7),
                          log=quiet, only=refresh_ids, refresh=True)
                report['refresh'] = s.get('outcomes')
                changed = changed or any((s.get('outcomes') or {}).get(k) for k in ('refreshed', 'products_added'))
        except Exception as e:  # noqa: BLE001
            report['cards_error'] = type(e).__name__
        try:  # 3b. contracts (US, Canada)
            if a.contracts and left() > 5:
                s = K.run(conn, limit=a.contracts, write=a.write, today=today, log=quiet, minutes=max(1, min(4, left() - 4)))
                report['contracts'] = s['outcomes']
                changed = changed or any(k.startswith(('written', 'refreshed', 'card_made', 'withdrawn')) for k in s['outcomes'])
        except Exception as e:  # noqa: BLE001
            report['contracts_error'] = type(e).__name__
        try:  # 3c. large public lists, in the time the cards left (01.12.2026: placed first, they took the
            # fill step's minutes: 3 attempts instead of dozens); own store, so only in write mode
            if a.write and a.lists > 0 and left() > 5:
                from collectors.companies.pg_store import PgStore
                from collectors.companies.sources.http import JsonHttp
                store = PgStore()  # own connection: it sets its own search_path
                try:
                    report['lists'] = L.run(store, JsonHttp(pause=0.3), minutes=min(a.lists, left() - 4.5),
                                              start=L.turn())
                finally:
                    store.db.close()
                changed = changed or L.changed(report['lists'])
        except Exception as e:  # noqa: BLE001
            report['lists_error'] = type(e).__name__
        try:  # 5. metric
            m = F.metric(conn.execute(F.DUE_SQL).fetchall(), today)
            report['on_time_share'] = round(m['on_time'] / m['total'], 3) if m['total'] else None
            if a.write:
                conn.execute(F.METRIC_SQL, {**m, 'tiers': json.dumps(m['tiers'])})
        except Exception as e:  # noqa: BLE001
            report['metric_error'] = type(e).__name__
    py = sys.executable
    if a.write:  # 4. EDF details, then the export when something changed
        r = subprocess.run([py, str(ROOT / 'scripts/companies-edf-details.py'), '--write'], capture_output=True, text=True)
        out_lines = [l.strip() for l in (r.stdout or '').splitlines() if l.strip()]
        err_lines = [l.strip() for l in (r.stderr or '').splitlines() if l.strip()]
        edf = out_lines[-1] if (r.returncode == 0 and out_lines) else f'failed (rc={r.returncode}): {(err_lines[-1] if err_lines else "no output")}'
        report['edf'] = edf[:200]
        try:
            changed = changed or json.loads(edf).get('claims_enriched', 0) > 0
        except ValueError:
            pass
    if changed:
        r = subprocess.run([py, str(ROOT / 'scripts/company-cards-export.py'), a.out, str(a.hours)], capture_output=True, text=True)
        out_lines = [l.strip() for l in (r.stdout or '').splitlines() if l.strip()]
        err_lines = [l.strip() for l in (r.stderr or '').splitlines() if l.strip()]
        report['export'] = (out_lines[-1] if (r.returncode == 0 and out_lines) else f'failed (rc={r.returncode}): {(err_lines[-1] if err_lines else "no output")}')[:200]
    else:
        for old in Path(a.out).glob('part-*.b64') if Path(a.out).is_dir() else []:
            old.unlink()
    report['minutes'] = round((time.monotonic() - start) / 60, 1)
    text = json.dumps(report, indent=1)
    print(text)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
            f.write('## Company worker\n\n```\n' + text + '\n```\n')


if __name__ == '__main__':
    main()
