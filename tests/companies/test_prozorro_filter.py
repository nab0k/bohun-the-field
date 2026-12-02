import unittest

from collectors.companies.sources import prozorro as P


def tender(cpv, kind, suppliers):
    return {'id': 't1', 'tenderID': 'UA-2026-12-01-000001-a', 'items': [{'classification': {'id': cpv}}],
            'procuringEntity': {'name': 'Міністерство оборони України', 'kind': kind, 'identifier': {'id': '00034022'}},
            'awards': [{'status': 'active', 'date': '2026-12-01', 'suppliers': suppliers}]}


def sup(code, name, scheme='UA-EDR'):
    return {'identifier': {'scheme': scheme, 'id': code, 'legalName': name}, 'name': name}


class TestProzorroFilter(unittest.TestCase):  # incident 02.12.2026, EXP-036
    def test_defence_buyer_alone_is_not_enough(self):
        self.assertIsNone(P.Awards.parse(tender('15810000-9', 'defense', [sup('44375369', 'ТОВ КИЇВХЛІБ')])))  # bread

    def test_people_and_masks_are_never_stored(self):
        rec = P.Awards.parse(tender('35613000-4', 'defense', [
            sup('3288617167', 'ФОП Тестовий Тест Тестович'),           # 10 digits: a person
            sup('12345678', 'ФОП Інший'),                              # sole trader by name
            sup('88888888', 'Оборонний постачальник'),                 # masked supplier
            sup('41234567', 'ТОВ СИНТЕТИЧНИЙ ВИРОБНИК БПЛА'),
            sup('', 'Іваненко Іван Іванович', scheme='other')]))       # bare personal name, no legal form
        self.assertEqual([m.name for m in rec.mentions], ['ТОВ СИНТЕТИЧНИЙ ВИРОБНИК БПЛА'])
        self.assertEqual(rec.payload['suppliers'], [{'name': 'ТОВ СИНТЕТИЧНИЙ ВИРОБНИК БПЛА', 'edrpou': '41234567'}])
        self.assertNotIn('3288617167', str(rec.payload))

    def test_only_masks_and_people_give_no_record(self):
        self.assertIsNone(P.Awards.parse(tender('35300000-7', 'defense', [sup('88888888', 'Оборонний постачальник')])))

    def test_foreign_legal_entity_kept(self):
        rec = P.Awards.parse(tender('35300000-7', 'defense', [sup('HRB1', 'Rheinmetall Waffe Munition GmbH', scheme='DE-HRB')]))
        self.assertEqual(len(rec.mentions), 1)


if __name__ == '__main__':
    unittest.main()
