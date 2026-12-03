"""Ukrainian brand card through a codified item (EXP-036, owner G2 03.12.2026, D-20261203-UA-PRODUCT-LINK).

The Ministry of Defence names the item it codified but not its maker (sources/mod_codification). An item links to a
company only when the company's OWN website names it as its product:
  1. official record of item X (news of the ministry: codification / admission, date, link);
  2. a page of company Y's own site names X (media pages only help to find the site, they never link);
  3. the name matches strictly: whole name, spelling variants (Cyrillic / Latin transliteration, case endings,
     UAT.DESNA = UAT DESNA, Гюрза-2 = Gyurza-02); a name that is an ordinary word (Сокіл, Hydra, ZEUS) also
     needs the item kind (armoured vehicle, UGV, drone...) on the same page.
No people, no address, no city. Every network call goes through `search` / `opener` so tests run offline.
"""
import re
import urllib.parse
import urllib.request

from .sources import mod_codification as M
from .sources.website import _fetch, allowed, product_links, to_text
from .website_finder import home, own

# Ukrainian media and official sites: they help to find the maker, they are never the maker's own site.
MEDIA = ('militarnyi.', 'dev.ua', 'defence-ua.', 'mil.in.ua', 'armyinform.', 'ukrinform.', 'unian.', 'pravda.com.ua',
         'liga.net', 'nv.ua', 'espreso.', 'censor.', 'forbes.', 'kyivpost.', 'texty.', 'suspilne.', 'mind.ua', 'focus.ua',
         'rbc.ua', 'tsn.ua', 'unn.ua', 'ua.news', 'defence-blog.', 'interfax.', 'thedefensepost.', 'techradar.',
         'militaeraktuell.', 'united24media.', 'dou.ua', 'mod.gov.ua', 'brave1.', 'gov.ua', 'opendatabot.', 'youcontrol.',
         'prozorro.', 'zakupki.', 'clarity-project.', 'kompass.', 'ain.ua', 'epravda.', 'biz.liga', 'babel.ua', 'zn.ua',
         'lb.ua', 'hromadske.', 'radiosvoboda.', 'bbc.', 'dw.com', 'reuters.', 'defensenews.', 'armyrecognition.',
         'militaryleak.', 'twz.com', 'forbes.com', 'businessinsider.', 'kyivindependent.', 'euromaidanpress.', 'rferl.',
         'wikipedia.', 'youtube.', 'facebook.', 'instagram.', 'linkedin.', 't.me', 'telegram.', 'tiktok.', 'x.com')

_UA_STD = {'а': 'a', 'б': 'b', 'в': 'v', 'г': 'h', 'ґ': 'g', 'д': 'd', 'е': 'e', 'є': 'ie', 'ж': 'zh', 'з': 'z', 'и': 'y',
           'і': 'i', 'ї': 'i', 'й': 'i', 'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's',
           'т': 't', 'у': 'u', 'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'shch', 'ь': '', 'ю': 'iu',
           'я': 'ia', "'": '', '’': ''}
_UA_POP = {**_UA_STD, 'г': 'g', 'є': 'ye', 'ї': 'yi', 'й': 'y', 'ю': 'yu', 'я': 'ya', 'и': 'y'}
_CYR = re.compile(r'[а-яіїєґ]', re.I)


def _flat(s):
    """Lower case, punctuation as spaces, leading zeros dropped: 'UAT.GYURZA-02' -> 'uat gyurza 2'."""
    s = re.sub(r'[^0-9a-zа-яіїєґ]+', ' ', str(s or '').lower().replace('’', '').replace("'", ''))
    s = re.sub(r'(?<=\d)(?=[a-zа-яіїєґ])|(?<=[a-zа-яіїєґ])(?=\d)', ' ', s)  # 5МЕД = 5 МЕД, T40 = T 40
    return re.sub(r'\s+', ' ', re.sub(r'\b0+(\d)', r'\1', s)).strip()


def translit(name, table):
    return ''.join(table.get(ch, ch) for ch in name.lower())


def variants(name):
    """Spellings of one item name, flattened."""
    out = {_flat(name)}
    if _CYR.search(name):
        for table in (_UA_STD, _UA_POP):
            t = translit(name, table)
            out |= {_flat(t), _flat(t.replace('dzh', 'dj')), _flat(t.replace('kh', 'h'))}
    return sorted(v for v in out if v)


def distinctive(name):
    """A name with a digit or a compound (UAT.DESNA, NEO-1, Бізон-Л, Довбуш Т40) is not an ordinary word."""
    return bool(re.search(r'\d', name) or re.search(r'\w[.\-]\w', name) or len(name.split()) > 1)


def _word(w, flex):
    """Ukrainian case endings: Джура / Джури / Джурою, Гюрзу-2 = Гюрза-2 = Gyurza-02 (a Cyrillic name's Latin
    spelling gets the same freedom of its last vowel)."""
    if not flex or len(w) < 4 or w.isdigit():
        return re.escape(w)
    if _CYR.search(w):
        stem = w[:-1] if w[-1] in 'аеиіоуюяєї' else w
        return re.escape(stem) + r'[а-яіїєґ]{0,3}'
    stem = re.sub(r'(?:ia|iu|ya|yu|[aeiouy])$', '', w)
    return re.escape(stem) + r'[a-z]{0,3}'


def _pattern(v, flex=True):
    return r'(?<![0-9a-zа-яіїєґ])' + r'\s+'.join(_word(w, flex) for w in v.split()) + r'(?![0-9a-zа-яіїєґ])'


def match(name, kind, page_text):
    """A quote of the page that names the item, or None. An ordinary word also needs the item kind on the page."""
    flat = _flat(page_text)
    for v in variants(name):
        m = re.search(_pattern(v, flex=bool(_CYR.search(name))), flat)
        if not m:
            continue
        if not distinctive(name):
            rx = dict(M.KINDS).get(kind or '')
            if not rx or not re.search(rx, page_text.lower()):
                continue
        return flat[max(0, m.start() - 80):m.end() + 80]
    return None


def maker_site(url):
    """The result is a company's own site: not media, not a directory, not a government site."""
    host = (urllib.parse.urlsplit(url).hostname or '').lower()
    return bool(host) and own(url) and not any(m in host for m in MEDIA)


def site_name(raw, url):
    m = re.search(r'property=["\']og:site_name["\']\s+content=["\']([^"\']{2,60})', raw, re.I)
    if m:
        return m.group(1).strip()
    t = re.search(r'<title[^>]*>(.*?)</title>', raw, re.S | re.I)
    parts = [p.strip() for p in re.split(r'\s[|–—-]\s', to_text(t.group(1)) if t else '') if p.strip()]
    if len(parts) > 1:
        return min(parts, key=len)
    label = (urllib.parse.urlsplit(url).hostname or '').removeprefix('www.').split('.')[0]
    return label.upper() if len(label) <= 4 else label.capitalize()


def ukrainian(url, text):
    host = (urllib.parse.urlsplit(url).hostname or '').lower()
    return host.endswith('.ua') or bool(re.search(r'україн|ukrain', text.lower()))


# Media name the maker; the name only leads to the maker's own site, where the item must be found (rule 2).
_MAKER = (
    re.compile(r'(?:НВО|НВП|ТОВ|ПрАТ|ДП|КБ|ТДВ|LLC|NPO)\s*[«“"„]([^»”"“]{2,40})[»”"“]'),
    re.compile(r'(?:компані[яїюі]|виробник\w*|розробник\w*|підприємств[оа]|стартап\w*)\s+[«“"„]([^»”"“]{2,40})[»”"“]'),
    re.compile(r'(?:компані[яїюі]|виробник\w*|розробник\w*|стартап\w*)\s+([A-Z][\w\-.]+(?: [A-Z][\w\-.]+){0,2})'),
    re.compile(r'\b(?:company|manufacturer|developer|maker|firm|startup)\s+([A-Z][\w\-.]+(?: [A-Z][\w\-.]+){0,2})'),
    re.compile(r'\b(?:developed|made|manufactured|produced|built|designed|created) by\s+([A-Z][\w\-.]+(?: [A-Z][\w\-.]+){0,2})'),
    re.compile(r'\b([A-Z][\w\-.]+(?: [A-Z][\w\-.]+){0,2})(?:’s|\'s)? (?:has launched|begins production|began production|'
               r'develops|has developed|unveiled)\b'),
)
# a maker is a company: "Artem Yushchuk" (a person named next to the item, 03.12.2026 probe) is never searched
_PERSON = re.compile(r'^[A-ZА-ЯІЇЄҐ][a-zа-яіїєґ’\']+ [A-ZА-ЯІЇЄҐ][a-zа-яіїєґ’\']+$')
_FIRM_WORD = re.compile(r'defen[cs]e|tech|systems?|robot|industr|group|labs?|arms|motors|aero|dynamics|engineering|'
                        r'drones?|works|plant|завод|груп|систем|техн', re.I)
NOT_MAKER = {'ministry', 'ministry of defence', 'ministry of defense', 'the ministry', 'ukraine', 'ukrainian', 'brave1',
             'defence ministry', 'defense ministry', 'armed forces', 'the armed forces', 'міноборони', 'україна', 'зсу',
             'the', 'it', 'nato', 'russia', 'kyiv', 'united24', 'the company', 'the developer', 'he', 'she', 'they'}


def makers(texts, item_name):
    """Maker names that media pages give for the item, most named first (never the item itself)."""
    seen = {}
    item = _flat(item_name)
    for t in texts:
        for rx in _MAKER:
            for m in rx.findall(t):
                name = m.strip(' .,-')
                low = name.lower()
                if len(name) < 3 or low in NOT_MAKER or _flat(name) == item or item in _flat(name):
                    continue
                if _PERSON.match(name) and not _FIRM_WORD.search(name):
                    continue
                seen[name] = seen.get(name, 0) + 1
    return [n for n, _ in sorted(seen.items(), key=lambda kv: -kv[1])]


KIND_WORD = {'armoured_vehicle': 'бронеавтомобіль', 'ugv': 'НРК', 'uas': 'дрон', 'weapon_module': 'бойовий модуль',
             'ammunition': 'боєприпас', 'electronic_warfare': 'РЕБ', 'demining': 'розмінування'}


def queries(item):
    """One query in Ukrainian: Ukrainian media name the maker most often (probe 03.12.2026)."""
    word = KIND_WORD.get(item.get('kind') or '', '')
    return [' '.join(filter(None, [item['name'], word, 'виробник']))]


def _pages(url, opener, max_pages=4):
    """The result page itself, and for a home page also its product pages (same host)."""
    final, raw = _fetch(url, opener)
    out = [(final, raw)]
    if urllib.parse.urlsplit(final).path in ('', '/'):
        for link in product_links(raw, final)[:max_pages - 1]:
            try:
                if allowed(link, opener):
                    out.append(_fetch(link, opener))
            except Exception:  # noqa: BLE001
                pass
    return out


def _sites(results):
    sites = []
    for r in results:
        u = r.get('url') or ''
        if maker_site(u) and home(u) not in [home(s) for s in sites]:
            sites.append(u)
    return sites


def _media_texts(results, item, opener, n=3, seconds=90, clock=None):
    """Texts of answer pages that name the item itself (a page about another «Jura» names no maker of ours).
    At most `seconds` in all: one slow site must not hold the pass (probe 03.12.2026: 520 s for one item)."""
    import time
    clock = clock or time.monotonic
    begun, texts = clock(), []
    for r in results:
        u = r.get('url') or ''
        if len(texts) >= n or clock() - begun > seconds or not u.startswith('https://') or 'mod.gov.ua' in u:
            continue
        try:
            if allowed(u, opener):
                t = to_text(_fetch(u, opener)[1])
                if mentions(item, t):
                    texts.append(t)
        except Exception:  # noqa: BLE001
            continue
    return texts


def mentions(item, text):
    """Looser than match, only to choose media pages: the full name, or its main word with the item kind
    (defence-blog writes «DESNA» for UAT.DESNA)."""
    if match(item['name'], item.get('kind'), text):
        return True
    words = [w for w in re.split(r'[\s.\-]+', item['name']) if len(w) >= 4 and not w.isdigit()]
    rx = dict(M.KINDS).get(item.get('kind') or '') or '|'.join(r for _, r in M.KINDS)  # a summary news gives no kind
    if not words or not re.search(rx, text.lower()):
        return False
    main = max(words, key=len)
    return bool(re.search(_pattern(variants(main)[0], flex=bool(_CYR.search(main))), _flat(text)))


def compact(name):
    """'UKR ARMO TECH' / 'Укрармотех' / ukrarmotech.com -> 'ukrarmotech' (Latin, letters and digits only)."""
    n = translit(name, _UA_POP) if _CYR.search(name) else str(name).lower()
    n = re.sub(r'\b(tov|llc|ltd|nvo|npo|pp|pat|prat|tdv|ooo|company|group|defen[cs]e|ukraine|ua)\b', ' ', n.replace('kh', 'h'))
    return re.sub(r'[^a-z0-9]', '', n)


def same_maker(maker, url, site):
    """The site is the maker's own: its domain or site name is the maker's name (UKR ARMO TECH = ukrarmotech.com)."""
    import difflib
    m = compact(maker)
    if len(m) < 3:
        return False
    host = (urllib.parse.urlsplit(url).hostname or '').removeprefix('www.')
    label = re.sub(r'[^a-z0-9]', '', host.split('.')[0].replace('kh', 'h'))
    for cand in (label, compact(site or '')):
        if cand and (m in cand or cand in m and len(cand) >= 4 or difflib.SequenceMatcher(None, m, cand).ratio() >= 0.85):
            return True
    return False


def link(item, search, opener=urllib.request.urlopen, max_sites=3, max_makers=2):
    """item: {name, kind, url, date}. Returns {decision, ...}: linked (company, website, page, quote, maker, via),
    not_found, skipped (ordinary word without an item kind: no search spent).

    1. search the item; 2. media pages of the answer that name the item give the maker's name (they never link);
    3. the maker's own site — its domain or site name is that maker — must name the item (rule 2 and 3).
    At most 1 + max_makers searches."""
    if not distinctive(item['name']) and not item.get('kind'):
        return {'decision': 'skipped', 'reason': 'ordinary word and the news gives no item kind', 'searches': 0}
    results = []
    for q in queries(item):
        results += search(q) or []
    searches = 1
    names = makers(_media_texts(results, item, opener), item['name'])
    if not names:
        return {'decision': 'not_found', 'reason': 'answer pages that name the item name no maker', 'searches': searches}
    notes = []
    for maker in names[:max_makers]:
        sites = [u for u in _sites(results) if same_maker(maker, u, None)]
        if not sites:
            searches += 1
            sites = _sites(search(f'{maker} official website') or [])
        got = _check(item, sites, opener, max_sites, maker)
        if got['decision'] == 'linked':
            return {**got, 'maker': maker, 'via': 'media named the maker', 'searches': searches}
        notes.append(f'{maker}: {got["reason"]}')
    return {'decision': 'not_found', 'maker_named': names[0], 'searches': searches, 'reason': '; '.join(notes)}


# A story page (blog, news) of the maker is not a product page: an ordinary word there may be another thing
# (trial 03.12.2026: «Круки» -> a WIY blog post about its drone «Kruk»).
_STORY = re.compile(r'/(?:blog|news|novyny|novini|novosti|article|articles|stati|statti|press|media|post|posts)(?:/|$)', re.I)


def named(item, page_url, text):
    """A quote of the page naming the item or one of its spellings in the same news (Десна / UAT.DESNA); an
    ordinary word counts only on a page that is not a story."""
    story = bool(_STORY.search(urllib.parse.urlsplit(page_url).path))
    for n in [item['name'], *item.get('aliases', [])]:
        if story and not distinctive(n):
            continue
        q = match(n, item.get('kind'), text)
        if q:
            return q
    return None


def _check(item, sites, opener, max_sites, maker):
    if not sites:
        return {'decision': 'not_found', 'reason': 'no own site in the answer'}
    tried = []
    for u in sites[:max_sites]:
        try:
            if not allowed(u, opener):
                tried.append((u, 'robots.txt disallows'))
                continue
            pages = _pages(u, opener)
        except Exception as e:  # noqa: BLE001
            tried.append((u, f'{type(e).__name__}'))
            continue
        if not same_maker(maker, pages[0][0], site_name(pages[0][1], pages[0][0])):
            tried.append((u, 'site is not the maker\'s'))
            continue
        for page_url, raw in pages:
            text = to_text(raw)
            quote = named(item, page_url, text)
            if quote and ukrainian(page_url, text):
                return {'decision': 'linked', 'company': site_name(pages[0][1], pages[0][0]), 'website': home(page_url),
                        'page': page_url, 'quote': quote}
        tried.append((u, 'item not named on the site'))
    return {'decision': 'not_found', 'reason': '; '.join(f'{h}: {w}' for h, w in tried)}
