"""Ukrainian defence media step on its own (EXP-036, 05.12.2026): the dry run before the worker writes, or a manual slice.

Without --write it reads the base and writes nothing; the table (articles, names, actions) goes to a JSON file
(workflow artifact, 3 days), the log shows counts only (public repository).
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collectors.companies import ua_media as U  # noqa: E402
from collectors.companies.pg_store import connect_params  # noqa: E402


def main():
    import psycopg
    from psycopg.rows import dict_row
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=40)
    ap.add_argument('--minutes', type=float, default=40)
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--out', default='ua-media.json')
    ap.add_argument('--mil-steps', type=int, default=1,
                    help='requests to «Мілітарний», each after its 100 s crawl delay (robots, list page or article)')
    a = ap.parse_args()
    trace = []
    with psycopg.connect(**connect_params(), autocommit=True, row_factory=dict_row) as conn:
        s = U.run(conn, ask=U.free_ask(os.environ), limit=a.limit, write=a.write, minutes=a.minutes,
                  log=lambda *m: None, trace=trace, mil_steps=a.mil_steps)
    Path(a.out).write_text(json.dumps({'summary': s, 'rows': trace}, ensure_ascii=False, indent=1, default=str))
    print(json.dumps({**s, 'write': a.write}))


if __name__ == '__main__':
    main()
