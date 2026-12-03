"""Ukrainian brand card through a codified item (EXP-036, D-20261203-UA-PRODUCT-LINK): offline tests."""
import io
import unittest

from collectors.companies import ua_product_link as L
from collectors.companies.sources import mod_codification as M

NEWS = """<html><head><meta property="article:published_time" content="2026-10-05T10:00:00.000Z"/></head><body>
<h1>Перевозить сотні кілограмів вантажів: Міноборони кодифікувало НРК Varkhan</h1>
<p>Міністерство оборони кодифікувало наземний роботизований комплекс (НРК) Varkhan. НРК Varkhan виготовили на
українському оборонному підприємстві. Шасі як у Toyota Land Cruiser 70.</p>
<h3 class="x">Теги</h3><p>© 2001–2026 МОУ Creative Commons</p></body></html>"""


class Resp(io.BytesIO):
    def __init__(self, body, url, ctype='text/html'):
        super().__init__(body.encode())
        self.url, self.headers = url, {'Content-Type': ctype}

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


MEDIA = 'https://militarnyi.com/news/varkhan'
SITE = 'https://www.air3f.com.ua/en'
BLOG = 'https://borgexpert.com/news/varkhan'


class UaProductLink(unittest.TestCase):
    def test_news_urls_only_codification_news(self):
        xml = ('<urlset><url><loc>https://mod.gov.ua/news/minoboroni-kodifikuvalo-dzhura</loc></url>'
               '<url><loc>https://mod.gov.ua/en/news/ministry-codifies-varkhan-ugv</loc></url>'
               '<url><loc>https://mod.gov.ua/news/bojovi-vtrati-voroga</loc></url>'
               '<url><loc>https://mod.gov.ua/explanation/kodyfikatsiia-yak</loc></url></urlset>')
        assert M.news_urls(xml) == ['https://mod.gov.ua/news/minoboroni-kodifikuvalo-dzhura',
                                    'https://mod.gov.ua/en/news/ministry-codifies-varkhan-ugv']

    def test_parse_item_date_kind_without_foreign_platform_or_footer(self):
        r = M.parse('https://mod.gov.ua/news/x', NEWS)
        assert r['date'] == '2026-10-05' and r['kind'] == 'ugv'
        assert r['products'] == ['Varkhan']

    def test_case_endings_are_one_item(self):
        assert M.products('кодифікувало «Гюрзу-2»', 'бронеавтомобіль «Гюрза-2» та «Гюрзи-2»') == ['Гюрзу-2']

    def test_match_spellings(self):
        assert L.match('Джура', 'armoured_vehicle', 'Легкий бронеавтомобіль Джури від виробника')
        assert L.match('Гюрзу-2', None, 'MRAP UAT.GYURZA-02 armoured vehicle')
        assert L.match('Козак-5МЕД', None, 'Kozak-5 MED ambulance')
        assert L.match('Довбуш Т40', None, 'DOVBUSH T40 long-range UAV')
        assert not L.match('NEO-1', None, 'NEO-12 robot')

    def test_ordinary_word_needs_the_item_kind_on_the_page(self):
        assert L.match('Wolly', 'weapon_module', 'Wolly remote combat module')
        assert not L.match('Wolly', 'weapon_module', 'Wolly wool blankets')
        assert not L.match('Сокіл', 'uas', 'Соколиний дрон')
        assert L.link({'name': 'Сокіл', 'kind': None}, search=lambda q: 1 / 0)['decision'] == 'skipped'

    def test_makers_from_media_skip_people_and_the_ministry(self):
        texts = ['Ukrainian company Air3F has launched serial production of the VARKHAN. CEO Artem Yushchuk said.',
                 'Ministry of Defence codified it. НВО “Практика” представила бронемашину']
        got = L.makers(texts, 'Varkhan')
        assert got[:2] == ['Air3F', 'Практика'] and 'Artem Yushchuk' not in got

    def test_same_maker_by_domain_or_site_name(self):
        assert L.same_maker('Air3F', 'https://www.air3f.com.ua/en', None)
        assert L.same_maker('UKR ARMO TECH', 'https://ukrarmotech.com/', None)
        assert L.same_maker('Укрармотех', 'https://ukrarmotech.com/', None)
        assert not L.same_maker('Air3F', 'https://borgexpert.com/news/x', 'borg.expert')

    def test_link_through_media_to_the_makers_own_site(self):
        pages = {MEDIA: '<h1>Air3F has launched serial production of the VARKHAN UGV</h1><p>НРК Varkhan</p>',
                 SITE: '<title>Air3F</title><p>VARKHAN unmanned ground vehicle (UGV) made in Ukraine</p>',
                 BLOG: '<p>НРК Varkhan кодифіковано, Україна</p>'}
        searches = []

        def search(q):
            searches.append(q)
            return [{'url': BLOG}, {'url': MEDIA}] if len(searches) == 1 else [{'url': SITE}]
        got = L.link({'name': 'Varkhan', 'kind': 'ugv'}, search, opener_for(pages))
        assert got['decision'] == 'linked' and got['website'] == 'https://www.air3f.com.ua/' and got['maker'] == 'Air3F'
        assert searches == ['Varkhan НРК виробник', 'Air3F official website']

    def test_no_link_when_the_site_does_not_name_the_item(self):
        pages = {MEDIA: '<p>Air3F has launched serial production of the VARKHAN UGV, НРК Varkhan</p>',
                 SITE: '<title>Air3F</title><p>Repeaters and masts for drones, Ukraine</p>'}
        got = L.link({'name': 'Varkhan', 'kind': 'ugv'},
                     lambda q: [{'url': MEDIA}] if 'виробник' in q else [{'url': SITE}], opener_for(pages))
        assert got['decision'] == 'not_found' and got['maker_named'] == 'Air3F'

    def test_media_page_never_links_even_when_it_names_the_item(self):
        pages = {BLOG: '<title>borg.expert</title><p>НРК Varkhan, Україна</p>'}
        got = L.link({'name': 'Varkhan', 'kind': 'ugv'}, lambda q: [{'url': BLOG}], opener_for(pages))
        assert got['decision'] == 'not_found'
    def test_codified_item_is_after_the_verb_of_the_title(self):
        self.assertEqual(M.news_items('Витягне «Козака» і «Гюрзу»: Міноборони кодифікувало евакотягач INGUAR-4', ''),
                         ['INGUAR-4'])
        body = '«Тінь», «Тур», «Мамба», «Палій» та інші'
        self.assertEqual(M.news_items('У травні Міноборони допустило до експлуатації 175 зразків ОВТ', body), [])
        r = M.parse('https://mod.gov.ua/news/x', '<h1>Міноборони кодифікувало бронеавтомобіль «Десна»</h1>'
                    '<p>Бронеавтомобіль UAT.DESNA, як і «Гюрза-2»</p><h3>Теги</h3>')
        self.assertEqual(r['items'], ['Десна'])
        self.assertEqual(r['aliases'], {'Десна': ['UAT.DESNA']})

    def test_story_page_does_not_confirm_an_ordinary_word(self):
        item = {'name': 'Круки', 'kind': 'uas'}
        text = 'Дрон Крук від WIY, Україна'
        self.assertIsNone(L.named(item, 'https://wiydrones.com/blog/kruk', text))
        self.assertTrue(L.named(item, 'https://wiydrones.com/products/kruk', text))
        self.assertTrue(L.named({'name': 'Десна', 'kind': None, 'aliases': ['UAT.DESNA']},
                                'https://ukrarmo.tech/news/desna', 'UAT.DESNA armoured vehicle'))


if __name__ == '__main__':
    unittest.main()
