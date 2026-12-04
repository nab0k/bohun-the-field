"""Trial of the two-tier card by triangulation (EXP-036 DESIGN v3, owner G3 03.12.2026 «Yes, build and run»).

100 companies without a card and without an official signal, that have an association or exhibition page: 50 with
a website in the base, 50 without; spread evenly over the associations. Reads the base, writes nothing. The table
goes to a JSON file (workflow artifact, 3 days); the log shows counts only (public repository).
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collectors.companies import autofill as A  # noqa: E402
from collectors.companies import triangulate as T  # noqa: E402
from collectors.companies import website_finder as W  # noqa: E402
from collectors.companies.card_run import card  # noqa: E402
from collectors.companies.pg_store import connect_params  # noqa: E402
from collectors.companies.sources.website import read_site  # noqa: E402

CITED = "(('grant','A'),('tender_award','A'),('tender_award','C'),('contract','A'))"
POOL_SQL = f"""with carded as (select distinct company_id from companies.profile_claim
  where claim_ref = 'b4:level' and qa_status = 'APPROVED'),
pool as (select c.id, c.name, c.country, c.website, coalesce(c.website, '') <> '' as has_site,
  (select regexp_replace(s.url, '^https?://(www\\.)?([^/]+).*$', '\\2') from companies.signal s
   where s.company_id = c.id and s.type in ('association', 'exhibition') order by s.id limit 1) as body
  from companies.company c
  where c.excluded_reason is null and c.id not in (select company_id from carded)
    and exists (select 1 from companies.signal s where s.company_id = c.id and s.type in ('association', 'exhibition'))
    and not exists (select 1 from companies.signal s where s.company_id = c.id and (s.type, s.layer) in {CITED}
                    and s.url like 'https://%%'))
select * from (select p.*, row_number() over (partition by has_site, body order by md5(id || %(seed)s)) as rn
               from pool p) x order by has_site desc, rn, body"""
SIGNALS_SQL = """select company_id, type, layer, url from companies.signal where company_id = any(%(ids)s) order by id"""
IDS_SQL = """select company_id, jsonb_object_agg(scheme, value) as ids from companies.company_identifier
where company_id = any(%(ids)s) group by company_id"""
MENTIONS_SQL = """select company_id, count(*) as n from companies.mention_link where company_id = any(%(ids)s)
group by company_id"""


def pick(rows, n):
    with_site = [r for r in rows if r['has_site']][:n // 2]
    without = [r for r in rows if not r['has_site']][:n - len(with_site)]
    return with_site + without


def main():
    import psycopg
    from psycopg.rows import dict_row
    ap = argparse.ArgumentParser()
    ap.add_argument('--n', type=int, default=100)
    ap.add_argument('--searches', type=int, default=100)
    ap.add_argument('--minutes', type=int, default=100)
    ap.add_argument('--seed', default='triangulate-1')
    ap.add_argument('--out', default='triangulate-trial.json')
    a = ap.parse_args()
    with psycopg.connect(**connect_params(), autocommit=True, row_factory=dict_row) as conn:
        sample = pick(conn.execute(POOL_SQL, {'seed': a.seed}).fetchall(), a.n)
        ids = [r['id'] for r in sample]
        sig, idn, men = {}, {}, {}
        for r in conn.execute(SIGNALS_SQL, {'ids': ids}).fetchall():
            sig.setdefault(r['company_id'], []).append(r)
        for r in conn.execute(IDS_SQL, {'ids': ids}).fetchall():
            idn[r['company_id']] = r['ids']
        for r in conn.execute(MENTIONS_SQL, {'ids': ids}).fetchall():
            men[r['company_id']] = r['n']
    search = W.web_search()
    chain = A.model_chain(os.environ)

    def products(c, site):
        got = A.products_for({'name': c['name'], 'country': c.get('country')}, read_site(site), chain) or {}
        return got.get('kept') or []

    def gate(c, ident, kept):
        got = card({'id': c['id'], 'name': c['name'], 'country': c.get('country'), 'website': c.get('website')},
                    ident, sig.get(c['id'], []), {'kept': kept, 'rejected': [], 'provider': None})
        return {'gate': got['gate'], 'level': got['level']}
    budget, rows, started = {'left': a.searches, 'searches': 0}, [], time.monotonic()
    for s in sample:
        if time.monotonic() - started > a.minutes * 60:
            break
        c = {'id': s['id'], 'name': s['name'], 'country': s['country'], 'website': s['website'], 'ids': idn.get(s['id'], {})}
        t = time.time()
        try:
            row = T.examine(c, sig.get(s['id'], []), men.get(s['id'], 0), search, products=products, budget=budget,
                            gate=gate)
        except Exception as e:  # noqa: BLE001
            row = {'id': s['id'], 'name': s['name'], 'tier': 'error', 'missing': [type(e).__name__]}
        row.update(sample='with site' if s['has_site'] else 'without site', body=s['body'], seconds=round(time.time() - t))
        rows.append(row)
    count = lambda key, val, rr=rows: sum(1 for r in rr if r.get(key) == val)  # noqa: E731
    with_site = [r for r in rows if r['sample'] == 'with site']
    summary = {
        'checked': len(rows), 'searches': budget['searches'],
        'tiers': {t: count('tier', t) for t in ('full_card', 'brand_profile', 'missing', 'error')},
        'levels': {lv: count('level', lv) for lv in sorted({str(r.get('level')) for r in rows})},
        'website_found_without_site': sum(1 for r in rows if r['sample'] == 'without site' and r.get('website')),
        'legal_name_with_site': sum(1 for r in with_site if r.get('legal_name')),
        'numbers_only_with_site': sum(1 for r in with_site if not r.get('legal_name') and r.get('register_numbers')),
        'register_matched': sum(1 for r in rows if (r.get('register') or {}).get('decision') == 'matched'),
        'country_found': sum(1 for r in rows if r.get('country')),
        'other_entity_named': sum(1 for r in rows if r.get('other_entity')),
        'third_party_page_source': sum(1 for r in rows if any(x.startswith('page:') for x in r.get('sources') or [])),
        'ac1_profiles_ge_40': count('tier', 'brand_profile') + count('tier', 'full_card') >= 40,
        'ac2_legal_ge_25_of_50': sum(1 for r in with_site if r.get('legal_name')) >= 25,
        'ac4_no_email': '@' not in json.dumps(rows),
    }
    Path(a.out).write_text(json.dumps({'summary': summary, 'rows': rows}, ensure_ascii=False, indent=1))
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
