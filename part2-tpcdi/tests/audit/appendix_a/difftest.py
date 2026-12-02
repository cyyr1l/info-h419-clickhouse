"""Differential test: original tpcdi_audit.sql on DuckDB vs the ClickHouse port (chdb), on random DW data.
Usage: python3 difftest.py <repo part2-tpcdi dir> <original tpcdi_audit.sql> <port audit.sql> [n_seeds]"""
import json, re, sys, collections
import chdb.session, duckdb
from gen import gen

P2, ORIG, PORT = sys.argv[1:4]
N = int(sys.argv[4]) if len(sys.argv) > 4 else 60
TABLES = ['DImessages', 'Audit', 'DimDate', 'Industry', 'TaxRate', 'DimBroker', 'DimCompany', 'DimSecurity', 'Financial', 'DimAccount',
          'DimCustomer', 'Prospect', 'DimTrade', 'FactCashBalances', 'FactHoldings', 'FactMarketHistory', 'FactWatches']

orig_sql = open(ORIG).read().replace('FROM DUMMY TABLE', '').replace('Date-1 day', "Date - INTERVAL 1 DAY")
orig_sql = orig_sql.replace('(select messageData from', '(select cast(MessageData as bigint) from')   # varchar = decimal in DuckDB
orig_sql = re.sub(r"\(select MessageData from DImessages where MessageSource = '(DimTrade|Financial)'",
                  r"(select cast(MessageData as bigint) from DImessages where MessageSource = '\1'", orig_sql)
orig_sql = orig_sql.rstrip().rstrip(';')
port_sql = open(PORT).read().replace('{upto:UInt32}', '3')


def ch_session():
    s = chdb.session.Session()
    s.query('CREATE DATABASE IF NOT EXISTS t'); s.query('USE t')
    return s


def ddl(s):
    for f in ['ddl/dimessages_audit.sql', 'ddl/cluster_a.sql', 'ddl/cluster_b.sql', 'ddl/cluster_c.sql', 'ddl/cluster_d.sql']:
        text = re.sub(r'--[^\n]*', '', open(f'{P2}/{f}').read())
        for st in text.split(';'):
            if st.strip(): s.query(st)

    for c in ('account_tax', 'account_period'):
        s.query(f'ALTER TABLE DimAccount DROP CONSTRAINT {c}')


def duck_type(t):
    t = re.sub(r'^Nullable\((.*)\)$', r'\1', t)
    if t.startswith('Decimal'): return t.upper()
    return {'UInt64': 'UBIGINT', 'UInt32': 'UINTEGER', 'UInt16': 'USMALLINT', 'UInt8': 'UTINYINT', 'Int64': 'BIGINT', 'Int32': 'INTEGER',
            'String': 'VARCHAR', 'Date32': 'DATE', 'Bool': 'BOOLEAN', 'DateTime64(3)': 'TIMESTAMP'}[t]


def rows_of(res):
    return collections.Counter(tuple(None if v is None else str(v) for v in r[:3]) for r in res)


stats = collections.defaultdict(lambda: collections.Counter())
fails = 0
for seed in range(N):
    f = [0.0, 0.03, 0.1, 0.25][seed % 4]
    T = gen(seed, f)
    s = ch_session()
    s.query('DROP DATABASE IF EXISTS t'); s.query('CREATE DATABASE t'); s.query('USE t'); ddl(s)
    dk = duckdb.connect()
    for tab in TABLES:
        cols = [tuple(r.split('\t')) for r in s.query(f"SELECT name, type FROM system.columns WHERE database='t' AND table='{tab}' ORDER BY position", 'TSV').bytes().decode().splitlines()]
        dk.execute(f'CREATE TABLE {tab} (' + ', '.join(f'{n} {duck_type(t)}' for n, t in cols) + ')')
        if T[tab]:
            s.query(f'INSERT INTO {tab} FORMAT JSONEachRow ' + '\n'.join(json.dumps(r) for r in T[tab]))
            names = [n for n, _ in cols]
            dk.executemany(f'INSERT INTO {tab} VALUES (' + ','.join('?' * len(names)) + ')', [[r[n] for n in names] for r in T[tab]])
    want = rows_of(dk.execute(orig_sql).fetchall())
    got_txt = s.query(port_sql, 'TSV').bytes().decode()
    got = rows_of([[None if v == '\\N' else v for v in line.split('\t')] for line in got_txt.splitlines()])
    for (test, batch, res), n in want.items():
        stats[test]['OK' if res == 'OK' else 'fail'] += n
    if want != got:
        fails += 1
        print(f'seed {seed} f={f}: DIFFERENT')
        for k in sorted(set(want) | set(got), key=str):
            if want[k] != got[k]: print('   ', k, 'original', want[k], 'port', got[k])
    s.cleanup() if hasattr(s, 'cleanup') else None

print(f'{N - fails}/{N} seeds identical; {len(stats)} distinct test names')
never = [t for t in stats if stats[t]['fail'] == 0]
print('tests that never failed in any seed:', len(never))
for t in sorted(never): print('   ', t)
