"""Two-tier card by triangulation (EXP-036 DESIGN v3): offline tests."""
import io
import unittest

from collectors.companies import triangulate as T

SOFF = ('<html><body><h1>TK Tech AB</h1><p>Land Sverige</p><a href="https://www.facebook.com/soff">fb</a>'
        '<a href="https://www.tk-tech.se/">www.tk-tech.se/</a></body></html>')
AIAD = '<a href="https://www.confindustria.it/home">C</a><a href="http://www.fabaris.it/">x</a>'
SITE = ('<html><head><title>TK Tech</title></head><body><p>TK Tech AB designs military radio masts for the armed '
        'forces.</p><a href="/kontakt">Kontakt</a></body></html>')
KONTAKT = '<p>TK Tech AB, Org.nr 556677-8899, Box 1, Sverige. Kontakta Anna Svensson, anna@tk-tech.se</p>'


class Resp(io.BytesIO):
    def __init__(self, body, url):
        super().__init__(body.encode())
        self.url, self.headers = url, {'Content-Type': 'text/html'}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener_for(pages):
    def opener(req, timeout=None):
        url = req.full_url if hasattr(req, 'full_url') else req
        if url.endswith('/robots.txt'):
            raise OSError('no robots')
        if url not in pages:
            raise OSError('not found ' + url)
        return Resp(pages[url], url)
    return opener


class Triangulate(unittest.TestCase):
    def test_member_site_from_association_page(self):
        self.assertEqual(T.member_site('TK Tech AB', SOFF, 'https://soff.se/medlem/tk-tech-ab/'), 'https://www.tk-tech.se/')
        self.assertIsNone(T.member_site('INTECH MICROWAVES S.r.l.', AIAD, 'https://aiad.it/x/'))

    def test_legal_entity_name_and_numbers(self):
        got = T.legal_entity('Impressum: Hensoldt Sensors GmbH, Amtsgericht München HRB 205706. USt-IdNr.: DE 289 486 735. '
                             'Hosting: Strato AG', 'Hensoldt Sensors GmbH')
        self.assertEqual(got['legal_name'], 'Hensoldt Sensors GmbH')
        self.assertEqual(got['numbers'], {'DE_HR': 'HRB205706', 'VAT': 'DE289486735'})
        self.assertEqual(T.legal_entity('IČO: 27082440, Praha', 'X')['numbers'], {'CZ_ICO': '27082440'})

    def test_country_needs_two_agreeing_votes_unless_in_the_base(self):
        self.assertEqual(T.country('FR', [('association', 'CA')]), ('FR', 'base'))
        self.assertEqual(T.country(None, [('association', 'SE'), ('domain', 'SE')])[0], 'SE')
        self.assertIsNone(T.country(None, [('association', 'CA')])[0])
        self.assertIsNone(T.country(None, [('association', 'CA'), ('legal page', 'US')])[0])

    def test_linkedin_only_from_a_search_result_title(self):
        res = [{'url': 'https://www.linkedin.com/company/tk-tech-ab', 'title': 'TK Tech AB | LinkedIn'},
               {'url': 'https://www.linkedin.com/in/someone', 'title': 'TK Tech AB engineer'}]
        self.assertEqual(T.linkedin_hit('TK Tech AB', res), 'https://www.linkedin.com/company/tk-tech-ab')
        self.assertIsNone(T.linkedin_hit('TK Tech AB', res[1:]))

    def test_tiers_and_level(self):
        base = {'website': 'https://x.se/', 'country': 'SE', 'sources': ['association:soff.se'], 'defence_body': 'soff.se'}
        mil = [{'name': 'M1', 'kind': 'product', 'specialized': True}]
        self.assertEqual(T.tier({**base, 'products': mil}), ('brand_profile', 'L1 candidate', []))
        self.assertEqual(T.tier({**base, 'products': []})[1], 'L0 (membership only)')
        self.assertEqual(T.tier({**base, 'country': None})[0::2], ('missing', ['country']))
        full = {**base, 'products': mil, 'register': {'decision': 'matched'}, 'gate': 'pass'}
        self.assertEqual(T.tier(full)[0], 'full_card')

    def test_examine_whole_company_without_people(self):
        pages = {'https://soff.se/medlem/tk-tech-ab/': SOFF, 'https://www.tk-tech.se/': SITE,
                 'https://www.tk-tech.se/kontakt': KONTAKT}
        c = {'id': 'co_1', 'name': 'TK Tech AB', 'country': None, 'website': None, 'ids': {}}
        sig = [{'type': 'association', 'layer': 'D', 'url': 'https://soff.se/medlem/tk-tech-ab/'}]
        row = T.examine(c, sig, 0, search=lambda q: 1 / 0, opener=opener_for(pages),
                        products=lambda co, site: [{'name': 'TK mast', 'kind': 'product', 'specialized': True,
                                                    'url': site}],
                        register=lambda n, legal, cc: {'decision': 'not_checked'}, budget={'left': 0})
        self.assertEqual((row['website'], row['website_via']), ('https://www.tk-tech.se/', 'association page'))
        self.assertEqual(row['country'], 'SE')
        self.assertEqual(row['legal_name'], 'TK Tech AB')
        self.assertEqual(row['register_numbers'], {'SE_ORGNR': '556677-8899'})
        self.assertEqual((row['tier'], row['level']), ('brand_profile', 'L1 candidate'))
        self.assertNotIn('Svensson', str(row))
        self.assertNotIn('@', str(row))


if __name__ == '__main__':
    unittest.main()
