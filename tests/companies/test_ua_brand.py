"""Ukrainian brand card from a codified item (EXP-036, D-20261203-UA-BRAND-CARD): offline tests."""
import unittest

from collectors.companies import level
from collectors.companies import ua_brand as U

ROW = {'decision': 'linked', 'name': 'Десна', 'kind': 'armoured_vehicle', 'mod_url': 'https://mod.gov.ua/news/desna',
       'mod_date': '2025-06-01', 'company': 'UkrArmoTech', 'website': 'https://www.ukrarmo.tech/',
       'page': 'https://www.ukrarmo.tech/en/desna-uat', 'quote': 'UAT DESNA armoured vehicle'}


class UaBrand(unittest.TestCase):
    def test_self_linked_government_item_is_supported_not_verified(self):
        c = {'kind': 'product', 'specialized': True, 'documented': True, 'source': 'government', 'named': True,
             'group': 'mod_codification'}
        self.assertEqual(level.classify([c])['confidence'], 'verified')
        got = level.classify([{**c, 'linked_by': 'self'}], entity_resolved=False)
        self.assertEqual((got['level'], got['confidence'], got['rule']), ('L1', 'supported', 'R01'))

    def test_one_card_per_site_and_only_linked_rows(self):
        rows = [ROW, {**ROW, 'name': 'Гюрза', 'website': 'https://ukrarmo.tech/', 'mod_url': 'https://mod.gov.ua/news/g',
                      'page': 'https://www.ukrarmo.tech/gyurza-01'},
                {**ROW, 'decision': 'not_found'}, {**ROW, 'website': 'https://x.ua/', 'page': 'http://x.ua/p'}]
        cards = U.cards(rows)
        self.assertEqual(len(cards), 1)
        self.assertEqual([i['name'] for i in cards[0]['items']], ['Десна', 'Гюрза'])

    def test_payload_brand_without_legal_entity_place_or_people(self):
        card = U.cards([{**ROW, 'quote': 'UAT DESNA made in Kyiv'}])[0]
        data = U.payload(card, 'co_1', 'r1')
        refs = [c['ref'] for c in data['claims']]
        self.assertEqual(refs, ['b4:brand', 'b4:prog1', 'b4:prod1', 'b4:level', 'b4:empty'])
        brand = data['claims'][0]['value']
        self.assertEqual(brand['legal_entity'], 'not_disclosed')
        self.assertNotIn('b4:legal_name', refs)
        self.assertNotIn('b4:city', refs)
        self.assertEqual(data['claims'][2]['value']['quote'], 'Десна')  # the quote named a city
        prog = data['claims'][1]['value']
        self.assertEqual((prog['kind'], prog['layer'], prog['url']), ('mod_codification', 'B', ROW['mod_url']))
        self.assertTrue(all(s['url'].startswith('https://') for s in data['sources']))
        self.assertTrue(set(data['claims'][3]['srcs']) >= {'b4:ev:1', 'b4:page:1'})


if __name__ == '__main__':
    unittest.main()
