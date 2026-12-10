"""Two-tier company card by triangulation (EXP-036 DESIGN v3; owner G1-G3 03.12.2026, D01-D04 of the brainstorm).

The spider's gate needs a legal entity from a register and an official signal; 4 417 companies had neither. Here
each company gets five independent steps, none of them blocks the others:
  1. who it is: sources already in the base (association / exhibition page, news mention, tender, register ids);
  2. website: the base; the association member / exhibitor page (an external link that looks like the company);
     one web search. A site counts only when the company's name is on the site itself;
  3. country: the base; else two agreeing votes of the member page, the site's legal page, the domain and the
     association's home country (CADSI has foreign members, so the association alone never decides);
  4. legal entity from the site's legal page (Impressum, legal notice, privacy, contact): legal name with its legal
     form and register numbers; a free register (NO, FR, FI, CZ, PL) confirms it;
  5. products of the site (products.extract, verified quotes); LinkedIn only as a search result title, never opened.
Tiers (D01): full card (register identity + the spider's gate) / brand profile (own site + country + one independent
source) / missing. Level of a brand profile (D02, D04): candidate when the company is in a defence association or
at a defence exhibition AND its own site shows a specialized military product; one membership alone stays L0.
No people are kept (no contact names, no e-mails); Ukraine: no address, no city.
Every network call goes through `opener` / `search` / `extract` so tests run offline.
"""
import re
import urllib.parse
import urllib.request
from collections import Counter

from . import website_finder as W
from .sources.website import _fetch, allowed, to_text

# Defence industry associations and exhibitions (D04: membership of one = a defence exhibition), host -> home country.
DEFENCE_BODIES = {
    'defenceandsecurity.ca': 'CA', 'soff.se': 'SE', 'aiad.it': 'IT', 'teknologiateollisuus.fi': 'FI', 'aobp.cz': 'CZ',
    'adsgroup.org.uk': 'GB', 'bdsv.eu': 'DE', 'nidv.eu': 'NL', 'wko.at': 'AT', 'firmen.wko.at': 'AT',
    'polskasafe.gov.pl': 'PL', 'polishdefenceindustry.gov.pl': 'PL', 'bedex.brussels': 'BE', 'enforcetac.com': None,
    'idsf.io': None, 'eurosatory.com': None, 'dsei.co.uk': None, 'idexuae.ae': None, 'advantageaustria.org': 'AT',
    'bvmw.de': 'DE', 'pisb.pl': 'PL', 'dwt-sgw.de': 'DE',
}
TLD = {'se': 'SE', 'it': 'IT', 'cz': 'CZ', 'uk': 'GB', 'ca': 'CA', 'fi': 'FI', 'pl': 'PL', 'de': 'DE', 'nl': 'NL',
       'no': 'NO', 'fr': 'FR', 'at': 'AT', 'be': 'BE', 'dk': 'DK', 'es': 'ES', 'pt': 'PT', 'ee': 'EE', 'lt': 'LT',
       'lv': 'LV', 'ch': 'CH', 'ua': 'UA', 'sk': 'SK', 'hu': 'HU', 'ro': 'RO', 'bg': 'BG', 'gr': 'GR', 'ie': 'IE',
       'il': 'IL', 'au': 'AU', 'nz': 'NZ', 'jp': 'JP', 'kr': 'KR', 'tr': 'TR', 'si': 'SI', 'hr': 'HR', 'lu': 'LU'}
COUNTRY_WORDS = {
    'SE': r'sweden|sverige', 'IT': r'italy|italia', 'CZ': r'czech republic|czechia|česká republika|ceska republika',
    'GB': r'united kingdom|england|scotland|wales', 'CA': r'canada', 'FI': r'finland|suomi', 'PL': r'poland|polska',
    'DE': r'germany|deutschland', 'NL': r'netherlands|nederland', 'NO': r'norway|norge', 'FR': r'france',
    'AT': r'austria|österreich', 'BE': r'belgium|belgique|belgië', 'DK': r'denmark|danmark', 'ES': r'spain|españa',
    'US': r'united states|u\.s\.a\.|\busa\b', 'UA': r'ukraine|україна', 'CH': r'switzerland|schweiz|suisse',
}
# External links of member pages that are never a member's own site (association networks, partners, services).
NOT_MEMBER_SITE = ('confindustria.', 'asd-europe.', 'edfnetwork.', 'nato.int', 'webarchiv.', 'publi.cz', 'bsky.app',
                   'flickr.', 'eda.europa', 'ec.europa', 'gov.', 'cookiebot', 'wordpress', 'w3.org', 'schema.org',
                   'googletagmanager', 'mailchimp', 'hubspot', 'webflow.', 'wix.', 'squarespace.', 'cloudflare')
# Words too common to tie a site or a page to one company (review 04.12.2026: «tech», «systems» let a wrong site in).
GENERIC = {'tech', 'technology', 'technologies', 'techno', 'system', 'systems', 'solution', 'solutions', 'defence',
           'defense', 'group', 'international', 'industries', 'industry', 'industrial', 'engineering', 'services',
           'service', 'security', 'electronics', 'electronic', 'aerospace', 'global', 'research', 'company', 'products',
           'consulting', 'innovation', 'innovations', 'military', 'safety', 'holding', 'trade', 'trading', 'europe',
           'and', 'the', 'for'}
# Trade media and directories that list a company without being it (an independent page when the company has no site).
TRADE_MEDIA = ('armyrecognition.', 'army-technology.', 'airforce-technology.', 'naval-technology.', 'janes.',
               'defensenews.', 'defence-industries.', 'militarysystems-tech.', 'shephardmedia.', 'edrmagazine.',
               'europages.', 'kompass.', 'northdata.', 'dnb.com', 'opencorporates.')
# Hosts of towns and public bodies that a base record sometimes holds as a company's website (dry run 05.12.2026).
PUBLIC_BODY = ('kommune.', 'gemeinde', 'municipality', 'comune.', 'kunta.', 'kommun.', '.gov.', '.gouv.', 'stadt.')
_A = re.compile(r'<a\s[^>]*href=["\'](https?://[^"\'\s]+)["\'][^>]*>(.*?)</a>', re.S | re.I)

# Legal entity on the site's legal page: a name ending in a legal form, register numbers by country.
LEGAL_FORM = (r'GmbH(?: & Co\.? KG)?|AG|KG|SE|S\.p\.A\.|SpA|S\.r\.l\.|Srl|s\.\s?r\.\s?o\.|spol\. s r\.\s?o\.|a\.\s?s\.|'
              r'Sp\. z o\.\s?o\.|S\.A\.|AB|Oy|Oyj|AS|ASA|Ltd\.?|Limited|PLC|plc|Inc\.?|LLC|Corp\.?|Corporation|B\.V\.|'
              r'N\.V\.|SAS|SARL|ApS|A/S|Ltée|ULC')
_LEGAL_NAME = re.compile(r'((?:[A-ZÄÖÜÅÉČŘŠŽŁ0-9][\w&.\'’\-]*\s){1,6}(?:' + LEGAL_FORM + r'))(?![\w])')
NUMBERS = (
    ('PL_KRS', r'\bKRS[^0-9]{0,12}(00\d{8})\b'),  # KRS numbers start with zeros; a NIP after «KRS:» is not one
    ('PL_NIP', r'\bNIP[^0-9]{0,8}(\d{3}-?\d{3}-?\d{2}-?\d{2})\b'),
    ('CZ_ICO', r'\bIČO?\b[^0-9]{0,8}(\d{8})\b'),
    ('SE_ORGNR', r'\b(?:org(?:anisations)?\.?\s?(?:nr|nummer)|corporate (?:id|identity number)|reg\.? no)[^0-9]{0,10}(\d{6}-\d{4})\b'),
    ('NO_ORGNR', r'\b(?:org\.?\s?nr|organisasjonsnummer)[^0-9]{0,10}(\d{3}\s?\d{3}\s?\d{3})\b'),
    ('FI_YTUNNUS', r'\b(?:y-tunnus|business id)[^0-9]{0,10}(\d{7}-\d)\b'),
    ('FR_SIREN', r'\b(?:siren|siret|rcs)[^0-9]{0,24}(\d{3}\s?\d{3}\s?\d{3})'),
    ('DE_HR', r'\b(HR[AB]\s?\d{2,6})\b'),
    ('GB_CRN', r'\b(?:company|registered|registration)\s(?:registration\s)?(?:no\.?|number)[^A-Z0-9]{0,12}((?:[A-Z]{2})?\d{6,8})\b'),
    ('CA_BN', r'\bbusiness number[^0-9]{0,8}(\d{9})'),
    ('VAT', r'\b(?:vat|ust-?idnr\.?|uid|p\.?\s?iva|partita iva|dič|tva|btw|moms(?:reg)?\.?\s?nr)[^A-Z0-9]{0,20}'
            r'([A-Z]{2}\s?[0-9][0-9 ]{7,13}[0-9]|[0-9]{11})'),
)


def host(url):
    return (urllib.parse.urlsplit(url or '').hostname or '').lower().removeprefix('www.')


def body_of(url):
    h = host(url)
    return next((b for b in DEFENCE_BODIES if h == b or h.endswith('.' + b)), None)


def name_words(name):
    return [w for w in W.core(name).split() if len(w) >= 3 and w not in GENERIC][:3]


def looks_like(name, url):
    """The site's domain carries a word of the company's name ('Blue Bear Systems Research' -> bbsr? no;
    'TK Tech' -> tk-tech.se yes)."""
    lab = W.label(url).replace('-', '')
    core = W.core(name).replace(' ', '')
    words = name_words(name)
    return bool(lab) and (lab in core and len(lab) >= 4 or core.startswith(lab) and len(lab) >= 3
                          or any(w in lab for w in words if len(w) >= 4) or W.domain_is_name({'name': name}, url))


def same_name(name, url):
    """The domain is the company's name, not just carries a word of it ('Red Cat Holdings' -> redcatholdings.com)."""
    lab, core = W.label(url).replace('-', ''), W.core(name).replace(' ', '')
    return bool(lab) and len(lab) >= 4 and (lab == core or core.startswith(lab) or W.domain_is_name({'name': name}, url))


def member_site(name, raw, page_url):
    """The member's own website on an association member / exhibitor page, or None.
    One-company page: an external link shown as an address (soff, aobp, ads) or a domain like the name.
    A list page (many external links, CADSI): only a link close after the company's name."""
    own_host = host(page_url)
    links = [(u, re.sub(r'<[^>]+>|\s+', ' ', t).strip()) for u, t in _A.findall(raw)]
    links = [(u, t) for u, t in links if host(u) and own_host not in host(u) and W.own(u)
             and not any(b in host(u) for b in NOT_MEMBER_SITE)]
    if len({host(u) for u, _ in links}) > 15:
        words = name_words(name)
        m = re.search(re.escape(words[0]) if words else r'$^', W.norm(raw)) if words else None
        if not m:
            return None
        # position in the raw page: search the name's first word near any case
        at = raw.lower().find(words[0])
        window = raw[at:at + 1500] if at >= 0 else ''
        near = [(u, t) for u, t in _A.findall(window) if W.own(u) and own_host not in host(u)]
        # a list page names many firms: only a domain that is the company's name itself (dry run 05.12.2026:
        # «Rolls-Royce» took rolls-roycemotorcars.com)
        return next((W.home(u) for u, _ in near if same_name(name, u)), None)
    for u, t in links:
        shown = t.lower().removeprefix('http://').removeprefix('https://').removeprefix('www.').rstrip('/')
        if shown and (shown.split('/')[0] == host(u)) or looks_like(name, u):
            return W.home(u)
    return None


def site_names_company(name, text):
    """Name on the site: the whole core name, or its first two distinctive words. A name with one distinctive
    word or none («Fabaris Systems», «Defence Tech») needs the whole core name: one word plus a common one is how a
    wrong site got in (review 04.12.2026)."""
    t = f' {W.norm(text)} '
    core = W.core(name)
    words = name_words(name)
    return bool(core) and (f' {core} ' in t or (len(words) >= 2 and all(f' {w} ' in t for w in words[:2]))
                           or (len(words) == 1 and core == words[0] and len(core) >= 4 and f' {core} ' in t)
                           or _spaced(core, t))


def _spaced(core, t):
    """A glued name the site writes in parts: «УкрАрмоТех» as «Укр Армо Тех» (dry run 05.12.2026). Only whole
    neighbouring words of the text, two or three of them, joined back to the name; names of 6+ letters."""
    glued = core.replace(' ', '')
    if len(glued) < 6:
        return False
    tok = t.split()
    return any(''.join(tok[i:i + k]) == glued for k in (2, 3) for i in range(len(tok) - k + 1))


def legal_entity(text, name=''):
    """{'legal_name', 'numbers': {scheme: value}} from legal / contact page text. The legal name must share a word
    with the company's name (a page names suppliers, parents, hosting firms too)."""
    every = W.core(name).split()
    need = max(1, -(-len([w for w in every if len(w) >= 3]) // 2))
    names, other = [], []
    for m in _LEGAL_NAME.finditer(text):
        parts = re.sub(r'\s+', ' ', m.group(1)).strip(' ,.').split(' ')
        # the shortest tail that starts with a word of the company's name: «TK Tech TK Tech AB» -> «TK Tech AB»;
        # «Systems GmbH», «Čáslav s.r.o» (cut names, trial 03.12.2026) do not start so or carry too few words
        group = None
        for i in range(len(parts) - 2, -1, -1):
            tail = ' '.join(parts[i:])
            tw = W.core(tail).split()
            if not tw or tw[0] not in every:
                continue
            # a name without a legal form in the base («FERONYL») takes any form on its legal page
            if not every or set(every) <= set(tw) and (_form(name) is None or _form(tail) in (_form(name), None)):
                if tail not in names:
                    names.append(tail)
                group = None
                break
            if group is None and len({w for w in tw if len(w) >= 3} & set(every)) >= need:
                group = tail  # another entity of the group: parent, sister company («Terma A/S»)
        if group and group not in other:
            other.append(group)
    nums = {}
    for scheme, rx in NUMBERS:
        m = re.search(rx, text, re.I)
        if m and scheme not in nums:
            nums[scheme] = re.sub(r'\s', '', m.group(1))
    if nums.get('PL_KRS') and nums.get('PL_NIP') and digits_of(nums['PL_KRS']) == digits_of(nums['PL_NIP']):
        nums.pop('PL_KRS')
    return {'legal_name': min(names, key=len) if names else None, 'numbers': nums,
            'other_entity': None if names else (min(other, key=len) if other else None)}


def digits_of(v):
    return re.sub(r'\D', '', v or '')


_FORM_END = re.compile(r'(?:' + LEGAL_FORM + r')\.?$')


def _form(name):
    """Legal form at the end of a name, normalised: 'Advenica Oy' -> 'oy', 'Advenica AB' -> 'ab', none -> None."""
    m = _FORM_END.search((name or '').strip())
    return re.sub(r'[\s.]', '', m.group(0)).lower() if m else None


def country_words(text):
    low = (text or '').lower()
    counts = Counter({cc: len(re.findall(r'(?<![\w])(?:' + rx + r')(?![\w])', low)) for cc, rx in COUNTRY_WORDS.items()})
    best = counts.most_common(2)
    if not best or best[0][1] == 0 or (len(best) > 1 and best[1][1] == best[0][1]):
        return None
    return best[0][0]


def country(db, votes):
    """(country, how): the base first; else the country with at least two agreeing votes and no rival with as many.
    votes: [(source, country)]. The association's home country is a vote, never enough alone."""
    if db:
        return db.strip(), 'base'
    c = Counter(cc for _, cc in votes if cc)
    if not c:
        return None, 'no vote'
    (best, n), *rest = c.most_common()
    if n >= 2 and not (rest and rest[0][1] == n):
        return best, '+'.join(sorted(s for s, cc in votes if cc == best))
    return None, 'votes disagree or single: ' + ', '.join(f'{s}={cc}' for s, cc in votes if cc)


def linkedin_hit(name, results):
    """A linkedin.com/company result whose title carries the name (never opened, D03)."""
    words, core = name_words(name), W.core(name)
    for r in results or []:
        title = f" {W.norm(r.get('title') or '')} "
        named = all(f' {w} ' in title for w in words[:2]) if len(words) >= 2 else bool(core) and f' {core} ' in title
        if '/company/' in (r.get('url') or '') and 'linkedin.' in host(r.get('url')) and named:
            return r['url']
    return None


def third_party(url):
    """A page that lists the company without being it: a government / register / directory host or trade media."""
    h = host(url)
    return bool(h) and (not W.own(url) or any(m in h for m in TRADE_MEDIA))


def tier(row):
    """(tier, level, missing): full_card / brand_profile / missing (D01), level of the profile (D02, D04).
    A full card is one the spider publishes: gate passed and its level is not L0 (autofill holds L0, 22.11.2026)."""
    missing = [k for k, ok in (('website', row.get('website')), ('country', row.get('country')),
                               ('independent source', row.get('sources'))) if not ok]
    specialized = [p for p in row.get('products') or [] if p.get('specialized')]
    if missing:
        return 'missing', None, missing
    if row.get('defence_body') and specialized:
        lvl = 'L2 candidate' if all(p.get('kind') == 'component' for p in specialized) else 'L1 candidate'
    else:
        lvl = 'L0 (membership only)' if row.get('defence_body') else 'not established'
    if row.get('register', {}).get('decision') == 'matched' and row.get('gate') == 'pass' and \
            row.get('card_level') not in (None, 'L0'):
        return 'full_card', lvl, []
    return 'brand_profile', lvl, []


def page_text(url, opener):
    if not allowed(url, opener):
        raise PermissionError('robots.txt disallows')
    final, raw = _fetch(url, opener)
    return final, raw


def default_register(name, legal, ctry, opener=urllib.request.urlopen):  # noqa: B008
    """A free register confirms the legal entity (NO, FR, FI, CZ by name; PL by the KRS number)."""
    from .sources import registries as R
    n = (legal or {}).get('legal_name') or name
    krs = ((legal or {}).get('numbers') or {}).get('PL_KRS')
    if ctry == 'PL' and not krs:
        return {'decision': 'not_checked', 'reason': 'no KRS number on the site'}
    if ctry not in ('NO', 'FR', 'FI', 'CZ', 'PL'):
        return {'decision': 'not_checked', 'reason': f'no free register API for {ctry}'}
    try:
        return R.resolve(n, ctry, opener, registered_as=krs)
    except Exception as e:  # noqa: BLE001
        return {'decision': 'error', 'reason': type(e).__name__}


def foreign_domain(c, url):
    """Country of a national domain that is not the company's country, else None. A company of the base with a
    country takes no site of another country's domain (10.12.2026: Ukrainian SkyFall got skyfall.co.jp, a Japanese
    marketing firm; UGV Defence got ugv.no, Tencore tencoreindonesia.com was close). .com and the like pass."""
    dc = TLD.get(host(url).rsplit('.', 1)[-1]) if url else None
    return dc if dc and c.get('country') and dc != c['country'] else None


def examine(c, signals, mentions, search=None, opener=urllib.request.urlopen, products=None, register=None,
            budget=None, gate=None):
    """One company -> row of the trial table. c: {id, name, country, website, ids}; signals: [{type, layer, url}];
    mentions: number of news mentions; search(q) -> [{url, title}] or None; products(c, website) -> kept products;
    register(name, legal, country) -> identity; budget: {'left': n, 'searches': n} shared by the run;
    gate(c, identity, products) -> {'gate': 'pass' / 'fail', 'level': card level} (or the bare gate string)."""
    budget = budget if budget is not None else {'left': 0, 'searches': 0}
    row = {'id': c['id'], 'name': c['name'], 'steps': {}}
    bodies = sorted({b for s in signals if s.get('type') in ('association', 'exhibition') for b in [body_of(s.get('url'))] if b})
    row['defence_body'] = bodies[0] if bodies else None
    votes = [('association', DEFENCE_BODIES[b]) for b in bodies[:1] if DEFENCE_BODIES.get(b)]
    sources = [f'association:{b}' for b in bodies]
    # the pages behind the sources (brand profile claims cite them): association pages, third-party pages, LinkedIn
    evidence = [{'label': f'association:{body_of(s.get("url"))}', 'url': s['url']} for s in signals
                if s.get('type') in ('association', 'exhibition') and body_of(s.get('url'))]
    sources += sorted({s['type'] for s in signals if s.get('type') not in ('association', 'exhibition', 'legacy_assessment')})
    # a defence media article that names the company (Ukraine, «Оборонка» import 05.12.2026): an independent source
    evidence += [{'label': f'media:{host(s["url"])}', 'url': s['url']} for s in signals
                 if s.get('type') == 'news' and str(s.get('counterpart') or '').startswith('defence_media:') and s.get('url')]
    if mentions:
        sources.append('news')
    if any(k in (c.get('ids') or {}) for k in ('LEI', 'EU_PIC', 'UEI', 'TED_ORG')) or \
            any(k.startswith('NATIONAL:') for k in (c.get('ids') or {})):
        sources.append('register id')

    # 2. website: base -> association page -> one search
    site, via = (W.home(c['website']), 'base') if c.get('website') else (None, None)
    if site and (not W.own(site) or any(m in host(site) for m in PUBLIC_BODY)):
        row['steps']['website'] = f'{site}: a public body, not the company (base)'  # «KONGSBERG» -> kongsberg.kommune.no
        site, via = None, None
    member_texts = []
    for s in signals:
        if site or not body_of(s.get('url')):
            continue
        try:
            final, raw = page_text(s['url'], opener)
            member_texts.append(to_text(raw))
            got = member_site(c['name'], raw, final)
            if got:
                site, via = got, 'association page'
        except Exception as e:  # noqa: BLE001
            row['steps']['association page'] = f'{type(e).__name__}'
    if member_texts:
        # the member page and the association's home country are one source: CADSI's pages name Canada for every
        # member (dry run 05.12.2026: Viasat, Parsons, IAI got CA). The page votes only for another country.
        mp = country_words(' '.join(member_texts))
        if mp and mp not in {cc for _, cc in votes}:
            votes.append(('member page', mp))
    page = W.read(site, opener) if site else {}
    if site and not site_names_company(c['name'], page.get('text', '')):
        row['steps']['website'] = f'{site}: name not on the site' if 'text' in page else f'{site}: {page.get("error")}'
        site, page = None, {}
    results = []
    if not site and search and budget.get('left', 0) > 0:
        budget['left'] -= 1
        budget['searches'] = budget.get('searches', 0) + 1
        try:
            results = search(W.query(c)) or []
            # news and directories only: one more query for the company's own site (dry run 05.12.2026: 9 of 10
            # Ukrainian companies had no own site among the first five answers)
            if not any(W.own(r.get('url') or '') and W.resembles(c, r.get('url') or '') for r in results) \
                    and budget.get('left', 0) > 0:
                budget['left'] -= 1
                budget['searches'] = budget.get('searches', 0) + 1
                more = search(f'"{c.get("legal_name") or c["name"]}" official website') or []
                row['steps']['second_query'] = len(more)
                seen = {x.get('url') for x in results}
                results = results + [r for r in more if r.get('url') not in seen]
        except Exception as e:  # noqa: BLE001
            row['steps']['search'] = type(e).__name__
        # what the search gave and why each home page was refused: the dry run shows where the site is lost
        # (05.12.2026: 9 of 10 Ukrainian companies got no site in GitHub, with no trace of the reason)
        row['steps']['search_hits'] = [r.get('url') for r in results][:10]
        tried = row['steps']['candidates'] = []
        for h in W.candidates(results, c, n=3):
            if foreign_domain(c, h):
                tried.append(f'{h}: domain of {foreign_domain(c, h)}, company of {c["country"]}')
                continue
            p = W.read(h, opener)
            t = p.get('text', '')
            if 'text' in p and foreign_domain(c, p['url']):
                tried.append(f'{h}: leads to a domain of {foreign_domain(c, p["url"])}')
                continue
            if 'text' in p and (W.proof(c, t, [], False, h) or (looks_like(c['name'], h) and site_names_company(c['name'], t))):
                site, via, page = p['url'], 'search', p
                tried.append(f'{h}: ok')
                break
            tried.append(f'{h}: ' + (p.get('error') or 'name not proven on the site'))
        li = linkedin_hit(c['name'], results)
        if li:
            sources.append('linkedin (search result)')
            evidence.append({'label': 'linkedin (search result)', 'url': li})
    row.update(website=site, website_via=via)
    # a listing on someone else's page (government site, media, register) is an independent source; a «membership»
    # signal that points at the company's own pages is not (trial 03.12.2026: 26 of 100 such)
    for s in signals:
        h = host(s.get('url'))
        if s.get('type') not in ('association', 'exhibition') or not h or body_of(s.get('url')):
            continue
        if (site and (h == host(site) or h.endswith('.' + host(site)) or host(site).endswith('.' + h))) or \
                looks_like(c['name'], s['url']):
            continue
        # without a site we cannot tell the company's own second domain from a third party: only known ones count
        if not site and not third_party(s['url']):
            continue
        sources.append(f'page:{h}')
        evidence.append({'label': f'page:{h}', 'url': s['url']})

    # 4. legal entity from the site's legal pages
    legal = legal_entity(page.get('text', ''), c['name']) if site else {'legal_name': None, 'numbers': {}}
    row['legal_name'], row['register_numbers'] = legal['legal_name'], legal['numbers']
    row['other_entity'] = legal.get('other_entity')
    if site:
        votes.append(('domain', TLD.get(host(site).rsplit('.', 1)[-1])))
        votes.append(('legal page', country_words(page.get('text', ''))))
    # 3. country
    row['country'], row['country_how'] = country(c.get('country'), votes)
    # identity in a free register
    ident = {'decision': 'not_checked', 'reason': 'no legal name on the site'}
    if row['country'] and (legal['legal_name'] or legal['numbers']):
        ident = register(c['name'], legal, row['country']) if register else \
            default_register(c['name'], legal, row['country'], opener)
    row['register'] = {k: ident.get(k) for k in ('decision', 'scheme', 'id', 'reason') if ident.get(k)}
    # 5. products
    kept = []
    if site and products:
        try:
            kept = products({**c, 'country': row['country']}, site) or []
        except Exception as e:  # noqa: BLE001
            row['steps']['products'] = type(e).__name__
    row['products'] = [{'name': p['name'], 'kind': p['kind'], 'specialized': p['specialized'], 'url': p['url'],
                        'quote': p.get('quote')} for p in kept][:8]
    row['sources'] = sources
    seen = set()
    row['evidence'] = [e for e in evidence if str(e['url']).startswith('https://') and not (e['url'] in seen or seen.add(e['url']))]
    got = gate({**c, 'country': row['country'], 'website': site}, ident, kept) if gate and \
        ident.get('decision') == 'matched' else None
    row['gate'], row['card_level'] = (got.get('gate'), got.get('level')) if isinstance(got, dict) else (got, None)
    row['tier'], row['level'], row['missing'] = tier(row)
    return row
