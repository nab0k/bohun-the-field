"""Find a company's own website and prove it is hers (B4CE-04, EXP-035 design v0, owner G2 25.11.2026).

197 of 302 cards had no products because no website was known. Order, free first:
1. registries that keep the website: Finland PRH/YTJ (website.url), Norway Brønnøysund (hjemmeside);
2. Wikidata P856 by the QID or LEI (P1278) already in the base;
3. web search (Tavily, Exa, Jina from source_registry.search.providers), one query, directories dropped.

Nothing is accepted without proof read on the site itself (home page plus one legal / imprint / contact page):
(a) the company's register number (SIREN, Y-tunnus, orgnr, VAT, KRS, IČO, UEI...), or
(b) the exact name without the legal form AND the register city.
A registry or Wikidata site needs only the name (the source already ties it to the company).
Every network call goes through `opener` / `search` so tests run offline.
"""
import json
import re
import time
import urllib.error
import unicodedata
import urllib.parse
import urllib.request

from .sources.website import UA, _fetch, allowed, to_text

LEGAL = re.compile(r'\b(gmbh|mbh|ag|kg|co|ohg|se|sas|sasu|sa|sarl|eurl|snc|as|asa|ab|oy|oyj|ltd|limited|plc|llc|inc|'
                   r'incorporated|corp|corporation|company|bv|nv|spa|srl|sl|sp|zoo|s\.?r\.?o|a\.?s|group|holding)\b')
# directories, social networks and registers: never the company's own site
NOT_OWN = ('linkedin.', 'wikipedia.', 'wikidata.', 'facebook.', 'twitter.', 'x.com', 'instagram.', 'youtube.',
           'societe.com', 'pappers.', 'infogreffe.', 'verif.com', 'manageo.', 'northdata.', 'kompass.', 'dnb.com',
           'zoominfo.', 'bloomberg.', 'crunchbase.', 'opencorporates.', 'proff.', 'purehelp.', 'finder.fi',
           'asiakastieto.', 'kauppalehti.', 'firmenwissen.', 'unternehmensregister.', 'handelsregister.', 'cbinsights.',
           'glassdoor.', 'indeed.', 'europa.eu', 'sam.gov', 'usaspending.', 'bizapedia.', 'buzzfile.',
           'dandb.', 'manta.com', 'mapquest.', 'yelp.', 'google.', 'annuaire', 'pagesjaunes.',
           'gulesider.', 'brreg.', 'prh.fi', 'ytj.fi', 'defence-industry.eu',
           'gleif.', 'lei-lookup', 'leilex', 'rocketreach.', 'apollo.io', 'pitchbook.', 'owler.', 'craft.co',
           # probe 25.11: search answers that were never a company's own site
           'tavily.com', 'leadiq.', 'tracxn.', 'gabin.ai', 'aeodirectory.', 'globaldata.', 'govtribe.', 'investing.',
           # dry run 05.12.2026 (Ukrainian companies): directories and startup databases
           'euroquity.', 'dealroom.', 'startupintros.', 'b2match.', 'battlepolicy.', 'drone-directory.', 'robotwar.',
           'yahoo.', 'devex.', 'railmarket.', 'satcatalog.', 'topograph.', 'cleat.ai', 'lightsource.ai',
           'usinenouvelle.', 'gunsweek.', 'spartanat.', 'jth.info', 'interconnect-wiring.', 'maps.apple', 'apple.com',
           'dnb.', 'signalhire.', 'cbinsights.', 'growjo.', 'zippia.', 'comparably.', 'datanyze.', 'theorg.',
           'defensenews.', 'army-technology.', 'naval-technology.', 'airforce-technology.', 'janes.', 'reuters.',
           'businesswire.', 'prnewswire.', 'globenewswire.', 'marketscreener.', 'macrotrends.', 'statista.')
LEGAL_PAGE = re.compile(r'mentions|legal|impressum|imprint|kontakt|contact|about|a-propos|qui-sommes|om-oss|'
                        r'yhteystied|tietoa|company|unternehmen|privacy|confidentialit', re.I)
_LINK = re.compile(r'<a\s[^>]*href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', re.S | re.I)


FOLD = str.maketrans({'ø': 'o', 'Ø': 'O', 'æ': 'ae', 'Æ': 'AE', 'ß': 'ss', 'ł': 'l', 'Ł': 'L', 'đ': 'd', 'œ': 'oe'})


# Ukrainian (and Russian) letters in Latin, so a Cyrillic name and a Cyrillic site are compared at all («Темерланд»,
# «Антонов» became '' before, 05.12.2026); the same text on both sides gives the same spelling.
CYR = str.maketrans({'а': 'a', 'б': 'b', 'в': 'v', 'г': 'h', 'ґ': 'g', 'д': 'd', 'е': 'e', 'є': 'ie', 'ж': 'zh', 'з': 'z',
                     'и': 'y', 'і': 'i', 'ї': 'i', 'й': 'i', 'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p',
                     'р': 'r', 'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh',
                     'щ': 'shch', 'ь': '', 'ю': 'iu', 'я': 'ia', 'ы': 'y', 'э': 'e', 'ё': 'e', 'ъ': '', '’': '', "'": ''})


def norm(s):
    s = str(s or '').lower().translate(CYR).translate(FOLD)
    s = unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9]+', ' ', s)).strip()


def core(name):
    """Name without the legal form: 'Diehl Defence GmbH & Co. KG' -> 'diehl defence'."""
    n = norm(name).replace(' s r o', ' ').replace(' sp z o o', ' ')
    return re.sub(r'\s+', ' ', LEGAL.sub(' ', n)).strip()


def digits(s):
    return re.sub(r'\D', '', str(s or ''))


def home(url):
    u = url if '://' in url else 'https://' + url
    p = urllib.parse.urlsplit(u)
    return f'https://{p.hostname}/' if p.hostname else None


def own(url):
    host = (urllib.parse.urlsplit(url).hostname or '').lower()
    if not host or host == 'x.com' or host.endswith('.x.com') or re.search(r'\.gov(\.[a-z]{2})?$|\.gouv\.', host):
        return False
    return not any(b in host for b in NOT_OWN if b != 'x.com')


def _json(url, opener, timeout=30):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json'})
    with opener(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8', 'replace'))


# --- 1. registries ----------------------------------------------------------------------------------------
def registry(c, opener=urllib.request.urlopen):
    """{'site': url or None, 'ids': [register numbers found]}: the registry's website and numbers for the proof."""
    out = {'site': None, 'ids': []}
    name = c.get('legal_name') or c['name']
    city = norm(c.get('city'))
    try:
        if c['country'] == 'FI':
            d = _json('https://avoindata.prh.fi/opendata-ytj-api/v3/companies?' + urllib.parse.urlencode({'name': name}), opener)
            for x in d.get('companies') or []:
                if any(core(n.get('name')) == core(name) for n in x.get('names') or []):
                    out['ids'].append((x.get('businessId') or {}).get('value'))
                    out['site'] = out['site'] or ((x.get('website') or {}).get('url'))
        elif c['country'] == 'NO':
            nr = digits((c.get('ids') or {}).get('NATIONAL:NO'))
            if nr:
                xs = [_json(f'https://data.brreg.no/enhetsregisteret/api/enheter/{nr}', opener)]
            else:
                d = _json('https://data.brreg.no/enhetsregisteret/api/enheter?' + urllib.parse.urlencode({'navn': name, 'size': 5}), opener)
                xs = (d.get('_embedded') or {}).get('enheter') or []
            for x in xs:
                place = norm((x.get('forretningsadresse') or {}).get('poststed'))
                if core(x.get('navn')) == core(name) and (nr or not city or place == city):
                    out['ids'].append(x.get('organisasjonsnummer'))
                    out['site'] = out['site'] or x.get('hjemmeside')
        elif c['country'] == 'FR':
            d = _json('https://recherche-entreprises.api.gouv.fr/search?' + urllib.parse.urlencode({'q': name, 'per_page': 5}), opener)
            for x in d.get('results') or []:
                if core(x.get('nom_complet')) == core(name) and (not city or norm((x.get('siege') or {}).get('libelle_commune')) == city):
                    out['ids'].append(x.get('siren'))
    except Exception as e:  # noqa: BLE001 — a registry failure only means no help from it
        out['error'] = f'{type(e).__name__}'
    out['ids'] = [i for i in out['ids'] if i]
    return out


# --- 2. Wikidata ------------------------------------------------------------------------------------------
WD_API = 'https://www.wikidata.org/w/api.php?'


WD_UA = 'BOHUN-research/1.0 (+https://github.com/nab0k/bohun-the-field; low volume, non-commercial)'


def _wd(params, opener, tries=2):
    """Wikimedia asks automated clients to name a contact; a 429 / 5xx waits and tries once more."""
    url = WD_API + urllib.parse.urlencode({**params, 'format': 'json'})
    for n in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': WD_UA, 'Accept': 'application/json'})
            with opener(req, timeout=30) as r:
                return json.loads(r.read().decode('utf-8', 'replace'))
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or n == tries - 1:
                raise
            time.sleep(5)


def wikidata(c, opener=urllib.request.urlopen):
    """P856 of the item: by QID, else the item whose LEI (P1278) matches. The entity API, not SPARQL (25.11.2026:
    the query service answered 429 «1 req / min» during an outage). Returns the site, None, or 'error' (a failed
    call: 25.11.2026 Aerovironment lost its Wikidata site to one and was put off for 30 days)."""
    ids = c.get('ids') or {}
    try:
        qid = ids.get('WIKIDATA')
        if not qid and ids.get('LEI'):
            d = _wd({'action': 'query', 'list': 'search', 'srsearch': f'haswbstatement:P1278={ids["LEI"]}'}, opener)
            hits = d.get('query', {}).get('search') or []
            qid = hits[0]['title'] if len(hits) == 1 else None
        if not qid:
            return None
        d = _wd({'action': 'wbgetclaims', 'entity': qid, 'property': 'P856'}, opener)
    except Exception:  # noqa: BLE001
        return 'error'
    sites = [x['mainsnak'].get('datavalue', {}).get('value') for x in d.get('claims', {}).get('P856', [])]
    return next((s for s in sites if s), None)


# --- 3. search --------------------------------------------------------------------------------------------
def query(c):
    return ' '.join(filter(None, [c.get('legal_name') or c['name'], (c.get('city') or '').title(), COUNTRY.get(c['country'], c['country'])]))


COUNTRY = {'FR': 'France', 'DE': 'Germany', 'NO': 'Norway', 'US': 'USA', 'FI': 'Finland', 'PL': 'Poland', 'ES': 'Spain',
           'CZ': 'Czech Republic', 'SE': 'Sweden', 'IT': 'Italy', 'GB': 'United Kingdom', 'EE': 'Estonia', 'AT': 'Austria',
           'BE': 'Belgium', 'NL': 'Netherlands', 'DK': 'Denmark', 'CA': 'Canada', 'UA': 'Ukraine'}


def label(url):
    """Registrable name of the host: 'https://www.lisi-aerospace-am.com/' -> 'lisi-aerospace-am'."""
    host = (urllib.parse.urlsplit(url).hostname or '').lower().removeprefix('www.')
    parts = host.split('.')
    return parts[-3] if len(parts) >= 3 and parts[-2] in ('co', 'com', 'org') else (parts[-2] if len(parts) >= 2 else host)


def domain_is_name(c, url):
    n = core(c.get('legal_name') or c['name'])
    return bool(n) and label(url).replace('-', '') == n.replace(' ', '')


def resembles(c, url):
    """The domain carries a word of the name, or is itself a piece of the name: 'УкрАрмоТех' -> ukrarmo.tech
    (dry run 05.12.2026: the site came fifth and fell off the three candidates)."""
    n = core(c.get('legal_name') or c['name'])
    lab = label(url).replace('-', '')
    words = [w for w in n.split() if len(w) >= 3]
    return any(w in lab for w in words) or (len(lab) >= 4 and lab in n.replace(' ', ''))


def candidates(results, c=None, n=5):
    """Own-looking home pages, those whose domain resembles the name first (probe 25.11: search put
    directories before the company's site)."""
    out = []
    for r in results:
        h = home(r.get('url') or '')
        if h and own(h) and h not in out:
            out.append(h)
    if c:
        out.sort(key=lambda h: 0 if resembles(c, h) else 1)
    return out[:n]


# --- proof ------------------------------------------------------------------------------------------------
def legal_pages(raw, base, n=2):
    host = urllib.parse.urlsplit(base).hostname
    out = []
    for href, anchor in _LINK.findall(raw):
        url = urllib.parse.urljoin(base, href.strip())
        if urllib.parse.urlsplit(url).hostname != host or url in out:
            continue
        if LEGAL_PAGE.search(href + ' ' + re.sub(r'<[^>]+>', ' ', anchor)):
            out.append(url)
    order = ('mentions', 'impressum', 'imprint', 'legal', 'contact', 'kontakt')
    return sorted(out, key=lambda u: next((i for i, k in enumerate(order) if k in u.lower()), 9))[:n]


def read(url, opener):
    """Text of the home page and up to two legal / contact pages; {} when the site does not open."""
    texts, final = [], None
    try:
        if not allowed(url, opener):
            return {'error': 'robots.txt disallows'}
        final, raw = _fetch(url, opener)
        texts.append(to_text(raw))
        for link in legal_pages(raw, final):
            try:
                if allowed(link, opener):
                    texts.append(to_text(_fetch(link, opener)[1]))
            except Exception:  # noqa: BLE001
                pass
    except Exception as e:  # noqa: BLE001
        return {'error': f'{type(e).__name__}: {str(e)[:60]}'}
    return {'url': home(final or url), 'text': ' '.join(texts)}


def proof(c, text, reg_ids, trusted, url=None):
    """Why this site is the company's, or None."""
    t = norm(text)
    flat = digits(text)
    ids = [str(v) for v in (c.get('ids') or {}).values() if v] + [str(i) for i in reg_ids]
    for i in ids:
        d = digits(i)
        if len(d) >= 8 and d in flat and not set(d) <= {'0'}:
            return f'register number {i} on the site'
        if re.fullmatch(r'[A-Z0-9]{12}', i) and re.search(r'[A-Z]', i) and i.lower() in t.replace(' ', ''):
            return f'UEI {i} on the site'
    name = core(c.get('legal_name') or c['name'])
    if not name or len(name) < 3 or f' {name} ' not in f' {t} ':
        return None
    if trusted:
        return 'name on the site; site from the register or Wikidata'
    if url and domain_is_name(c, url):
        return 'name on the site, and the domain is the name'
    city = norm(c.get('city'))
    if city and f' {city} ' in f' {t} ':
        return f'name and city ({c.get("city")}) on the site'
    return None


def find(c, search=None, opener=urllib.request.urlopen, log=lambda *_: None):
    """{'website', 'via', 'proof'} or {'website': None, 'tried': [...]}. search(query) -> [{'url', 'title'}]."""
    tried, errors = [], []
    reg = registry(c, opener)
    if reg.get('error'):
        errors.append(f"register {reg['error']}")
    first = [(reg['site'], 'register', True)] if reg.get('site') else []
    wd = wikidata(c, opener)
    if wd == 'error':
        errors.append('wikidata failed')
    elif wd:
        first.append((wd, 'wikidata', True))
    for url, via, trusted in first:
        h = home(url)
        page = read(h, opener) if h else {'error': 'bad url'}
        why = proof(c, page.get('text', ''), reg['ids'], trusted) if 'text' in page else None
        tried.append({'url': h, 'via': via, 'result': why or page.get('error') or 'no proof on the site'})
        if why:
            return {'website': page['url'], 'via': via, 'proof': why, 'ids': reg['ids'], 'tried': tried}
    if search:
        try:
            results = search(query(c))
            found = candidates(results, c)
            if not found:  # 25.11.2026 Naval Group: «nothing to read» told nothing; the hosts show what search gave
                hosts = [urllib.parse.urlsplit(r.get('url') or '').hostname for r in results]
                tried.append({'via': 'search', 'result': ('no own site among: ' + ', '.join(h for h in hosts if h)[:300])
                              if results else 'search gave no results'})
        except Exception as e:  # noqa: BLE001
            found = []
            errors.append(f'search failed: {type(e).__name__}')
            tried.append({'via': 'search', 'result': f'search failed: {type(e).__name__}'})
        for h in found:
            page = read(h, opener)
            why = proof(c, page.get('text', ''), reg['ids'], False, h) if 'text' in page else None
            tried.append({'url': h, 'via': 'search', 'result': why or page.get('error') or 'no proof on the site'})
            if why:
                return {'website': page['url'], 'via': 'search', 'proof': why, 'ids': reg['ids'], 'tried': tried}
    return {'website': None, 'ids': reg['ids'], 'tried': tried, 'errors': errors}


# --- web search chain -------------------------------------------------------------------------------------
def web_search():
    """Tavily, else Exa, else Jina (keys from the GitHub secrets via source_registry.search.providers); None
    without any key. An empty or failed answer hands the query to the next one."""
    import os
    from collectors.source_registry.search import providers as P
    if not any(os.environ.get(k) for k in ('TAVILY_API_KEY', 'EXA_API_KEY', 'JINA_API_KEY')):
        return None

    def exa(q):
        data = P._post('https://api.exa.ai/search', {'query': q, 'numResults': 5, 'type': 'auto'}, {'x-api-key': P._key('EXA.txt')})
        return [{'url': r.get('url'), 'title': r.get('title')} for r in data.get('results', [])]

    chain = (('tavily', lambda q: P.tavily_api({'query': q, 'max_results': 5})['results']), ('exa', exa),
             ('jina', lambda q: P.jina_search(q)['results']))

    def search(q):
        for _, fn in chain:
            try:
                res = fn(q)
                if res:
                    return res
            except Exception:  # noqa: BLE001
                continue
        return []
    return search


# --- worker step ------------------------------------------------------------------------------------------
TARGETS_SQL = """select c.id, c.name, c.country,
  (select p.claim_value #>> '{}' from companies.profile_claim p where p.company_id = c.id and p.qa_status = 'APPROVED'
     and p.claim_ref = 'b4:legal_name' limit 1) as legal_name,
  (select p.claim_value #>> '{}' from companies.profile_claim p where p.company_id = c.id and p.qa_status = 'APPROVED'
     and p.claim_ref = 'b4:city' limit 1) as city,
  coalesce((select jsonb_object_agg(i.scheme, i.value) from companies.company_identifier i where i.company_id = c.id), '{}'::jsonb) as ids,
  exists (select 1 from companies.profile_claim p where p.company_id = c.id and p.qa_status = 'APPROVED'
          and p.claim_ref = 'b4:level') as has_card
from companies.company c
where (c.website is null or c.website = '') and c.excluded_reason is null
  and not exists (select 1 from companies.website_attempt w where w.company_id = c.id
                  -- not found: again in 30 days; a failed source (error): the next day (25.11.2026)
                  and w.attempted_at > now() - case when w.outcome = 'error' then interval '1 day' else interval '30 days' end
                  and (w.outcome <> 'waiting_for_search'
                       or w.attempted_at >= date_trunc('day', now(), 'UTC')))
  and (exists (select 1 from companies.profile_claim p where p.company_id = c.id and p.qa_status = 'APPROVED'
               and p.claim_ref = 'b4:level')
       or exists (select 1 from companies.mention_link l where l.company_id = c.id))
order by has_card desc,
  (select count(*) from companies.mention_link l where l.company_id = c.id) desc, c.id
limit %(limit)s"""
SEARCHED_TODAY_SQL = """select count(*) as n from companies.website_attempt
where searched and attempted_at >= date_trunc('day', now(), 'UTC')"""
ATTEMPT_SQL = """insert into companies.website_attempt (company_id, outcome, website, via, proof, searched, reason)
values (%(company_id)s, %(outcome)s, %(website)s, %(via)s, %(proof)s, %(searched)s, %(reason)s)"""
# only an empty website is filled: a site someone set is never replaced
SET_SQL = """update companies.company set website = %(website)s, updated_at = now()
where id = %(company_id)s and (website is null or website = '')"""
DAILY_SEARCHES = 30


def run(conn, search=None, limit=4, write=False, daily=DAILY_SEARCHES, opener=urllib.request.urlopen, log=lambda *_: None):
    """One slice. Returns {'outcomes': {...}, 'found': [(company_id, has_card)]}. A failing company never stops it."""
    left = max(0, daily - (conn.execute(SEARCHED_TODAY_SQL).fetchone()['n'] or 0))
    outcomes, found = {}, []
    for c in conn.execute(TARGETS_SQL, {'limit': limit}).fetchall():
        c = dict(c)
        calls = []

        def counted(q):
            calls.append(q)
            return search(q)
        allow = bool(search) and left > 0
        try:
            r = find(c, search=counted if allow else None, opener=opener)
            outcome = 'found' if r['website'] else ('error' if r.get('errors') else 'not_found')
            reason = None if r['website'] else '; '.join(
                [f"{t.get('url') or t.get('via')}: {t['result']}" for t in r['tried']] + r.get('errors', []))[:500] or 'nothing to read'
        except Exception as e:  # noqa: BLE001
            r, outcome, reason = {'website': None}, 'error', f'{type(e).__name__}: {str(e)[:120]}'
        left -= len(calls)
        if outcome == 'not_found' and search and not allow:
            # Defer until the next UTC day so subsequent passes can check other companies.
            outcome = 'waiting_for_search'
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
        log(c['name'], outcome, r.get('website'))
        if write:
            conn.execute(ATTEMPT_SQL, {'company_id': c['id'], 'outcome': outcome, 'website': r.get('website'),
                                       'via': r.get('via'), 'proof': r.get('proof'), 'searched': bool(calls), 'reason': reason})
            if r.get('website'):
                conn.execute(SET_SQL, {'company_id': c['id'], 'website': r['website']})
        if r.get('website'):
            found.append((c['id'], c['has_card']))
    outcomes['searches_left_today'] = max(0, left)
    return {'outcomes': outcomes, 'found': found}
