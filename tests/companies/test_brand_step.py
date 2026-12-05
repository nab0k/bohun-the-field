"""Brand profile step (EXP-036 DESIGN v4): offline tests."""
import unittest

from collectors.companies import brand_step as B

ROW = {'tier': 'brand_profile', 'level': 'L1 candidate', 'defence_body': 'soff.se', 'website': 'https://www.tk-tech.se/',
       'website_via': 'association page', 'country': 'SE', 'country_how': 'association+domain',
       'sources': ['association:soff.se'], 'legal_name': 'TK Tech AB', 'register_numbers': {'SE_ORGNR': '556677-8899'},
       'other_entity': None, 'missing': [],
       'evidence': [{'label': 'association:soff.se', 'url': 'https://soff.se/medlem/tk-tech-ab/'}],
       'products': [{'name': 'TK mast', 'kind': 'product', 'specialized': True, 'url': 'https://www.tk-tech.se/mast',
                     'quote': 'TK mast for the armed forces'},
                    {'name': 'No quote', 'kind': 'product', 'specialized': False, 'url': 'https://www.tk-tech.se/', 'quote': None}]}
CO = {'id': 'co_1', 'name': 'TK Tech AB', 'country': None, 'website': None}


class Conn:
    """Records the statements; answers the selects of one pass."""
    def __init__(self, table=True, searched=0):
        self.done, self.table, self.searched = [], table, searched

    def execute(self, sql, params=None):
        self.done.append((sql, params))
        rows = []
        if sql.startswith('select c.id, c.name'):
            rows = [{'id': 'co_1', 'name': 'TK Tech AB', 'country': None, 'website': None}]
        elif 'to_regclass' in sql:
            rows = [{'ok': self.table}]
        elif sql is B.SEARCHED_TODAY_SQL:
            rows = [{'n': self.searched}]
        return type('R', (), {'fetchall': lambda s: rows, 'fetchone': lambda s: rows[0] if rows else None})()

    def transaction(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class BrandStep(unittest.TestCase):
    def test_profile_claims_cite_https_pages_and_keep_no_people(self):
        data = B.profile(CO, ROW, 'B4BP auto 2026-12-04')
        refs = [c['ref'] for c in data['claims']]
        self.assertEqual(refs, ['b4p:tier', 'b4p:website', 'b4p:country', 'b4p:legal_name', 'b4p:numbers', 'b4p:prod1'])
        self.assertTrue(all(s['url'].startswith('https://') for s in data['sources']))
        self.assertIn('b4p:ev:1', data['claims'][0]['srcs'])
        self.assertTrue(all(c['ref'].startswith('b4p:') for c in data['claims']))  # never b4: (site export, autofill)

    def test_no_profile_without_the_tier_or_an_https_site(self):
        self.assertIsNone(B.profile(CO, {**ROW, 'tier': 'missing'}, 'r'))
        self.assertIsNone(B.profile(CO, {**ROW, 'website': 'http://www.tk-tech.se/'}, 'r'))
        with self.assertRaises(AssertionError):
            B.profile(CO, {**ROW, 'legal_name': 'mail info@tk-tech.se'}, 'r')

    def test_base_changes_fill_only_gaps(self):
        got = B.base_changes(CO, ROW)
        self.assertEqual((got['website'], got['country']), ('https://www.tk-tech.se/', 'SE'))
        self.assertIsNone(B.base_changes(CO, {**ROW, 'tier': 'missing', 'missing': ['country']})['website'])
        got = B.base_changes({**CO, 'website': 'https://old.se/', 'country': 'SE'}, {**ROW, 'country_how': 'base'})
        self.assertEqual((got['website'], got['country']), (None, None))
        pl = B.base_changes(CO, {**ROW, 'country': 'PL', 'register_numbers': {'PL_KRS': '0000657652', 'PL_NIP': '759-161-51-38'}})
        self.assertEqual(sorted(pl['ids']), [('KRS', '0000657652'), ('NATIONAL:PL', '7591615138')])

    def test_dry_run_writes_nothing(self):
        conn = Conn()
        s = B.run(conn, examine=lambda *a, **k: ROW, write=False)
        self.assertEqual((s['outcomes'], s['claims']), ({'profile': 1}, 6))
        self.assertFalse([q for q, _ in conn.done if q.lstrip().lower().startswith(('insert', 'update', 'with'))])

    def test_write_replaces_the_old_profile_and_records_the_attempt(self):
        conn = Conn()
        B.run(conn, examine=lambda *a, **k: ROW, write=True)
        done = [q for q, _ in conn.done]
        self.assertLess(done.index(B.SUPERSEDE_SQL), done.index(B.A.WRITE_SQL))
        self.assertIn(B.ATTEMPT_SQL, done)
        self.assertIn(B.WEBSITE_SQL, done)
        conn = Conn(table=False)  # before the migration: no attempt row, the rest is written
        B.run(conn, examine=lambda *a, **k: ROW, write=True)
        self.assertNotIn(B.ATTEMPT_SQL, [q for q, _ in conn.done])

    def test_attempt_filter_only_when_the_table_exists(self):
        self.assertNotIn('brand_attempt', B.candidates_sql(False))
        self.assertIn('brand_attempt', B.candidates_sql(True))
        self.assertNotIn('{recent}', B.candidates_sql(True))

    def test_daily_search_cap(self):
        seen = []

        def ex(c, sig, men, search, budget=None, **k):
            seen.append(budget['left'])
            return {**ROW, 'tier': 'missing', 'missing': ['website']}
        conn = Conn(searched=30)
        B.run(conn, examine=ex, write=False)
        self.assertEqual(seen, [0])
        self.assertIn("coalesce(c.website, '') <> ''", [q for q, _ in conn.done if q.startswith('select c.id')][0])
        seen.clear()
        B.run(Conn(searched=29), examine=ex, write=False, limit=3)
        self.assertEqual(seen, [1])

    def test_one_failing_company_does_not_stop_the_step(self):
        s = B.run(Conn(), examine=lambda *a, **k: 1 / 0, write=False, log=lambda *a: None)
        self.assertEqual(s['outcomes'], {'error': 1})


if __name__ == '__main__':
    unittest.main()
