"""Companies named by Ukrainian defence media (EXP-036, 05.12.2026): offline tests."""
import json
import unittest

from collectors.companies import discovery as X
from collectors.companies import ua_media as U
from tests.companies.test_triangulate import Resp

U.PAUSE = 0

ARTICLE = 'https://defence-ua.com/news/ukrajinska_kompanija_skyeton_pokazala_dron-25000.html'
PAGE = ('<html><head><title>Українська компанія Skyeton показала дрон</title></head><body><nav>Головна Новини</nav>'
        '<p>Українська компанія Skyeton показала новий розвідувальний дрон Raybird для ЗСУ на виставці.</p>'
        '<p>Разом з нею працює TAF Industries, а також німецька Rheinmetall та стартап Новий Дрон Тех.</p>'
        '<p>Про це повідомив Олександр Петренко з Міноборони України.</p></body></html>')
INDEX = '<sitemapindex><sitemap><loc>https://defence-ua.com/sitemap/sitemap-misc.xml</loc></sitemap>' \
        '<sitemap><loc>https://defence-ua.com/sitemap/post-2026-11.xml</loc></sitemap>' \
        '<sitemap><loc>https://defence-ua.com/sitemap/post-2026-10.xml</loc></sitemap>' \
        '<sitemap><loc>https://defence-ua.com/sitemap/post-2021-01.xml</loc></sitemap></sitemapindex>'
NOV = f'<urlset><url><loc>{ARTICLE}</loc></url>' \
      '<url><loc>https://defence-ua.com/news/f_35_dlja_polschi-24999.html</loc></url></urlset>'
COMPANIES = [{'id': 'co_sky', 'name': 'Skyeton', 'aliases': []}, {'id': 'co_rh', 'name': 'Rheinmetall', 'aliases': []},
             {'id': 'co_ru', 'name': 'Kalashnikov Concern', 'aliases': []}]
ANSWER = json.dumps({'companies': [
    {'name': 'Skyeton', 'ukrainian': True, 'role': 'maker'},
    {'name': 'TAF Industries', 'ukrainian': True, 'role': 'maker'},
    {'name': 'Rheinmetall', 'ukrainian': False, 'role': 'maker'},
    {'name': 'Новий Дрон Тех', 'ukrainian': True, 'role': 'maker'},
    {'name': 'Made Up Systems', 'ukrainian': True, 'role': 'maker'},
    {'name': 'Міноборони України', 'ukrainian': True, 'role': 'other'}]})


def opener_for(pages):
    def opener(req, timeout=None):
        url = req.full_url if hasattr(req, 'full_url') else req
        if url.endswith('/robots.txt'):
            raise OSError('no robots')
        if url not in pages:
            raise OSError('not found ' + url)
        r = Resp(pages[url], url)
        if url.endswith('.xml') or url.endswith('/feed/'):
            r.headers = {'Content-Type': 'application/xml'}
        return r
    return opener


class Conn:
    """Answers the selects of one pass; records the writes."""
    def __init__(self, table=True, items=(), countries=None):
        self.done, self.table, self.items = [], table, list(items)
        self.countries = countries or {'co_sky': ('UA', None), 'co_rh': ('DE', None), 'co_ru': ('RU', 'legal_country_RU')}

    def execute(self, sql, params=None):
        self.done.append((sql, params))
        rows = []
        if 'to_regclass' in sql:
            rows = [{'ok': self.table}]
        elif sql.startswith('select i.url'):
            rows = self.items
        elif sql == U.COMPANIES_SQL:
            rows = COMPANIES
        elif sql.startswith('select id, country'):
            rows = [{'id': i, 'country': c, 'excluded_reason': e} for i, (c, e) in self.countries.items()
                    if i in params['ids']]
        return type('R', (), {'fetchall': lambda s: rows, 'fetchone': lambda s: rows[0] if rows else None,
                              'rowcount': 1})()

    def transaction(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class UaMedia(unittest.TestCase):
    def test_parse_keeps_names_and_flags(self):
        got = U.parse('```json\n' + ANSWER + '\n```')
        self.assertEqual(got[0], {'name': 'Skyeton', 'ukrainian': True, 'role': 'maker'})
        self.assertEqual(U.parse('no json'), [])
        self.assertEqual(U.parse('{"companies": [{"name": "X Corp", "ukrainian": "yes"}]}')[0]['ukrainian'], None)

    def test_name_must_be_in_the_text(self):
        _, text = U.article_text(PAGE)
        self.assertTrue(U.in_text('Skyeton', text))
        self.assertTrue(U.in_text('TAF Industries', text))
        self.assertFalse(U.in_text('Made Up Systems', text))
        self.assertNotIn('Головна Новини', text)  # menus fall away

    def test_plan(self):
        index = X.Index(COMPANIES)
        names = [{'name': 'Skyeton', 'ukrainian': True, 'role': 'maker'},
                 {'name': 'TAF Industries', 'ukrainian': True, 'role': 'maker'},
                 {'name': 'Rheinmetall', 'ukrainian': False, 'role': 'maker'},
                 {'name': 'Kalashnikov Concern', 'ukrainian': False, 'role': 'maker'},
                 {'name': 'Some Partner', 'ukrainian': None, 'role': 'maker'},
                 {'name': 'UA Ventures Fund', 'ukrainian': True, 'role': 'maker'}]
        got = U.plan(names, index, {'co_sky': ('UA', None), 'co_rh': ('DE', None), 'co_ru': ('RU', 'x')})
        self.assertEqual(got, [('signal', 'co_sky', False), ('new', 'TAF Industries'), ('skip', 'foreign'),
                               ('skip', 'excluded'), ('skip', 'not_ukrainian_maker'), ('skip', 'not_ukrainian_maker')])
        # a company of the base without a country, named Ukrainian by the article: signal and country UA
        self.assertEqual(U.plan(names[:1], index, {'co_sky': (None, None)}), [('signal', 'co_sky', True)])

    def test_archive_reads_one_month_back_and_only_maker_articles(self):
        pages = {U.SITEMAP_INDEX: INDEX, 'https://defence-ua.com/sitemap/post-2026-11.xml': NOV}
        urls, cursor = U.sitemap_urls(opener_for(pages), None)
        self.assertEqual((urls, cursor), ([ARTICLE], '2026-11'))
        pages['https://defence-ua.com/sitemap/post-2026-10.xml'] = '<urlset></urlset>'
        self.assertEqual(U.sitemap_urls(opener_for(pages), '2026-11'), ([], '2026-10'))
        self.assertEqual(U.sitemap_urls(opener_for(pages), '2022-02'), ([], '2022-02'))  # before 2022-02: done

    def test_abbreviation_in_brackets_becomes_an_alias(self):
        self.assertEqual(U.split_abbr('Краматорський завод важкого верстатобудування (КЗВВ)'),
                         ('Краматорський завод важкого верстатобудування', 'КЗВВ'))
        self.assertEqual(U.split_abbr('Skyeton'), ('Skyeton', None))
        index = X.Index(COMPANIES + [{'id': 'co_k', 'name': 'КЗВВ', 'aliases': []}])
        got = U.plan([{'name': 'Краматорський завод важкого верстатобудування (КЗВВ)', 'ukrainian': True, 'role': 'maker'}],
                     index, {'co_k': ('UA', None)})
        self.assertEqual(got, [('signal', 'co_k', False)])

    def test_associations_and_state_bodies_are_not_companies(self):
        text = 'Члени NAUDI та Brave1 разом з компанією Skyeton'
        self.assertEqual(U.keep({'name': 'NAUDI', 'ukrainian': True, 'role': 'maker'}, text), (False, 'not_a_company'))
        self.assertEqual(U.keep({'name': 'Brave1', 'ukrainian': True, 'role': 'maker'}, text), (False, 'not_a_company'))
        self.assertEqual(U.keep({'name': 'Skyeton', 'ukrainian': True, 'role': 'maker'}, text), (True, None))

    def test_items_only_about_makers(self):
        self.assertTrue(U.wanted('https://armyinform.com.ua/2026/12/01/x/', 'Кількість резидентів Defence City зросла до 70 підприємств'))
        self.assertFalse(U.wanted('https://armyinform.com.ua/2026/12/04/y/', 'Зеленський нагородив артилеристів'))

    def test_run_writes_signals_and_new_ukrainian_makers(self):
        pages = {ARTICLE: PAGE, U.RSS[0]: '<rss></rss>', U.SITEMAP_INDEX: '<x/>'}
        conn = Conn(items=[{'url': ARTICLE, 'title': 'Українська компанія Skyeton показала дрон'}])
        trace = []
        s = U.run(conn, ask=lambda p: ANSWER, opener=opener_for(pages), write=True, log=lambda *a: None, trace=trace)
        self.assertEqual((s['articles'], s['created'], s['signals'], s['errors']), (1, 2, 3, 0))
        self.assertEqual(s['skipped'].get('not_in_text'), 1)
        self.assertEqual(s['skipped'].get('foreign'), 1)
        new = [p for q, p in conn.done if q == X.INSERT_COMPANY_SQL]
        self.assertEqual(sorted(p['name'] for p in new), sorted(['TAF Industries', 'Новий Дрон Тех']))
        self.assertTrue(all(p['country'] == 'UA' and 'ua_media' in p['flags'] for p in new))
        sig = [p for q, p in conn.done if q == U.SIGNAL_SQL]
        self.assertTrue(all(p['counterpart'] == 'defence_media:defence-ua.com' and p['url'] == ARTICLE for p in sig))
        self.assertTrue(any(q == U.READ_SQL for q, _ in conn.done))

    def test_dry_run_writes_nothing_and_works_without_the_table(self):
        pages = {ARTICLE: PAGE, U.RSS[0]: '<rss></rss>', U.SITEMAP_INDEX: '<x/>'}
        conn = Conn(table=False, items=[{'url': ARTICLE, 'title': 'компанія'}])
        s = U.run(conn, ask=lambda p: ANSWER, opener=opener_for(pages), write=False, log=lambda *a: None)
        self.assertEqual((s['articles'], s['created'], s['signals']), (1, 2, 3))
        self.assertFalse([q for q, _ in conn.done if q.lstrip().startswith(('insert', 'update'))])
        self.assertFalse([q for q, _ in conn.done if 'media_read' in q and 'to_regclass' not in q])

    def test_one_failing_article_does_not_stop_the_slice(self):
        pages = {U.RSS[0]: '<rss></rss>', U.SITEMAP_INDEX: '<x/>'}
        conn = Conn(items=[{'url': ARTICLE, 'title': 'компанія'}])
        s = U.run(conn, ask=lambda p: ANSWER, opener=opener_for(pages), write=True, log=lambda *a: None)
        self.assertEqual((s['errors'], s['created']), (1, 0))


class Militarnyi(unittest.TestCase):
    """«Мілітарний» (10.12.2026): one request a pass, 100 s apart (robots.txt Crawl-delay)."""
    LIST = ('<a href="https://militarnyi.com/uk/news/general-chereshnya-vyviv-na-rynok-hmarynka/">'
            '<img src="x.jpg" alt="«Генерал Черешня» вивів на ринок ударний БпЛА «Хмаринка»"></a>'
            '<a href="https://militarnyi.com/uk/news/general-chereshnya-vyviv-na-rynok-hmarynka/">«Генерал Черешня» вивів на ринок</a>'
            '<a href="https://militarnyi.com/uk/news/rf-zayavyly-pro-vtratu-vijskovogo-litaka/">РФ заявили про втрату літака</a>'
            '<a href="https://militarnyi.com/uk/news/feed/">RSS</a>')
    ROBOTS = 'User-agent: *\nDisallow: /wp-admin/\nDisallow: /*?page=\nCrawl-delay: 100\n'
    ART = 'https://militarnyi.com/uk/news/general-chereshnya-vyviv-na-rynok-hmarynka/'

    def pages(self, robots=None):
        asked = []

        def opener(req, timeout=None):
            url = req.full_url if hasattr(req, 'full_url') else req
            asked.append(url)
            body = {U.MIL_ROBOTS: robots or self.ROBOTS, U.MIL_NEWS: self.LIST, self.ART: PAGE,
                    U.MIL_NEWS + 'page/2/': '<html></html>'}.get(url)
            if body is None:
                raise OSError('not found ' + url)
            r = Resp(body, url)
            r.headers = {'Content-Type': 'text/plain' if url.endswith('.txt') else 'text/html'}
            return r
        return opener, asked

    def test_list_titles_and_wanted(self):
        items = U.mil_listing(self.LIST)
        self.assertEqual([u for u, _ in items], [self.ART, 'https://militarnyi.com/uk/news/rf-zayavyly-pro-vtratu-vijskovogo-litaka/'])
        self.assertTrue(U.mil_wanted(items[0][1]))
        self.assertFalse(U.mil_wanted(items[1][1]))

    def test_one_request_a_step_and_the_delay(self):
        from datetime import date
        opener, asked = self.pages()
        day = date(2026, 12, 10)
        s, art, note = U.mil_step({}, opener, day, 1000, lambda urls: set())
        self.assertEqual((note, len(asked), s['delay']), ('robots', 1, 100))
        s, art, note = U.mil_step(s, opener, day, 1050, lambda urls: set())
        self.assertEqual((note, len(asked)), ('wait', 1))  # 50 s later: nothing
        s, art, note = U.mil_step(s, opener, day, 1100, lambda urls: set())
        self.assertEqual((note, s['queue'], len(asked)), ('list 1: 2 items, 1 to read', [self.ART], 2))
        s, art, note = U.mil_step(s, opener, day, 1200, lambda urls: set())
        self.assertEqual((note, art[0], s['queue'], len(asked)), ('article', self.ART, [], 3))
        s, art, note = U.mil_step(s, opener, day, 1300, lambda urls: set())
        self.assertEqual((note, s['page'], s.get('done')), ('list 2: 0 items, 0 to read', 3, True))
        s, art, note = U.mil_step(s, opener, day, 1400, lambda urls: set())
        self.assertEqual((note, len(asked)), ('archive read', 4))

    def test_icon_paths_are_not_paragraphs(self):
        raw = ('<svg><path d="M1 2"></path></svg><nav>Новини Статті Блоги Відеоконтент Спецпроекти Про нас Альянс</nav>'
               '<p>Українська компанія «Генерал Черешня» кодифікувала ударний безпілотник «Хмаринка».</p>')
        self.assertTrue(U.article_text(raw)[1].startswith('Українська компанія'))

    def test_run_reads_the_queued_article_once_and_keeps_the_state(self):
        import json as J
        from datetime import date
        state = {'last': 0, 'delay': 100, 'robots_day': '2026-12-10', 'robots_ok': True, 'fresh_day': '2026-12-10',
                 'queue': [self.ART]}

        class C(Conn):
            def execute(c, sql, params=None):
                if sql == U.MIL_STATE_SQL:
                    c.done.append((sql, params))
                    return type('R', (), {'fetchone': lambda s: {'cursor': J.dumps(state)}, 'fetchall': lambda s: []})()
                return Conn.execute(c, sql, params)
        opener, asked = self.pages()
        conn = C()
        pages = dict(zip([U.RSS[0], U.SITEMAP_INDEX], ['<rss></rss>', '<x/>']))
        base = opener_for(pages)

        def both(req, timeout=None):
            url = req.full_url if hasattr(req, 'full_url') else req
            return opener(req, timeout) if 'militarnyi' in url else base(req, timeout)
        s = U.run(conn, ask=lambda p: ANSWER, opener=both, write=True, today=date(2026, 12, 10), log=lambda *a: None,
                  clock=lambda: 10_000)
        self.assertEqual(s['sources']['militarnyi'], ['article'])
        self.assertEqual([u for u in asked if 'militarnyi' in u], [self.ART])  # no robots.txt again, no retry
        saved = [J.loads(p['cursor']) for q, p in conn.done if q == U.SET_MIL_SQL]
        self.assertEqual((saved[0]['queue'], saved[0]['last']), ([], 10_000))
        self.assertTrue(any(q == U.READ_SQL and p['host'] == 'militarnyi.com' for q, p in conn.done))

    def test_read_articles_are_not_queued_and_closed_robots_stop(self):
        from datetime import date
        opener, asked = self.pages()
        s = {'last': 0, 'delay': 100, 'robots_day': '2026-12-10', 'robots_ok': True}
        s, _, _ = U.mil_step(s, opener, date(2026, 12, 10), 500, lambda urls: set(urls))
        self.assertEqual(s['queue'], [])
        opener, asked = self.pages(robots='User-agent: *\nDisallow: /\n')
        s, _, note = U.mil_step({}, opener, date(2026, 12, 10), 500, lambda urls: set())
        self.assertEqual(note, 'robots: closed')
        s, _, note = U.mil_step(s, opener, date(2026, 12, 10), 700, lambda urls: set())
        self.assertEqual((note, len(asked)), ('robots: closed', 1))


if __name__ == '__main__':
    unittest.main()
