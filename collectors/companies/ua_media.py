"""Companies named by Ukrainian defence media (EXP-036, owner 05.12.2026 «Делай сборщик украинских оборонных СМИ»).

One slice of the worker: articles not read yet -> the article page (robots.txt) -> the free model lists the companies
the text names -> the base:
- a Ukrainian company (the model says so, or the base has UA) gets a signal news / defence_media:<host> with the
  article; the brand profile step takes such companies first (PR 303);
- a new Ukrainian company becomes a candidate with country UA (flags from_defence_media, ua_media);
- foreign companies, people, state bodies, units, media and foundations are left out (counted only).
A name must be found in the article text itself (no names the model made up). Russian / Chinese names are never added.

Articles, newest first: Defense Express and АрміяInform items already in intelligence.items, the «Оборонка» RSS,
then the Defense Express archive by its monthly sitemaps (only articles whose address speaks of Ukrainian makers,
companies, developers, startups). «Мілітарний» (owner 10.12.2026 «Добавить «Мілітарний»»): its sitemap and posts API
are closed and its RSS holds one item, so its news list is read page by page; its robots.txt asks for 100 seconds
between requests, so a pass makes ONE request there (robots.txt once a day, a list page or one article).
«Оборонка» robots.txt: search=yes, ai-train=no, use=reference — names with a link back are a reference, no training.
"""
import json
import re
import time
import urllib.parse
import urllib.robotparser
import urllib.request
from datetime import date

from . import discovery as X
from .normalize import EXCLUDED_COUNTRIES, name_norm
from .sources.website import UA, _fetch, allowed, to_text
from .store import new_company_id

ITEM_HOSTS = ('defence-ua.com', 'armyinform.com.ua')
RSS = ('https://oboronka.mezha.ua/feed/',)
SITEMAP_INDEX = 'https://defence-ua.com/sitemap/sitemap.xml'
SITEMAP_FROM = '2022-02'  # the archive is read back to the full-scale invasion
SLUG = re.compile(r'vitchizn|kompanij|virobni|rozrobni|startap|brave1|ukroboronprom|ukrajinsk')
# titles of the items already in the base: only the ones about makers (АрміяInform is mostly front news)
TITLE = re.compile(r'компані|виробни|розробни|стартап|brave1|укроборонпром|вітчизнян|підприєм|українськ\w* (дрон|ракет|бпла|нрк|реб)',
                   re.I)
MAX_TEXT = 6000
COUNTERPART = 'defence_media:{host}'

READ_TABLE_SQL = "select to_regclass('companies.media_read') is not null as ok"
ITEMS_SQL = """select i.url, i.title from intelligence.items i
where i.url ~ '^https://(www\\.)?(defence-ua\\.com|armyinform\\.com\\.ua)/'
  {unread}
order by i.published_at desc nulls last limit %(limit)s"""
UNREAD = "and not exists (select 1 from companies.media_read r where r.url = i.url)"
READ_URLS_SQL = "select url from companies.media_read where url = any(%(urls)s)"
CURSOR_SQL = "select cursor from companies.source_state where source = 'ua_media:defence-ua-sitemap'"
SET_CURSOR_SQL = """insert into companies.source_state (source, cursor, consecutive_failures, disabled, updated_at)
values ('ua_media:defence-ua-sitemap', %(cursor)s, 0, false, now())
on conflict (source) do update set cursor = excluded.cursor, updated_at = now()"""
COMPANIES_SQL = X.COMPANIES_SQL
COUNTRY_OF_SQL = "select id, country, excluded_reason from companies.company where id = any(%(ids)s)"
HAS_SIGNAL_SQL = "select 1 from companies.signal where company_id = %(co)s and type = 'news' and url = %(url)s"
SIGNAL_SQL = """insert into companies.signal (company_id, type, layer, counterpart, url, signal_date)
values (%(co)s, 'news', 'D', %(counterpart)s, %(url)s, %(day)s)"""
COUNTRY_SQL = "update companies.company set country = 'UA', updated_at = now() where id = %(co)s and country is null"
READ_SQL = """insert into companies.media_read (url, host, run, outcome, names, signals, created)
values (%(url)s, %(host)s, %(run)s, %(outcome)s, %(names)s, %(signals)s, %(created)s) on conflict (url) do nothing"""

PROMPT = """Below is an article from a Ukrainian defence media outlet.
List the companies it names: businesses such as manufacturers, developers, startups, suppliers, plants.
Leave out people, ministries, state agencies, military units, media outlets, foundations and charities,
countries, and products or weapon names.
For each company give its name exactly as written in the text (the Latin spelling if the text gives one),
whether it is a Ukrainian company (true / false / null when the text does not say), and its role:
"maker" if it makes or develops defence products, "other" otherwise.
Answer with JSON only: {{"companies": [{{"name": "...", "ukrainian": true, "role": "maker"}}]}}

Title: {title}
Text:
{text}"""


def host(url):
    h = (urllib.parse.urlsplit(url).hostname or '').lower()
    return h[4:] if h.startswith('www.') else h


def article_text(raw):
    """The paragraphs of the page (menus and footers mostly fall away); the whole page text if there are none."""
    # <p> or <p class=…>, not <path …> of an icon (10.12.2026: «Мілітарний» pages had the menu in the first «paragraph»)
    ps = [to_text(p) for p in re.findall(r'<p(?:\s[^>]*)?>(.*?)</p>', raw, flags=re.S | re.I)]
    text = '\n'.join(p for p in ps if len(p) > 40) or to_text(raw)
    m = re.search(r'<title[^>]*>(.*?)</title>', raw, flags=re.S | re.I)
    title = to_text(m.group(1)) if m else ''
    return title, text[:MAX_TEXT]


ABBR = re.compile(r'^(.{4,}?)\s*\(([^()]{2,15})\)$')
ALIAS_SQL = """insert into companies.company_alias (company_id, alias, alias_norm, source)
values (%(co)s, %(alias)s, %(alias_norm)s, 'ua_media') on conflict do nothing"""
PAUSE = 1.0  # seconds between article pages (two «Оборонка» pages failed once in the dry run of 05.12.2026)


# --- «Мілітарний» ------------------------------------------------------------------------------------------------
MIL_NEWS = 'https://militarnyi.com/uk/news/'
MIL_ROBOTS = 'https://militarnyi.com/robots.txt'
MIL_SOURCE = 'ua_media:militarnyi'
MIL_DELAY = 100  # robots.txt Crawl-delay: 100 (10.12.2026)
MIL_QUEUE = 30
# its titles name a maker without «компанія»: «Генерал Черешня» вивів на ринок ударний БпЛА «Хмаринка»
MIL_TITLE = re.compile(r'вив(ів|ела|ели|одить) на ринок|представи\w*|презентува\w*|розроби\w*|виробництв\w*|'
                       r'кодифіку\w*|кодифікова\w*|допущен\w* до експлуатації|вітчизнян\w*|'
                       r'українськ\w* (компан|виробни|розробни|стартап)', re.I)
_MIL_LINK = re.compile(r'<a[^>]+href="(https://militarnyi\.com/uk/news/[a-z0-9-]+/)"[^>]*>(.*?)</a>', re.S | re.I)
MIL_STATE_SQL = "select cursor from companies.source_state where source = 'ua_media:militarnyi'"
SET_MIL_SQL = """insert into companies.source_state (source, cursor, consecutive_failures, disabled, updated_at)
values ('ua_media:militarnyi', %(cursor)s, 0, false, now())
on conflict (source) do update set cursor = excluded.cursor, updated_at = now()"""


def mil_listing(raw):
    """[(url, title)] of a news list page; the title is the text of the link (the picture link has its alt)."""
    out = {}
    for url, inner in _MIL_LINK.findall(raw):
        alt = re.search(r'alt="([^"]*)"', inner)
        t = (to_text(inner) or (alt.group(1) if alt else '')).strip()
        out[url] = (out.get(url, '') + ' ' + t).strip()
    return [(u, t) for u, t in out.items() if not u.endswith(('/feed/', '/news/'))]


def mil_wanted(title):
    return bool(TITLE.search(title or '') or MIL_TITLE.search(title or ''))


def mil_robots(opener):
    """(allowed, crawl delay) for the news list by robots.txt."""
    req = urllib.request.Request(MIL_ROBOTS, headers={'User-Agent': UA})
    with opener(req, timeout=20) as r:
        rp = urllib.robotparser.RobotFileParser()
        rp.parse(r.read(200_000).decode('utf-8', 'replace').splitlines())
    return rp.can_fetch(UA, MIL_NEWS) and rp.can_fetch(UA, MIL_NEWS + 'page/2/'), rp.crawl_delay(UA) or 0


def mil_step(state, opener, today, now, read_of):
    """ONE request to «Мілітарний», never sooner than its crawl delay after the last one.
    state: {last, delay, robots_day, robots_ok, fresh_day, page, queue}; read_of(urls) -> set already read.
    Returns (state, (url, raw) of an article or None, note)."""
    s = dict(state or {})
    if now - s.get('last', 0) < s.get('delay', MIL_DELAY):
        return s, None, 'wait'
    s['last'] = now
    if s.get('robots_day') != today.isoformat():
        ok, delay = mil_robots(opener)
        s.update(robots_day=today.isoformat(), robots_ok=ok, delay=max(MIL_DELAY, int(delay)))
        return s, None, 'robots' if ok else 'robots: closed'
    if not s.get('robots_ok'):
        return s, None, 'robots: closed'
    if s.get('queue'):
        url = s['queue'].pop(0)
        return s, _fetch(url, opener), 'article'
    if s.get('fresh_day') != today.isoformat():  # the newest page once a day, then the archive further back
        n, s['fresh_day'] = 1, today.isoformat()
    elif s.get('done'):
        return s, None, 'archive read'
    else:
        n = s.get('page') or 2
        s['page'] = n + 1
    _, raw = _fetch(MIL_NEWS if n == 1 else f'{MIL_NEWS}page/{n}/', opener)
    items = mil_listing(raw)
    if n > 1 and not items:
        s['done'] = True
    want = [u for u, t in items if mil_wanted(t)]
    read = read_of(want) if want else set()
    s['queue'] = [u for u in want if u not in read][:MIL_QUEUE]
    return s, None, f'list {n}: {len(items)} items, {len(s["queue"])} to read'


def split_abbr(name):
    """'Краматорський завод важкого верстатобудування (КЗВВ)' -> (full name, 'КЗВВ'); no brackets -> (name, None)."""
    m = ABBR.match(name)
    return (m.group(1).strip(), m.group(2).strip()) if m else (name, None)


def page(url, opener):
    """The article page; one more try after a pause when the first one fails."""
    try:
        return _fetch(url, opener)
    except Exception:  # noqa: BLE001
        time.sleep(PAUSE * 3)
        return _fetch(url, opener)


def wanted(url, title):
    """An item of the base worth an article read: its title or its address speaks of makers."""
    return bool(TITLE.search(title or '') or SLUG.search(url.rsplit('/', 1)[-1]))


def parse(answer):
    """The model's JSON (possibly inside a code fence) -> [{name, ukrainian, role}]."""
    m = re.search(r'\{.*\}', answer or '', flags=re.S)
    if not m:
        return []
    try:
        got = json.loads(m.group(0))
    except ValueError:
        return []
    out = []
    for c in got.get('companies') or []:
        if not isinstance(c, dict):
            continue
        name = X.clean(str(c.get('name') or ''))
        if name and len(name) <= 80:
            out.append({'name': name, 'ukrainian': c.get('ukrainian') if c.get('ukrainian') in (True, False) else None,
                        'role': 'maker' if c.get('role') == 'maker' else 'other'})
    return out


def in_text(name, text):
    """The name (or its key) is in the article: no names the model made up."""
    n = name_norm(name)
    return len(n) >= 3 and (f' {n} ' in f' {name_norm(text)} ')


# organisations Ukrainian defence media name often that are not companies (associations, state clusters and
# marketplaces, media); the model called NAUDI a maker once (worker pass 05.12.2026 13:03)
NOT_COMPANIES = {name_norm(n) for n in (
    'NAUDI', 'НАУОП', 'Brave1', 'Brave1 Market', 'DOT-Chain', 'DOT-Chain Defence', 'Defence City', 'Defense City',
    'АОЗ', 'Агенція оборонних закупівель', 'ДОТ', 'Державний оператор тилу', 'Міноборони', 'Мінстратегпром',
    'Мінцифри', 'АрміяInform', 'Defense Express', 'Мілітарний', 'Оборонка', 'Getty Images', 'Naval News',
    'Українська рада зброярів', 'Ukrainian Council of Gunsmiths', 'Tech Force', 'TrophyLab')}


def keep(c, text):
    """(ok, reason) for one name of the model."""
    if name_norm(split_abbr(c['name'])[0]) in NOT_COMPANIES or name_norm(c['name']) in NOT_COMPANIES:
        return False, 'not_a_company'
    if not in_text(c['name'], text):
        return False, 'not_in_text'
    if X.NOT_A_BUSINESS.search(c['name']) or '@' in c['name']:
        return False, 'not_a_business'
    return True, None


def sitemap_urls(opener, cursor, months=1):
    """Article addresses of the next month files of the Defense Express archive, newest first.
    cursor: the oldest month already read ('2026-11'), None at the start. Returns (urls, new cursor)."""
    _, raw = _fetch_xml(SITEMAP_INDEX, opener)
    files = sorted({u for u in re.findall(r'<loc>([^<]+)</loc>', raw) if re.search(r'/post-\d{4}-\d{2}\.xml$', u)},
                   reverse=True)
    todo = [u for u in files if month_of(u) >= SITEMAP_FROM and (cursor is None or month_of(u) < cursor)][:months]
    urls = []
    for f in todo:
        _, xml = _fetch_xml(f, opener)
        urls += [u for u in re.findall(r'<loc>([^<]+)</loc>', xml) if SLUG.search(u.rsplit('/', 1)[-1])]
    return urls, (month_of(todo[-1]) if todo else cursor)


def month_of(url):
    m = re.search(r'post-(\d{4}-\d{2})\.xml$', url)
    return m.group(1) if m else ''


def _fetch_xml(url, opener):
    # the usual crawler form of our name: Defense Express answers 500 to the bare «BOHUN-research/1.0» (05.12.2026)
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; BOHUN-research/1.0)',
                                               'Accept': 'application/xml,text/xml'})
    with opener(req, timeout=30) as r:
        return url, r.read(3_000_000).decode('utf-8', 'replace')


def rss_urls(opener):
    out = []
    for feed in RSS:
        try:
            _, xml = _fetch_xml(feed, opener)
            out += [u.strip() for u in re.findall(r'<item>.*?<link>([^<]+)</link>', xml, flags=re.S)]
        except Exception:  # noqa: BLE001 — a feed that does not answer is skipped this pass
            continue
    return out


def plan(names, index, countries):
    """[(name, ukrainian, role)] of one article -> actions: ('signal', id, set_ua) for a company in the base,
    ('new', name) for a new Ukrainian maker, ('skip', reason). countries: id -> (country, excluded_reason)."""
    out = []
    for c in names:
        full, abbr = split_abbr(c['name'])
        match, found = index.match(full, abbr)
        if match in ('linked', 'linked_core'):
            cid = sorted(found)[0]
            ctry, excluded = countries.get(cid, (None, None))
            if excluded:
                out.append(('skip', 'excluded'))
            elif ctry == 'UA' or (ctry is None and c['ukrainian'] is True):
                out.append(('signal', cid, ctry is None))
            else:
                out.append(('skip', 'foreign'))
        elif c['ukrainian'] is True and c['role'] == 'maker' and not X.INVESTOR.search(c['name']):
            out.append(('new', c['name']))
        else:
            out.append(('skip', 'not_ukrainian_maker'))
    return out


def free_ask(env):
    """ask(prompt) over the free model chain of the worker (no paid Gemini key), or None without any key."""
    from . import autofill as A
    from . import products as P
    chain = A.model_chain({k: v for k, v in env.items() if k != 'GEMINI_API_KEY'})
    if not chain:
        return None

    def ask(text):
        last = None
        for p in chain:
            try:
                return P.ask(text, p)
            except Exception as e:  # noqa: BLE001
                last = e
        raise last
    return ask


def run(conn, ask=None, opener=urllib.request.urlopen, limit=4, write=False, minutes=2.0, today=None, log=print,
        trace=None, mil_steps=1, clock=time.time, sleep=time.sleep):
    """One slice. conn: psycopg connection with dict rows (autocommit); ask(prompt) -> text (free model chain).
    Returns the summary (counts only); trace gets {url, names, actions} per article (dry run artifact only)."""
    today, started = today or date.today(), time.monotonic()
    run_label = f'ua_media auto {today.isoformat()}'
    stats = {'articles': 0, 'names': 0, 'kept': 0, 'signals': 0, 'created': 0, 'country_set': 0, 'skipped': {},
             'errors': 0, 'sources': {}}
    table = conn.execute(READ_TABLE_SQL).fetchone()['ok']
    urls = [r['url'] for r in conn.execute(ITEMS_SQL.replace('{unread}', UNREAD if table else ''),
                                           {'limit': 300}).fetchall() if wanted(r['url'], r.get('title'))][:limit * 3]
    stats['sources']['items'] = len(urls)
    rss = rss_urls(opener)
    stats['sources']['rss'] = len(rss)
    urls += rss
    cursor = None
    new_cursor = None
    if table:
        row = conn.execute(CURSOR_SQL).fetchone()
        cursor = row['cursor'] if row else None
    read = set()
    if table and urls:
        read = {r['url'] for r in conn.execute(READ_URLS_SQL, {'urls': urls}).fetchall()}
    todo = [u for u in dict.fromkeys(urls) if u not in read]
    if len(todo) < limit and (cursor or '9999') > SITEMAP_FROM:
        try:
            more, new_cursor = sitemap_urls(opener, cursor)
            stats['sources']['archive'] = len(more)
            if table and more:
                read |= {r['url'] for r in conn.execute(READ_URLS_SQL, {'urls': more}).fetchall()}
            todo += [u for u in more if u not in read and u not in todo]
        except Exception as e:  # noqa: BLE001
            log(f'archive: {type(e).__name__}')
    # «Мілітарний»: one request a pass (a manual run may make more, each after the crawl delay)
    pre = {}
    if table and mil_steps:
        row = conn.execute(MIL_STATE_SQL).fetchone()
        mstate = json.loads(row['cursor']) if row and row['cursor'] else {}
        notes = []

        def read_of(urls):
            return {r['url'] for r in conn.execute(READ_URLS_SQL, {'urls': urls}).fetchall()}
        for i in range(mil_steps):
            if i:
                sleep(mstate.get('delay', MIL_DELAY))
            try:
                mstate, art, note = mil_step(mstate, opener, today, clock(), read_of)
                if art:
                    pre[art[0]] = art[1]
            except Exception as e:  # noqa: BLE001
                note = f'error {type(e).__name__}'
                log(f'militarnyi: {type(e).__name__}')
            notes.append(note)
        stats['sources']['militarnyi'] = notes
        if write:
            conn.execute(SET_MIL_SQL, {'cursor': json.dumps(mstate)})
    todo = [u for u in pre if u not in todo] + todo
    index = X.Index(conn.execute(COMPANIES_SQL).fetchall())
    left = len(todo)
    for url in todo[:max(limit, len(pre))]:
        if time.monotonic() - started > minutes * 60:
            break
        h = host(url)
        one = {'url': url, 'names': [], 'actions': []}
        try:
            if url not in pre and not allowed(url, opener):
                outcome, names = 'robots', []
            else:
                if url in pre:  # read already by the «Мілітарний» step, after its crawl delay
                    raw = pre[url]
                else:
                    time.sleep(PAUSE)
                    _, raw = page(url, opener)
                title, text = article_text(raw)
                names = parse(ask(PROMPT.format(title=title, text=text))) if ask else []
                outcome = 'read'
            stats['articles'] += 1
            stats['names'] += len(names)
            kept = []
            for c in names:
                ok, why = keep(c, text if outcome == 'read' else '')
                if ok:
                    kept.append(c)
                else:
                    stats['skipped'][why] = stats['skipped'].get(why, 0) + 1
            stats['kept'] += len(kept)
            ids = [sorted(f)[0] for c in kept for m, f in [index.match(*split_abbr(c['name']))] if m in ('linked', 'linked_core')]
            countries = {r['id']: (r['country'], r['excluded_reason'])
                         for r in conn.execute(COUNTRY_OF_SQL, {'ids': ids}).fetchall()} if ids else {}
            actions = plan(kept, index, countries)
            one['names'], one['actions'] = kept, actions
            for a in actions:
                if a[0] == 'skip':
                    stats['skipped'][a[1]] = stats['skipped'].get(a[1], 0) + 1
            signals = created = 0
            if write:
                with conn.transaction():
                    new_ids = {}
                    for a in actions:
                        if a[0] == 'new':
                            k = X.brand_key(a[1])
                            if k in new_ids:
                                continue
                            cid = new_company_id()
                            full, abbr = split_abbr(a[1])
                            conn.execute(X.INSERT_COMPANY_SQL, {
                                'id': cid, 'name': full, 'name_norm': name_norm(full), 'country': 'UA',
                                'status': 'candidate', 'excluded_reason': None,
                                'flags': json.dumps(['from_defence_media', 'ua_media'])})
                            if abbr and name_norm(abbr):
                                conn.execute(ALIAS_SQL, {'co': cid, 'alias': abbr, 'alias_norm': name_norm(abbr)})
                            new_ids[k] = cid
                            created += 1
                            target, set_ua = cid, False
                        elif a[0] == 'signal':
                            target, set_ua = a[1], a[2]
                        else:
                            continue
                        if not conn.execute(HAS_SIGNAL_SQL, {'co': target, 'url': url}).fetchone():
                            conn.execute(SIGNAL_SQL, {'co': target, 'counterpart': COUNTERPART.format(host=h),
                                                      'url': url, 'day': today})
                            signals += 1
                        if set_ua:
                            stats['country_set'] += conn.execute(COUNTRY_SQL, {'co': target}).rowcount or 0
                    if table:
                        conn.execute(READ_SQL, {'url': url, 'host': h, 'run': run_label, 'outcome': outcome,
                                                'names': len(names), 'signals': signals, 'created': created})
                if created:  # the next article finds the new companies
                    index = X.Index(conn.execute(COMPANIES_SQL).fetchall())
            else:
                signals = sum(1 for a in actions if a[0] in ('signal', 'new'))
                created = sum(1 for a in actions if a[0] == 'new')
            stats['signals'] += signals
            stats['created'] += created
        except Exception as e:  # noqa: BLE001 — one article must not stop the slice
            stats['errors'] += 1
            one['error'] = type(e).__name__
            log(f'{h}: {type(e).__name__}')
        if trace is not None:
            trace.append(one)
    if write and table and new_cursor and new_cursor != cursor and \
            not [u for u in todo[max(limit, len(pre)):] if u not in read]:
        conn.execute(SET_CURSOR_SQL, {'cursor': new_cursor})
    stats['queue_left'] = max(0, left - max(limit, len(pre)))
    log(json.dumps({k: v for k, v in stats.items()}))
    return stats
