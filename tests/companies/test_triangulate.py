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
        full = {**base, 'products': mil, 'register': {'decision': 'matched'}, 'gate': 'pass', 'card_level': 'L1'}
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
    def test_cut_or_group_legal_names_are_not_the_company(self):
        self.assertIsNone(T.legal_entity('we build aviation Systems GmbH, Wien', 'RO-RA Aviation Systems GmbH')['legal_name'])
        self.assertIsNone(T.legal_entity('Servis Čáslav s.r.o', 'TRUCK SERVIS Čáslav s.r.o.')['legal_name'])
        got = T.legal_entity('© Terma A/S. All rights reserved', 'Terma Technologies GmbH')
        self.assertEqual((got['legal_name'], got['other_entity']), (None, 'Terma A/S'))
        got = T.legal_entity('Advenica AB, Malmö', 'Advenica Oy')
        self.assertEqual((got['legal_name'], got['other_entity']), (None, 'Advenica AB'))

    def test_krs_is_not_a_nip(self):
        got = T.legal_entity('ZURAD Sp. z o.o., KRS: 7591615138, NIP: 7591615138', 'Zurad Sp. z o.o.')
        self.assertNotIn('PL_KRS', got['numbers'])
        self.assertEqual(T.legal_entity('KRS 0000657652', 'X')['numbers'], {'PL_KRS': '0000657652'})

    def test_third_party_page_counts_own_page_does_not(self):
        pages = {'https://www.allsat.cz/': '<p>ALLSAT s.r.o. satellite systems</p>'}
        c = {'id': 'co_2', 'name': 'ALLSAT s.r.o.', 'country': 'CZ', 'website': 'https://www.allsat.cz/', 'ids': {}}
        own = [{'type': 'association', 'url': 'https://www.allsat.cz/kontakty/'}]
        gov = own + [{'type': 'association', 'url': 'https://www.evi.gv.at/f/285196g'}]
        kw = dict(opener=opener_for(pages), register=lambda *a: {'decision': 'not_checked'}, budget={'left': 0})
        self.assertEqual(T.examine(c, own, 0, **kw)['missing'], ['independent source'])
        row = T.examine(c, gov, 0, **kw)
        self.assertEqual((row['tier'], row['sources']), ('brand_profile', ['page:evi.gv.at']))

    def test_name_without_legal_form_takes_the_form_of_its_legal_page(self):
        self.assertEqual(T.legal_entity('FERONYL s.r.o., IČO 12345678', 'FERONYL')['legal_name'], 'FERONYL s.r.o')

    def test_common_words_do_not_tie_a_site_to_the_company(self):
        self.assertFalse(T.looks_like('Fabaris Systems', 'https://www.systems-tech.com/'))
        self.assertFalse(T.site_names_company('Fabaris Systems', 'Welcome to Fabaris, a bakery'))
        self.assertTrue(T.site_names_company('Fabaris Systems', 'Fabaris Systems builds radars'))
        self.assertFalse(T.site_names_company('Defence Tech Ltd', 'We are a defence and tech blog'))

    def test_l0_card_is_not_a_full_card(self):
        base = {'website': 'https://x.se/', 'country': 'SE', 'sources': ['association:soff.se'],
                'defence_body': 'soff.se', 'register': {'decision': 'matched'}, 'gate': 'pass'}
        self.assertEqual(T.tier({**base, 'card_level': 'L0'})[0], 'brand_profile')
        self.assertEqual(T.tier({**base, 'card_level': 'L2'})[0], 'full_card')

    def test_without_a_site_only_a_known_third_party_page_counts(self):
        c = {'id': 'co_3', 'name': 'Zeta Optics', 'country': 'CZ', 'website': None, 'ids': {}}
        kw = dict(opener=opener_for({}), register=lambda *a: {'decision': 'not_checked'})
        other = [{'type': 'association', 'url': 'https://www.zo-group.eu/about'}]
        self.assertEqual(T.examine(c, other, 0, **kw)['sources'], [])
        media = [{'type': 'exhibition', 'url': 'https://www.armyrecognition.com/zeta'}]
        self.assertEqual(T.examine(c, media, 0, **kw)['sources'], ['page:armyrecognition.com'])


    def test_list_page_site_must_be_the_name_itself(self):
        self.assertFalse(T.same_name('Rolls-Royce', 'https://www.rolls-roycemotorcars.com/'))
        self.assertTrue(T.same_name('Red Cat Holdings Inc.', 'https://www.redcatholdings.com/'))

    def test_member_page_does_not_repeat_the_association_country(self):
        cadsi = '<p>Viasat Inc. Canada member. Canada Canada</p>'
        pages = {'https://defenceandsecurity.ca/members/viasat': cadsi}
        c = {'id': 'co_4', 'name': 'Viasat', 'country': None, 'website': None, 'ids': {}}
        sig = [{'type': 'association', 'url': 'https://defenceandsecurity.ca/members/viasat'}]
        row = T.examine(c, sig, 0, opener=opener_for(pages), register=lambda *a: {'decision': 'not_checked'})
        self.assertIsNone(row['country'])


    def test_defence_media_article_is_a_source_and_evidence(self):
        c = {'id': 'co_5', 'name': 'Kvertus', 'country': 'UA', 'website': None, 'ids': {}}
        url = 'https://mezha.media/oboronka/kvertus-predstavila-novu-sistemu-reb-302183/'
        sig = [{'type': 'news', 'counterpart': 'defence_media:oboronka', 'url': url}]
        row = T.examine(c, sig, 0, opener=opener_for({}), register=lambda *a: {'decision': 'not_checked'})
        self.assertIn('news', row['sources'])
        self.assertEqual(row['evidence'], [{'label': 'media:mezha.media', 'url': url}])
        self.assertIsNone(row['defence_body'])
    def test_cyrillic_names_and_ukrainian_queries(self):
        from collectors.companies import website_finder as W
        self.assertEqual(W.norm('Темерланд'), 'temerland')
        self.assertTrue(T.site_names_company('Антонов', 'ДП «Антонов» — авіабудівна компанія'))
        self.assertTrue(T.looks_like('Антонов', 'https://www.antonov.com/'))
        self.assertEqual(W.query({'name': 'SkyFall', 'country': 'UA'}), 'SkyFall Ukraine')


class SiteSearchUkraine(unittest.TestCase):
    """Real answers of the dry run 05.12.2026 (run 47526028732)."""
    def test_own_site_found_fifth_comes_first(self):
        from collectors.companies import website_finder as W
        c = {'name': 'УкрАрмоТех', 'country': 'UA'}
        hits = [{'url': u} for u in ('https://civilarmor.com.ua/about/en', 'https://www.linkedin.com/company/ukr-armo-tech',
                                     'https://gyurza.com.ua/pro-kompaniyu', 'https://from-ua.org/uk/x.html',
                                     'https://www.ukrarmo.tech/en/about-us')]
        self.assertEqual(W.candidates(hits, c, n=3)[0], 'https://www.ukrarmo.tech/')
        self.assertFalse(W.resembles(c, 'https://gyurza.com.ua/'))
        self.assertFalse(W.own('https://www.euroquity.com/en/company/farsight-vision'))

    def test_glued_name_written_in_parts(self):
        from collectors.companies import triangulate as T
        self.assertTrue(T.site_names_company('УкрАрмоТех', 'Компанія УКР АРМО ТЕХ виробляє бронеавтомобілі'))
        self.assertFalse(T.site_names_company('УкрАрмоТех', 'Укр армо — сайт про техніку'))
        self.assertFalse(T.site_names_company('Varta', 'var ta'))  # names under 6 letters stay strict

    def test_second_query_when_only_news(self):
        from collectors.companies import triangulate as T
        asked = []

        def search(q):
            asked.append(q)
            if 'official website' in q:
                return [{'url': 'https://teneta.com.ua/'}]
            return [{'url': 'https://united24media.com/latest-news/x'}, {'url': 'https://www.linkedin.com/company/teneta-defence'}]

        def offline(*a, **k):
            raise OSError('offline')
        row = T.examine({'id': 'co_t', 'name': 'TENETA', 'country': 'UA'}, [], 1, search=search, opener=offline,
                        budget={'left': 2})
        self.assertEqual(len(asked), 2)
        self.assertEqual(row['steps']['second_query'], 1)
        self.assertIn('https://teneta.com.ua/: ', ' '.join(row['steps']['candidates']))

    def test_no_second_query_when_the_site_is_there(self):
        from collectors.companies import triangulate as T
        asked = []

        def search(q):
            asked.append(q)
            return [{'url': 'https://www.scopa.industries'}]

        def offline(*a, **k):
            raise OSError('offline')
        T.examine({'id': 'co_s', 'name': 'Scopa Industries', 'country': 'UA'}, [], 1, search=search, opener=offline,
                  budget={'left': 2})
        self.assertEqual(len(asked), 1)


class ForeignDomain(unittest.TestCase):
    """10.12.2026: a Ukrainian company got a Japanese site of the same name."""
    def test_national_domain_of_another_country_is_refused(self):
        from collectors.companies import triangulate as T
        ua = {'name': 'SkyFall', 'country': 'UA'}
        self.assertEqual(T.foreign_domain(ua, 'https://skyfall.co.jp/'), 'JP')
        self.assertEqual(T.foreign_domain(ua, 'https://ugv.no/'), 'NO')
        self.assertIsNone(T.foreign_domain(ua, 'https://teneta.ua/'))
        self.assertIsNone(T.foreign_domain(ua, 'https://www.uforce.com/'))
        self.assertIsNone(T.foreign_domain({'name': 'X', 'country': None}, 'https://x.jp/'))

    def test_search_skips_the_foreign_site(self):
        from collectors.companies import triangulate as T
        read = []

        def search(q):
            return [{'url': 'https://skyfall.co.jp/'}]

        def opener(req, timeout=None):
            read.append(getattr(req, 'full_url', req))
            raise OSError('offline')
        row = T.examine({'id': 'co_s', 'name': 'SkyFall', 'country': 'UA'}, [], 1, search=search, opener=opener,
                        budget={'left': 2})
        self.assertIsNone(row['website'])
        self.assertFalse([u for u in read if 'skyfall.co.jp' in u])
        self.assertIn('domain of JP', ' '.join(row['steps']['candidates']))


if __name__ == '__main__':
    unittest.main()
