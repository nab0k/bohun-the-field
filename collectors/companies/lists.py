"""Large public lists read a little in every worker pass (EXP-036 lane 2, owner 01.12.2026, D-20261201-COMPANY-GROWTH-V1-
AND-ACTIVITY-L4): EDF participants, TED defence awards since 2016, US DoD prime recipients (Prozorro removed 02.12.2026, see below).

The collectors exist since EXP-012 (18.10.2026) but ran twice by hand (2 pages each). Here each one gets a small slice
per pass under one time budget; its cursor moves only after a good page (pipeline.run_source), three failures in a row
switch a source off until a manual decision. A finished list starts again from the top, and an unchanged record is
recognised by its content hash, so a second round only adds what is new.

New companies become candidates of the catalogue with their identifiers (PIC, TED tenderer id, UEI, ЄДРПОУ) and a
grant / award signal; the card step decides their level from that signal as for any other company.
"""
import time

from . import pipeline
from .sources import edf, ted, usaspending


def _named(adapter, source):
    """Same collector under its own cursor (a wider window must not reuse the token of the narrower query); records
    keep the collector's own source name, so the same notice read by both is stored once."""
    adapter.source = source
    return adapter


# (state name, factory, records per pass). Order = order inside a pass; a pass that runs out of time skips the rest,
# the next pass starts again from the first, so the slices stay small enough for all of them to run. A slice is not
# cut inside a source: measured 01.12.2026, the first TED page of a new window took 2 min, then ~5 s; 15 US recipients
# ~50 s (one profile read each), hence 10; Prozorro reads up to 5 tender details per record, ~100 s for 30, hence 10.
SOURCES = (
    ('edf_grants', lambda: edf.Grants(), 10),
    # Prozorro is out of the passes (02.12.2026): with the defence-CPV rule 1 tender of 300 qualified and had no winner;
    # the open feed hides wartime defence procurement, and the old rule stored people and bread suppliers (incident).
    ('ted_awards_2016', lambda: _named(ted.Awards(since='20160101'), 'ted_awards_2016'), 50),
    ('usaspending_recipients_fy2026', lambda: _named(usaspending.Recipients(fy_start='2025-10-01', fy_end='2026-09-30'),
                                                    'usaspending_recipients_fy2026'), 10),
    ('usaspending_recipients', lambda: usaspending.Recipients(), 10),  # FY2025, the cursor of 18.10.2026
)


def turn(now=None, period=1200):
    """Which list opens this pass: the passes take turns (01.12.2026: Prozorro, second in line, used the whole budget
    and TED and the US lists never ran)."""
    return int((now if now is not None else time.time()) // period)


def run(store, http, minutes=2.0, sources=SOURCES, clock=time.monotonic, start=0):
    """One slice of every list inside `minutes`, beginning with list number `start` (mod their count). Returns
    {source: stats} (pipeline.run_source shape) and 'skipped'."""
    k = start % len(sources) if sources else 0
    sources = tuple(sources[k:]) + tuple(sources[:k])
    begun, out = clock(), {}
    for name, factory, limit in sources:
        if clock() - begun > minutes * 60:
            out.setdefault('skipped', []).append(name)
            continue
        s = pipeline.run_source(store, factory(), http, limit)
        out[name] = {k: s.get(k) for k in ('status', 'fetched', 'new_observations', 'new_companies', 'matched',
                                           'candidates', 'error') if s.get(k) not in (None, 0, '')}
    return out


def changed(report):
    """True when a pass added companies or signals (the export and the queue should see them)."""
    return any(isinstance(v, dict) and (v.get('new_companies') or v.get('matched')) for v in report.values())
