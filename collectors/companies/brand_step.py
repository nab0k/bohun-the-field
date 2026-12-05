"""Brand profile step of the worker (EXP-036 DESIGN v4; owner 04.12.2026 «B: плюс профили брендов»).

Companies without a card, found through a defence association or exhibition, are triangulated (triangulate.examine)
a few per pass. What a pass writes:
  * the base: a missing website (the company's name is on it), a missing country (two agreeing votes), a Polish KRS /
    NIP from the site's legal page. The usual route and card steps then make a full card where a register confirms the
    legal entity; their gate is unchanged;
  * a brand profile (tier `brand_profile`: own site + country + one independent source): claims `b4p:*` with the
    note 'B4BP ...'. The site export takes only 'B4CE-04%' claims, so nothing is shown before the site is changed.
    A newer profile replaces the older one; a full card replaces the profile (autofill).
No people, no e-mails, no address or city. One attempt row per company and pass in companies.brand_attempt.
"""
import json
import time
from datetime import date

from . import autofill as A
from . import triangulate as T

RETRY_DAYS = 60
# Web searches a day, like the website step (website_finder.DAILY_SEARCHES): the free search quota is shared
# (05.12.2026: 3 a pass every 20 minutes would be about 200 a day). Without searches left only companies with a
# website in the base are taken.
DAILY_SEARCHES = 30
SEARCHED_TODAY_SQL = """select count(*) as n from companies.brand_attempt
where searched and attempted_at >= date_trunc('day', now(), 'UTC')"""
WITH_SITE = "and coalesce(c.website, '') <> ''"
NOTE = 'B4BP brand profile auto {day}: built by triangulation (EXP-036 DESIGN v4), no register identity'
CARDED = """select company_id from companies.profile_claim where claim_ref = 'b4:level' and qa_status = 'APPROVED'"""
# the attempt filter is added only when the table exists (Postgres checks every relation of a query when planning
# it, so «to_regclass(...) is null or ...» failed before the migration, dry run 04.12.2026)
RECENT_SQL = """and not exists (select 1 from companies.brand_attempt a where a.company_id = c.id
       and a.attempted_at > now() - make_interval(days => %(retry)s))"""
CANDIDATES_SQL = f"""select c.id, c.name, c.country, c.website from companies.company c
where c.excluded_reason is null
  and c.id not in ({CARDED})
  and exists (select 1 from companies.signal s where s.company_id = c.id and s.type in ('association', 'exhibition'))
  {{recent}}
  {{site}}
order by (select max(m.created_at) from companies.mention_link m where m.company_id = c.id) desc nulls last, md5(c.id)
limit %(limit)s"""
SIGNALS_SQL = """select company_id, type, layer, url from companies.signal where company_id = any(%(ids)s) order by id"""
IDS_SQL = """select company_id, jsonb_object_agg(scheme, value) as ids from companies.company_identifier
where company_id = any(%(ids)s) group by company_id"""
MENTIONS_SQL = """select company_id, count(*) as n from companies.mention_link where company_id = any(%(ids)s)
group by company_id"""
WEBSITE_SQL = """update companies.company set website = %(website)s, updated_at = now()
where id = %(co)s and coalesce(website, '') = ''"""
COUNTRY_SQL = """update companies.company set country = %(country)s, updated_at = now() where id = %(co)s and country is null"""
INSERT_ID_SQL = """insert into companies.company_identifier (scheme, value, company_id, source, observed_at)
values (%(scheme)s, %(value)s, %(co)s, %(source)s, now()) on conflict (scheme, value) do nothing"""
SUPERSEDE_SQL = """update companies.profile_claim set qa_status = 'REJECTED', updated_at = now(),
  review_note = review_note || ' | replaced by the brand profile of ' || %(day)s
where company_id = %(co)s and qa_status = 'APPROVED' and claim_ref like 'b4p:%%'"""
ATTEMPT_SQL = """insert into companies.brand_attempt (company_id, run, outcome, tier, level, reason, searched)
values (%(co)s, %(run)s, %(outcome)s, %(tier)s, %(level)s, %(reason)s, %(searched)s)"""
# Polish numbers open the register route of autofill (queue.route: KRS, or NIP as NATIONAL:PL)
ID_SCHEMES = {'PL_KRS': 'KRS', 'PL_NIP': 'NATIONAL:PL'}
KIND = {'association': 'association_listing', 'page': 'third_party_listing', 'linkedin (search result)': 'search_result'}


def candidates_sql(attempts, site_only=False):
    return CANDIDATES_SQL.replace('{recent}', RECENT_SQL if attempts else '').replace('{site}', WITH_SITE if site_only else '')


def base_changes(c, row):
    """What goes into the base for one company: {'website', 'country', 'ids': [(scheme, value)]}."""
    out = {'website': None, 'country': None, 'ids': []}
    # a site found here goes into the base only with a profile or a full card: alone it is not checked enough
    # (dry run 05.12.2026: «Viasat» -> viasat.com.ua, «Rolls-Royce» -> the motor cars newsroom)
    if row.get('website') and row.get('website_via') != 'base' and not c.get('website') and \
            row.get('tier') in ('brand_profile', 'full_card'):
        out['website'] = row['website']
    if row.get('country') and not c.get('country') and row.get('country_how') != 'base':
        out['country'] = row['country']
    if row.get('country') == 'PL':
        out['ids'] = [(ID_SCHEMES[k], T.digits_of(v)) for k, v in (row.get('register_numbers') or {}).items()
                      if k in ID_SCHEMES]
    return out


def profile(c, row, run):
    """Brand profile claims and their sources (same format as autofill.payload) or None if the row is no profile."""
    if row.get('tier') != 'brand_profile' or not str(row.get('website') or '').startswith('https://'):
        return None
    co, sources, claims = c['id'], [], []

    def src(ref, title, url, kind):
        sources.append({'company_id': co, 'ref': ref, 'title': title, 'url': url, 'kind': kind})
        return ref

    def claim(ref, path, value, assessment, srcs):
        claims.append({'company_id': co, 'ref': ref, 'path': path, 'value': value, 'assessment': assessment, 'srcs': srcs})

    site = src('b4p:site', 'Company website', row['website'], 'company_website')
    ev = [src(f'b4p:ev:{n}', e['label'], e['url'], KIND.get(e['label'].split(':')[0], 'third_party_listing'))
          for n, e in enumerate(row.get('evidence') or [], 1) if e['url'] != row['website']]
    claim('b4p:tier', '/brand_profile/tier', {'tier': 'brand_profile', 'level': row.get('level'),
          'defence_body': row.get('defence_body'), 'sources': row.get('sources'), 'run': run},
          'inferred_needs_review', ev + [site])
    claim('b4p:website', '/identity/website', row['website'], 'company_claim', [site])
    claim('b4p:country', '/identity/country', {'country': row['country'], 'how': row.get('country_how')},
          'inferred_needs_review', [site] + ev)
    if row.get('legal_name'):
        claim('b4p:legal_name', '/identity/legal_name_on_site', row['legal_name'], 'company_claim', [site])
    if row.get('register_numbers'):
        claim('b4p:numbers', '/identity/numbers_on_site', row['register_numbers'], 'company_claim', [site])
    if row.get('other_entity'):
        claim('b4p:group', '/identity/group_entity_on_site', row['other_entity'], 'company_claim', [site])
    pages = {}
    for n, p in enumerate([p for p in row.get('products') or [] if p.get('quote')], 1):
        if p['url'] not in pages:
            pages[p['url']] = src(f'b4p:page:{len(pages) + 1}', 'Company website', p['url'], 'company_website')
        claim(f'b4p:prod{n}', '/products/-', {k: p[k] for k in ('name', 'kind', 'specialized', 'quote', 'url')},
              'company_claim', [pages[p['url']]])
    keys = [(s['ref'], s['url']) for s in sources]
    assert len(keys) == len(set(keys)) and len({x['ref'] for x in claims}) == len(claims), 'duplicate source or claim'
    assert all(str(s['url']).startswith('https://') for s in sources), 'source without https'
    assert '@' not in json.dumps(claims), 'an e-mail in a brand profile'
    return {'sources': sources, 'claims': claims}


def tools(env):
    """(search, products, gate) of the worker: the web search chain, products from the site with the free model
    chain, the spider's own gate (card_run.card) giving the card level."""
    from . import website_finder as W
    from .card_run import card
    from .sources.website import read_site
    chain = A.model_chain({k: v for k, v in env.items() if k != 'GEMINI_API_KEY'})  # free models only (no paid key)

    def products(c, site):
        return (A.products_for({'name': c['name'], 'country': c.get('country')}, read_site(site), chain) or {}).get('kept') or []

    def gate(c, ident, kept):
        got = card({'id': c['id'], 'name': c['name'], 'country': c.get('country'), 'website': c.get('website')}, ident,
                   c.get('signals') or [], {'kept': kept, 'rejected': [], 'provider': None})
        return {'gate': got['gate'], 'level': got['level']}
    return W.web_search(), products, gate


def run(conn, search=None, products=None, gate=None, limit=3, write=False, minutes=2.0, today=None, log=print,
        examine=T.examine, trace=None, daily=DAILY_SEARCHES):
    """One slice. conn: psycopg connection with dict rows (autocommit). Returns the summary (counts only);
    trace: a list that gets {row, base, profile} per company (the dry run's artifact, never the public log)."""
    today, started = today or date.today(), time.monotonic()
    run_label = f'B4BP auto {today.isoformat()}'
    note = NOTE.format(day=today.isoformat())
    attempts = conn.execute("select to_regclass('companies.brand_attempt') is not null as ok").fetchone()['ok']
    left = max(0, daily - (conn.execute(SEARCHED_TODAY_SQL).fetchone()['n'] or 0)) if attempts else limit
    left = min(left, limit)
    rows = conn.execute(candidates_sql(attempts, site_only=left == 0), {'retry': RETRY_DAYS, 'limit': limit}).fetchall()
    ids = [r['id'] for r in rows]
    sig, idn, men = {}, {}, {}
    if ids:
        for r in conn.execute(SIGNALS_SQL, {'ids': ids}).fetchall():
            sig.setdefault(r['company_id'], []).append(dict(r))
        idn = {r['company_id']: r['ids'] for r in conn.execute(IDS_SQL, {'ids': ids}).fetchall()}
        men = {r['company_id']: r['n'] for r in conn.execute(MENTIONS_SQL, {'ids': ids}).fetchall()}
    summary = {'run': run_label, 'chosen': len(rows), 'outcomes': {}, 'tiers': {}, 'base': {'website': 0, 'country': 0, 'ids': 0},
               'claims': 0, 'searches': 0}
    budget = {'left': left, 'searches': 0}
    for r in rows:
        if time.monotonic() - started > minutes * 60:
            break
        c = {'id': r['id'], 'name': r['name'], 'country': r['country'], 'website': r['website'], 'ids': idn.get(r['id'], {}),
             'signals': sig.get(r['id'], [])}
        before = budget['searches']
        try:
            row = examine(c, sig.get(r['id'], []), men.get(r['id'], 0), search, products=products, budget=budget, gate=gate)
            changes, data = base_changes(c, row), profile(c, row, run_label)
            if trace is not None:
                trace.append({'row': row, 'base': changes, 'profile': data})
            outcome = 'profile' if data else ('base_only' if changes['website'] or changes['country'] or changes['ids'] else 'nothing')
            if write:
                with conn.transaction():
                    if changes['website']:
                        conn.execute(WEBSITE_SQL, {'website': changes['website'], 'co': c['id']})
                    if changes['country']:
                        conn.execute(COUNTRY_SQL, {'country': changes['country'], 'co': c['id']})
                    for scheme, value in changes['ids']:
                        conn.execute(INSERT_ID_SQL, {'scheme': scheme, 'value': value, 'co': c['id'],
                                                     'source': f'{run_label}: legal page of {row["website"]}'})
                    if data:
                        conn.execute(SUPERSEDE_SQL, {'co': c['id'], 'day': today.isoformat()})
                        conn.execute(A.WRITE_SQL, {'j': json.dumps(data, ensure_ascii=False), 'day': today.isoformat(), 'note': note})
                    if attempts:
                        conn.execute(ATTEMPT_SQL, {'co': c['id'], 'run': run_label, 'outcome': outcome, 'tier': row.get('tier'),
                                                   'level': row.get('level'), 'reason': ', '.join(row.get('missing') or [])[:300],
                                                   'searched': budget['searches'] > before})
            for k in ('website', 'country'):
                summary['base'][k] += bool(changes[k])
            summary['base']['ids'] += len(changes['ids'])
            summary['claims'] += len(data['claims']) if data else 0
            summary['tiers'][row.get('tier')] = summary['tiers'].get(row.get('tier'), 0) + 1
        except Exception as e:  # noqa: BLE001 — one company never stops the step
            outcome = 'error'
            log(f"{c['id']} -> error {type(e).__name__}")
            if write and attempts:
                try:
                    conn.execute(ATTEMPT_SQL, {'co': c['id'], 'run': run_label, 'outcome': 'error', 'tier': None, 'level': None,
                                               'reason': type(e).__name__, 'searched': budget['searches'] > before})
                except Exception:  # noqa: BLE001
                    pass
        summary['outcomes'][outcome] = summary['outcomes'].get(outcome, 0) + 1
    summary['searches'] = budget['searches']
    return summary
