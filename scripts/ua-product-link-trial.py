"""Dry run of the Ukrainian product link (EXP-036, D-20261203-UA-PRODUCT-LINK): MoD codification news -> items ->
maker's own website. Writes nothing to the database; the table goes to a JSON file (workflow artifact, short
retention). The log shows counts only (public repository)."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collectors.companies import ua_brand as U  # noqa: E402
from collectors.companies import ua_product_link as L  # noqa: E402
from collectors.companies import website_finder as W  # noqa: E402
from collectors.companies.sources import mod_codification as M  # noqa: E402


def items_from_news(pause):
    urls = M.news_urls(M.fetch(M.SITEMAP))
    items, failed = {}, 0
    for u in urls:
        try:
            r = M.parse(u, M.fetch(u))
        except Exception:  # noqa: BLE001
            failed += 1
            continue
        for n in r['items']:
            key = L.variants(n)[0]
            if key in items or (not L.distinctive(n) and not r['kind']):
                continue
            items[key] = {'name': n, 'kind': r['kind'], 'aliases': r['aliases'].get(n, []), 'mod_url': u,
                          'mod_date': r['date']}
        time.sleep(pause)
    return urls, list(items.values()), failed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--items', type=int, default=60)
    ap.add_argument('--searches', type=int, default=150)
    ap.add_argument('--out', default='ua-product-link-trial.json')
    a = ap.parse_args()
    search = W.web_search()
    if search is None:
        sys.exit('no search key')
    used = [0]

    def capped(q):
        if used[0] >= a.searches:
            return []
        used[0] += 1
        return search(q)
    urls, items, failed = items_from_news(1.0)
    print(f'news {len(urls)}, unreadable {failed}, items {len(items)}')
    rows, links = [], []
    for it in items[:a.items]:
        t = time.time()
        try:
            r = L.link(it, capped)
        except Exception as e:  # noqa: BLE001
            r = {'decision': 'error', 'reason': type(e).__name__}
        rows.append({**it, 'decision': r['decision'], 'company': r.get('company'), 'website': r.get('website'),
                     'page': r.get('page'), 'maker': r.get('maker') or r.get('maker_named'),
                     'reason': (r.get('reason') or '')[:300], 'seconds': round(time.time() - t)})
        links.append({**it, **r})
    cards = U.cards(links)
    plan = {}
    if os.environ.get('SUPABASE_DB_PASSWORD'):  # read only: which brands are in the base already
        import psycopg
        from psycopg.rows import dict_row
        from collectors.companies.pg_store import connect_params
        with psycopg.connect(**connect_params(), autocommit=True, row_factory=dict_row) as conn:
            plan = {c['domain']: action for c, _, action in U.plan(conn, cards)}
    card_rows = [{'company': c['name'], 'website': c['website'], 'level': f"{c['level']} {c['confidence']} {c['rule']}",
                  'items': [i['name'] for i in c['items']], 'pages': [i['page'] for i in c['items']],
                  'action': plan.get(c['domain'], 'not_checked'),
                  'claims': [x['ref'] for x in U.payload(c, 'dry_run', 'dry_run')['claims']]} for c in cards]
    Path(a.out).write_text(json.dumps({'news': len(urls), 'items': len(items), 'searches': used[0], 'rows': rows, 'cards': card_rows},
                                      ensure_ascii=False, indent=1))
    count = {}
    for r in rows:
        count[r['decision']] = count.get(r['decision'], 0) + 1
    print(f'checked {len(rows)}, searches {used[0]}, decisions {count}, '
          f'maker named {sum(1 for r in rows if r["maker"])}, cards {len(card_rows)}, '
          f'actions {sorted((r["action"] for r in card_rows))}')


if __name__ == '__main__':
    main()
