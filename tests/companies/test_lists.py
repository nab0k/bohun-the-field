import unittest

from collectors.companies import lists as L
from collectors.companies.store import SqliteStore
from collectors.companies.model import Mention, Record, SignalIn


class Fake:
    def __init__(self, source, records, fail=False):
        self.source, self.records, self.fail = source, records, fail

    def fetch(self, http, cursor, limit):
        if self.fail:
            raise RuntimeError('source down')
        return self.records[:limit], None


def rec(key, name, country='ES'):
    return Record(source='fake', source_key=key, payload={'k': key}, mentions=[Mention(
        name=name, country=country, identifiers=[('EU_PIC', key)],
        signals=[SignalIn(type='grant', counterpart='European Commission, European Defence Fund (EDF)', date='2025-01-01',
                          url=f'https://ec.europa.eu/x/{key}/EDF', layer='A')])])


class TestLists(unittest.TestCase):
    def test_slices_failures_and_budget(self):
        store = SqliteStore(':memory:')
        tick = iter([0, 0, 0, 999])  # start, a, b, then c is out of time
        out = L.run(store, None, minutes=1, clock=lambda: next(tick), sources=(
            ('a', lambda: Fake('a', [rec('111111111', 'Alpha Defence SL'), rec('222222222', 'Beta Systems SL')]), 1),
            ('b', lambda: Fake('b', [], fail=True), 5),
            ('c', lambda: Fake('c', [rec('333333333', 'Gamma SL')]), 5)))
        self.assertEqual(out['a']['status'], 'ok')
        self.assertEqual(out['a']['fetched'], 1)  # the slice size bounds a pass
        self.assertEqual(out['a']['new_companies'], 1)
        self.assertEqual(out['b']['status'], 'error')  # one source down does not stop the others
        self.assertEqual(out['skipped'], ['c'])  # out of time: the rest waits for the next pass
        self.assertTrue(L.changed(out))
        self.assertFalse(L.changed({'b': {'status': 'error'}}))

    def test_sources_have_own_cursors(self):
        names = [n for n, _, _ in L.SOURCES]
        self.assertEqual(len(names), len(set(names)))
        for name, factory, limit in L.SOURCES:
            self.assertEqual(factory().source, name)
            self.assertGreater(limit, 0)
        self.assertEqual(dict((n, f()) for n, f, _ in L.SOURCES)['ted_awards_2016'].since, '20160101')


if __name__ == '__main__':
    unittest.main()
