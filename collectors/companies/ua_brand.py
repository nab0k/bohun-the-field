"""Ukrainian brand card from a codified item (EXP-036, D-20261203-UA-BRAND-CARD, D-20261203-UA-PRODUCT-LINK).

Input: links of ua_product_link (item of a Ministry of Defence codification news -> the maker's own website that
names it). One card per website: brand name, legal entity «not disclosed» (wartime; a legal entity found later
takes priority), a «MoD codification» programme per item (layer B, link to the news; signal type registry_code, the schema has no
«codification» type), the item as a product with
the company page, level by level.classify (government names the item, the company's site links it: supported).
No address, no city, no people (Ukraine rule). Nothing is written here except by `write`, which the caller runs
only with the owner's permission.
"""
import json
import re
import urllib.parse

from .autofill import WRITE_SQL
from .level import classify
from .normalize import name_norm
from .store import new_company_id

NOTE = 'B4CE-04 ua_brand'
MOD = 'Ministry of Defence of Ukraine'
# a quote of the company page must not carry a place (Ukraine rule): a quote with one is replaced by the item name
PLACE = re.compile(r'\b(?:вул|вулиц|просп|м\.|місто|street|str\.|avenue|київ|kyiv|kiev|харків|kharkiv|львів|lviv|'
                   r'дніпр|dnipro|одес|odesa|odessa|запоріж|zaporizh|миколаїв|mykolaiv|полтав|poltava|черкас|cherkasy|'
                   r'вінниц|vinnyts|житомир|zhytomyr|чернігів|chernihiv|суми|sumy|луцьк|lutsk|рівне|rivne|тернопіл|'
                   r'ternopil|ужгород|uzhhorod|франківськ|frankivsk|хмельницьк|khmelnytsk|кропивницьк|kropyvnytsk|'
                   r'чернівц|chernivtsi|херсон|kherson|область|oblast|region)', re.I)


def domain(url):
    return (urllib.parse.urlsplit(url or '').hostname or '').lower().removeprefix('www.')


def safe_quote(quote, item):
    q = re.sub(r'\s+', ' ', quote or '').strip()
    return item if not q or PLACE.search(q) else q[:240]


def cards(links):
    """links: rows {name, kind, aliases, mod_url, mod_date, decision, company, website, page, quote}; only 'linked'
    rows are used. One card per website domain, items in the order of the news."""
    by_site = {}
    for r in links:
        if r.get('decision') != 'linked' or not str(r.get('page') or '').startswith('https://') \
                or not str(r.get('mod_url') or '').startswith('https://'):
            continue
        by_site.setdefault(domain(r['website']), []).append(r)
    out = []
    for dom, rows in by_site.items():
        claims = [{'kind': 'product', 'specialized': True, 'documented': True, 'source': 'government', 'named': True,
                   'linked_by': 'self', 'group': 'mod_codification'} for _ in rows]
        lvl = classify(claims, entity_resolved=False)
        out.append({'domain': dom, 'name': rows[0]['company'], 'website': rows[0]['website'], 'country': 'UA',
                    'level': lvl['level'], 'confidence': lvl['confidence'], 'rule': lvl['rule'],
                    'explanation': lvl['explanation'], 'items': rows})
    return out


def payload(card, company_id, run):
    """Sources and claims in the format of autofill.payload (WRITE_SQL)."""
    sources, claims = [], []

    def src(ref, title, url, kind):
        if not any(s['ref'] == ref for s in sources):
            sources.append({'company_id': company_id, 'ref': ref, 'title': title, 'url': url, 'kind': kind})
        return ref

    def claim(ref, path, value, assessment, srcs):
        claims.append({'company_id': company_id, 'ref': ref, 'path': path, 'value': value, 'assessment': assessment,
                       'srcs': srcs})
    home = src('b4:site', 'Company website', card['website'], 'company_website')
    claim('b4:brand', '/identity/brand', {'brand': card['name'], 'website': card['website'],
          'legal_entity': 'not_disclosed', 'why': 'wartime: the ministry does not name the maker'},
          'company_claim', [home])
    lvl_srcs, pages = [], {}
    for n, it in enumerate(card['items'], 1):
        mod = src(f'b4:ev:{n}', f'{MOD}: codification news', it['mod_url'], 'government_record')
        claim(f'b4:prog{n}', '/programmes/-', {'kind': 'mod_codification', 'ref': it['name'], 'counterpart': MOD,
              'date': it.get('mod_date'), 'defence_buyer': False, 'layer': 'B', 'url': it['mod_url']},
              'cross_source', [mod])
        if it['page'] not in pages:
            pages[it['page']] = src(f'b4:page:{len(pages) + 1}', 'Company website', it['page'], 'company_website')
        claim(f'b4:prod{n}', '/products/-', {'name': it['name'], 'kind': it.get('kind'), 'specialized': True,
              'quote': safe_quote(it.get('quote'), it['name']), 'url': it['page']}, 'company_claim', [pages[it['page']]])
        lvl_srcs += [mod, pages[it['page']]]
    claim('b4:level', '/classification/defence_level', {'level': card['level'], 'confidence': card['confidence'],
          'rule': card['rule'], 'explanation': card['explanation'] + '; item named by the ministry, tied to the company '
          'by its own website', 'ignored': [], 'classifier': 'collectors/companies/level.py', 'run': run},
          'cross_source', sorted(set(lvl_srcs)))
    claim('b4:empty', '/gaps', {'technologies': 'not_assessed', 'financials': 'not_assessed',
          'relationships': 'not_assessed', 'defence_revenue_share': 'unknown', 'products': 'assessed',
          'notes': ['legal entity: not disclosed (wartime)']}, 'inferred_needs_review', [home])
    bad = [s['ref'] for s in sources if not str(s['url']).startswith('https://')]
    assert not bad, f'source without https: {bad}'
    return {'sources': sources, 'claims': claims}


FIND_SQL = """select c.id, exists (select 1 from companies.profile_claim p where p.company_id = c.id
  and p.claim_ref = 'b4:level' and p.qa_status = 'APPROVED') as carded
from companies.company c where c.excluded_reason is null and (
  lower(regexp_replace(coalesce(c.website, ''), '^https?://(www\\.)?([^/]+).*$', '\\2')) = %(dom)s
  or exists (select 1 from companies.company_identifier i where i.company_id = c.id and i.scheme = 'UA_BRAND'
             and i.value = %(dom)s)
  or (c.name_norm = %(nn)s and c.country = 'UA'))
order by carded desc, c.created_at limit 1"""
INSERT_SQL = """insert into companies.company (id, name, name_norm, country, website, status, flags, created_at, updated_at)
values (%(id)s, %(name)s, %(nn)s, 'UA', %(web)s, 'candidate', '["ua_brand", "from_mod_codification"]'::jsonb, now(), now())"""
IDENT_SQL = """insert into companies.company_identifier (scheme, value, company_id, source, observed_at)
values ('UA_BRAND', %(dom)s, %(co)s, 'mod_codification', now()) on conflict do nothing"""
SIGNAL_SQL = """insert into companies.signal (company_id, type, layer, counterpart, signal_date, url)
select %(co)s, 'registry_code', 'B', %(mod)s, %(date)s::date, %(url)s
where not exists (select 1 from companies.signal where company_id = %(co)s and type = 'registry_code' and url = %(url)s)"""
WEBSITE_SQL = """update companies.company set website = %(web)s, updated_at = now()
where id = %(co)s and (website is null or website = '')"""


def plan(conn, card_list):
    """[(card, company_id or None, action)]: new / attach / skip_carded (a carded company is not touched)."""
    out = []
    for c in card_list:
        row = conn.execute(FIND_SQL, {'dom': c['domain'], 'nn': name_norm(c['name'])}).fetchone()
        if row and row['carded']:
            out.append((c, row['id'], 'skip_carded'))
        else:
            out.append((c, row['id'] if row else None, 'attach' if row else 'new'))
    return out


def write(conn, card_list, run, day, log=print):
    """One transaction: company (new or found), UA_BRAND identifier, codification signals, card claims."""
    done = {'new': 0, 'attach': 0, 'skip_carded': 0}
    with conn.transaction():
        for c, co, action in plan(conn, card_list):
            done[action] += 1
            if action == 'skip_carded':
                continue
            if co is None:
                co = new_company_id()
                conn.execute(INSERT_SQL, {'id': co, 'name': c['name'], 'nn': name_norm(c['name']), 'web': c['website']})
            else:
                conn.execute(WEBSITE_SQL, {'co': co, 'web': c['website']})
            conn.execute(IDENT_SQL, {'dom': c['domain'], 'co': co})
            for it in c['items']:
                conn.execute(SIGNAL_SQL, {'co': co, 'mod': MOD, 'date': it.get('mod_date'), 'url': it['mod_url']})
            conn.execute(WRITE_SQL, {'j': json.dumps(payload(c, co, run), ensure_ascii=False), 'note': f'{NOTE} {run}',
                                     'day': day})
    log(json.dumps(done))
    return done
