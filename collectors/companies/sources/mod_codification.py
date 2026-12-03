"""Ministry of Defence of Ukraine: news on codification and admission of weapons (EXP-036, D-20261203-UA-PRODUCT-LINK).

Probe 03.12.2026: robots.txt allows everything but /monitoring; sitemap.xml lists ~13 800 pages, 93 Ukrainian and
~97 English news on codification / admission. The ministry names the item (armoured car «Джура», UAT.DESNA,
combat module Wolly) but in wartime almost never the maker (1 of 93): «виготовили на українському підприємстві».
So a news item gives products with an official date and link, not companies; ua_product_link ties a product to the
maker's own website.

Pure parsing here; the network goes through `opener` so tests run offline.
"""
import html as H
import re
import urllib.request

SITEMAP = 'https://mod.gov.ua/sitemap.xml'
UA = 'BOHUN-research/1.0'
# codification / admission news by the address (uk transliterations differ between years: kodyf / kodif)
TOPIC = re.compile(r'kodyf|kodif|codif|dopush|dopusty|admit|approved-for|cleared-for', re.I)
NEWS = re.compile(r'^https://mod\.gov\.ua/(?:en/)?news/[^/?#]+$')

# Item kinds by the words of the news (first match); used for names that are ordinary words.
KINDS = (
    ('armoured_vehicle', r'бронеавтомоб|броньован|бронемашин|бронепікап|armou?red (?:vehicle|car)|mrap'),
    ('ugv', r'\bнрк\b|наземн\w* роботизован|ground robotic|\bugv\b'),
    ('uas', r'\bбп(?:ла|ак)\b|безпілотн|дрон|\bdrone|\buav\b|\buas\b|перехоплювач|interceptor'),
    ('weapon_module', r'бойов\w* модул|модуль-башт|combat module|turret'),
    ('ammunition', r'боєприпас|гранат|ammunition|grenade|mortar round'),
    ('electronic_warfare', r'\bреб\b|радіоелектронн|electronic warfare'),
    ('demining', r'розмінуван|сапер|demining'),
)
# Not a Ukrainian item: foreign platforms, programmes, units, services (probe 03.12.2026).
NOT_ITEM = {
    'toyota', 'land cruiser', 'toyota land cruiser 70', 'hmmwv', 'хамві', 'mavic', 'dji', 'shahed', 'шахед', 'шахеда',
    'шахедів', 'browning', 'browning m2', 'browning 12.7', 'ma deuce', 'deuce', 'himars', 'caesar', 'krab', 'buffalo',
    'buffalo mpv', 'ford f-550', 'dodge ram', 'fv103 spartan', 'fv104', 'fv105', 'bgm-71 tow', 'mrap', 'stanag 4569',
    'nato', 'facebook', 'starlink', 'brave1', 'brave 1', 'dot-chain defence', 'avengers', 'statewatch', 'armox',
    'samaritan', 'argo aurora', 'mine resistant', 'ambush protected', 'armored personnel', 'carrier', 'level 1',
    'ip65', 'lte', 'nsn', 'deep', 'killer', 'defense tech', 'арсенал', 'інноваційні проєкти', 'вікно для виробників овт',
    'залізний полігон', 'технічні умови україни', 'штурмові вовки', 'хамві', 'військова', 'бойові пташки', 'нуля',
    'змій міні ударний', 'fpv-', 'fpv', 'ai', 'gps', 'mpv', 'pickup', 'land cruiser 70', 'mine resistant ambush protected',
    'market', 'tech', 'надіслати заявку', 'нрк-амфібії', 'delta', 'alexa spatium', 'argo aurora', 'mbombe',
    # enemy and foreign items named for comparison
    'гербера', 'орлан', 'ланцет', 'молнія', 'zala', 'mk 19', 'm47 dragon', 'lav-tcv', 'fv432', 'm1126', 'mlrs',
    'rm-70 vampire', 'mars-ii', 'pzh2000', 'l119', 'm1152', 'ford', 'ford f-550', 'f-550', 'hmmwv', 'abrams', 'leopard',
    'bradley', 'stryker', 'patriot', 'iris-t', 'nasams', 'geran', 'герань', 'shahed-136', 'resistant ambush protected',
    'm1126 stryker', 'ypr-765', 'vab', 'xa-185 pasi', 'hmmwv m1152', 'm2 browning', 'dodge ram 5500', 'brave1 market',
    'stanag 4569 level 1', 'supercam',
}
_TAGS = re.compile(r'<(script|style|noscript|svg)[^>]*>.*?</\1>', re.S | re.I)
_QUOTED = re.compile(r'«([^»]{2,40})»')
# Latin model names: UAT.DESNA, NEO-1, ZEUS, Wolly, Droid TW 12.7, INGUAR-4, R-34-T
_LATIN = re.compile(r'\b([A-Z][A-Za-z0-9]*(?:[.\-][A-Za-z0-9]+)*(?: (?:[A-Z][A-Za-z0-9]*|\d[\d.]*)(?:[.\-][A-Za-z0-9]+)*)*)')


def text(raw):
    t = _TAGS.sub(' ', raw)
    t = re.sub(r'<br\s*/?>|</p>|</li>|</h\d>', '\n', t, flags=re.I)
    return re.sub(r'[ \t\r\f\v]+', ' ', H.unescape(re.sub(r'<[^>]+>', ' ', t))).strip()


def news_urls(sitemap_xml):
    """Codification / admission news of the sitemap, Ukrainian and English."""
    locs = re.findall(r'<loc>\s*([^<\s]+)\s*</loc>', sitemap_xml)
    return [u for u in dict.fromkeys(locs) if NEWS.match(u) and TOPIC.search(u.rsplit('/', 1)[-1])]


def kind_of(t):
    low = t.lower()
    for kind, rx in KINDS:
        if re.search(rx, low):
            return kind
    return None


def _stem(name):
    """Case endings of Ukrainian names: «Гюрзу-2» / «Гюрзи-2» / «Гюрза-2» -> one item."""
    return re.sub(r'(?<=[а-яіїєґ])[аеиіоуюяїєь]{1,2}(?=$|[\s\-])', '', name.lower())


def products(title, body):
    """Item names of one news item, title first; ordinary words stay (the link step asks for the item kind)."""
    found = []
    for src in (title, body):
        found += [q.strip() for q in _QUOTED.findall(src)]
        found += [m.strip(' .-') for m in _LATIN.findall(src)]
    out, stems = [], {}
    for name in found:
        words = name.split()
        while words and words[0].lower() in COMMON_EN:
            words.pop(0)
        name = ' '.join(words)
        low = name.lower()
        if (len(name) < 3 or low in NOT_ITEM or name[0].islower() or len(words) > 4 or low in COMMON_EN):
            continue
        st = _stem(name)
        if st in stems:
            continue
        stems[st] = name
        out.append(name)
    return out


# English words that start sentences in the English news; never an item name on their own.
COMMON_EN = {'the', 'ministry', 'defence', 'defense', 'ukraine', 'ukrainian', 'armed', 'forces', 'this', 'that', 'it',
             'its', 'in', 'on', 'at', 'for', 'from', 'with', 'as', 'by', 'an', 'a', 'and', 'of', 'to', 'such', 'these',
             'thanks', 'during', 'since', 'after', 'before', 'according', 'all', 'more', 'over', 'new', 'one', 'two',
             'three', 'its', 'they', 'we', 'our', 'their', 'he', 'she', 'his', 'her', 'there', 'here', 'also', 'both',
             'deputy', 'minister', 'main', 'department', 'directorate', 'general', 'staff', 'codification', 'codified',
             'read', 'tags', 'share', 'news', 'latest', 'photo', 'video', 'source', 'russian', 'russia', 'kyiv', 'europe',
             'european', 'state', 'special', 'communications', 'service', 'national', 'guard', 'border', 'police',
             'army', 'navy', 'air', 'force', 'ground', 'unmanned', 'systems', 'system', 'vehicle', 'vehicles', 'drone',
             'drones', 'robotic', 'complex', 'complexes', 'what', 'how', 'why', 'when', 'where', 'who', 'which', 'if',
             'some', 'most', 'many', 'each', 'every', 'other', 'another', 'first', 'second', 'last', 'january',
             'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november',
             'december', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday', 'dmytro',
             'climenkov', 'klimenkov', 'ministry of defence', 'brave', 'cluster', 'defence ministry', 'land', 'mine', 'commons',
             'creative', 'international', 'attribution', 'ukraine’s', 'mod', 'nato', 'eu', 'usa', 'us', 'uk'}


# The codified item stands after the verb of the title: «…: Міноборони кодифікувало БТР «Сова»» -> «Сова»; the words
# before the colon and the body name other items for comparison (trial 03.12.2026: 364 «items» from 158 news).
_VERB = re.compile(r'(?:кодифік|кодифіку|допуст|допущ|codif|admit|approv|clear)\w*(.*)$', re.I | re.S)


def news_items(title, body):
    """Names of the item(s) this news is about: the title after the verb; a title without a name gives the body's
    names only when there are at most 2 (a monthly summary of 175 items gives none)."""
    m = _VERB.search(title)
    names = products(m.group(1) if m else title, '')
    if not names:
        names = products('', body)
        names = names if len(names) <= 2 else []
    return names[:2]


def parse(url, raw):
    """{url, lang, date, title, kind, products, items} of one news page; products: every name, items: the
    codified ones."""
    m = re.search(r'<h1[^>]*>(.*?)</h1>', raw, re.S)
    title = text(m.group(1)) if m else ''
    start = m.end() if m else 0
    end = re.search(r'<h3[^>]*>\s*(?:Теги|Tags)\s*</h3>', raw[start:])
    chunk = raw[start:start + end.start()] if end else raw[start:start + 20000]
    body = re.split(r'©|Creative Commons|Поділитись|Share', text(chunk))[0]
    d = re.search(r'article:published_time"\s+content="(\d{4}-\d{2}-\d{2})', raw)
    names = products(title, body)
    items = news_items(title, body)
    m = _VERB.search(title)
    return {'url': url, 'lang': 'en' if '/en/news/' in url else 'uk', 'date': d.group(1) if d else None,
            'title': title, 'kind': kind_of(m.group(1) if m else '') or kind_of(title) or
            (kind_of(body[:600]) if len(names) <= 2 else None), 'products': names, 'items': items,
            'aliases': {i: aliases(i, names) for i in items}, 'quote': body[:300]}


def aliases(item, names):
    """Other spellings of the item in the same news: «Десна» -> UAT.DESNA (the maker's site may use only that)."""
    from ..ua_product_link import variants, _flat
    keys = {v.split()[-1] for v in variants(item) if v}
    return [n for n in names if n != item and any(k in _flat(n).split() for k in keys) and len(n) > len(item)]


def fetch(url, opener=urllib.request.urlopen):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'text/html,application/xml'})
    with opener(req, timeout=40) as r:
        return r.read(6_000_000).decode('utf-8', 'replace')
