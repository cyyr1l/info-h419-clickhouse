#!/usr/bin/env python3
"""Development historical load of cluster B from Cyril's Batch 1 staging.

Run staging and cluster A first, then:
  python3 part2-tpcdi/scripts/load_cluster_b.py --sf 10

Uses Python's standard library and the team's HTTP client. SQL does all the
transformations. --rebuild explicitly replaces only cluster B output in a
local development database, and refuses if dependent facts/trades are populated
or incremental batches are present. No source or cluster A data is changed.
This standalone helper is NOT the timed benchmark orchestrator.
"""
import argparse
import json
import re
import time
from pathlib import Path

from load_staging_cluster_b import ClickHouse, statements, audit_values, AUDIT_ACTIONS
from decimal import Decimal

REPO = Path(__file__).resolve().parents[2]
PART2 = REPO / 'part2-tpcdi'
TARGETS = ('DimAccount', 'DimCustomer', 'Prospect')
DEPENDENTS = ('DimTrade', 'FactCashBalances', 'FactHoldings', 'FactWatches')
FILES = ('cluster_b_prepare_historical.sql', 'dimcustomer_historical.sql',
         'dimaccount_batch1.sql', 'prospect_historical.sql', 'cluster_b_customer_alerts.sql')


def execute_file(ch, db, name, params):
    for sql in statements((PART2 / name).read_text()):
        start = time.perf_counter()
        ch.query(sql, db, params)
        print('  %-46s %7.2f s' % (' '.join(sql.split()[:4]), time.perf_counter()-start), flush=True)


def scalar(ch, db, sql):
    return int(ch.query(sql, db))


def zero(ch, db, label, sql):
    count = scalar(ch, db, sql)
    if count:
        raise RuntimeError(f'{label}: {count} offending row(s). No later step was run.')
    print('  PASS ', label, flush=True)


def source_checks(ch, db):
    """Reject malformed source contracts, never silently discard them."""
    q = lambda label, sql: zero(ch, db, label, sql)
    for table in ('stg_CustomerMgmt','stg_Prospect','DimDate','DimBroker','TaxRate','StatusType'):
        if scalar(ch, db, f'SELECT count() FROM {table}') == 0:
            raise RuntimeError(f'{table} is empty. Run the Batch 1 staging and cluster A loaders first.')
    q('ActionSeq is unique', 'SELECT count() - uniqExact(ActionSeq) FROM stg_CustomerMgmt')
    q('required customer IDs and action types', "SELECT count() FROM stg_CustomerMgmt WHERE "
      "C_ID IS NULL OR C_ID = '' OR ActionType NOT IN ('NEW','UPDCUST','INACT','ADDACCT','UPDACCT','CLOSEACCT')")
    q('one NEW, and NEW first, for every customer', "SELECT count() FROM (SELECT C_ID FROM stg_CustomerMgmt "
      "GROUP BY C_ID HAVING countIf(ActionType='NEW') != 1 OR argMin(ActionType, "
      "tuple(toDateTime64(replaceOne(ActionTS,'T',' '),3),ActionSeq)) != 'NEW')")
    q('account IDs for account events', "SELECT count() FROM stg_CustomerMgmt WHERE "
      "ActionType IN ('NEW','ADDACCT','UPDACCT','CLOSEACCT') AND (CA_ID IS NULL OR CA_ID='')")
    q('one creation, first, per account', "SELECT count() FROM (SELECT CA_ID FROM stg_CustomerMgmt "
      "WHERE ActionType IN ('NEW','ADDACCT','UPDACCT','CLOSEACCT') GROUP BY CA_ID "
      "HAVING countIf(ActionType IN ('NEW','ADDACCT')) != 1 OR argMin(ActionType, "
      "tuple(toDateTime64(replaceOne(ActionTS,'T',' '),3),ActionSeq)) NOT IN ('NEW','ADDACCT'))")
    q('unique TaxRate keys', 'SELECT count() - uniqExact(TX_ID) FROM TaxRate')
    q('DimBroker is static with unique natural keys', 'SELECT count() - uniqExact(BrokerID) FROM DimBroker')


def prepared_checks(ch, db):
    q = lambda label, sql: zero(ch, db, label, sql)
    q('required customer fields', "SELECT count() FROM _b_customer_periods WHERE "
      "C_TAX_ID IS NULL OR C_L_NAME IS NULL OR C_F_NAME IS NULL OR C_DOB IS NULL OR "
      "C_ADLINE1 IS NULL OR C_ZIPCODE IS NULL OR C_CITY IS NULL OR C_STATE_PROV IS NULL")
    q('required prospect fields', "SELECT count() FROM _b_prospect WHERE AgencyID IS NULL OR "
      "LastName IS NULL OR FirstName IS NULL OR City IS NULL OR State IS NULL")
    q('unique Prospect AgencyID', 'SELECT count() - uniqExact(AgencyID) FROM _b_prospect')
    q('unambiguous Prospect match keys', 'SELECT count() FROM (SELECT MatchKey FROM _b_prospect '
      'GROUP BY MatchKey HAVING count() > 1)')
    for name in ('C_NAT_TX_ID','C_LCL_TX_ID'):
        q(name+' lookup coverage', f"SELECT count() FROM _b_customer_periods WHERE "
          f"{name} IS NOT NULL AND {name} NOT IN (SELECT TX_ID FROM TaxRate)")
    q('account customer/broker fields', 'SELECT count() FROM _b_account_periods '
      'WHERE CustomerIDRaw IS NULL OR BrokerIDRaw IS NULL')
    q('account tax status domain', "SELECT count() FROM _b_account_periods WHERE "
      "TaxStatusRaw IS NOT NULL AND accurateCast(TaxStatusRaw,'UInt8') NOT IN (0,1,2)")
    q('account broker lookup coverage', 'SELECT count() FROM _b_account_periods '
      'WHERE toUInt64(BrokerIDRaw) NOT IN (SELECT BrokerID FROM DimBroker)')
    q('customer history covers each account creation', "SELECT count() FROM _b_account_periods a "
      "WHERE (toUInt64(a.CustomerIDRaw), a.EffectiveDate) NOT IN "
      "(SELECT toUInt64(a2.CustomerIDRaw), a2.EffectiveDate FROM _b_account_periods a2 "
      "INNER JOIN _b_customer_periods c ON c.CustomerID = toUInt64(a2.CustomerIDRaw) "
      "WHERE c.EffectiveDate <= a2.EffectiveDate AND a2.EffectiveDate < c.EndDate)")


def validate(ch, db):
    """Structural and business checks, not a claim to run all official Appendix A."""
    q = lambda label, sql: zero(ch, db, label, sql)
    for table, nk, sk in [('DimCustomer','CustomerID','SK_CustomerID'), ('DimAccount','AccountID','SK_AccountID')]:
        q(table+' surrogate keys unique', f'SELECT count() - uniqExact({sk}) FROM {table}')
        q(table+' one current row per natural key', f'SELECT count() FROM (SELECT {nk} FROM {table} '
          f'GROUP BY {nk} HAVING countIf(IsCurrent) != 1)')
        q(table+' one version per day', f'SELECT count() FROM (SELECT {nk},EffectiveDate FROM {table} '
          f'GROUP BY {nk},EffectiveDate HAVING count() != 1)')
        q(table+' valid intervals and current flags', f"SELECT count() FROM {table} WHERE EffectiveDate >= EndDate "
          "OR IsCurrent != (EndDate = toDate32('9999-12-31')) OR BatchID != 1")
        q(table+' contiguous periods', f"SELECT count() FROM (SELECT EndDate, leadInFrame(EffectiveDate,1,"
          f"toDate32('9999-12-31')) OVER (PARTITION BY {nk} ORDER BY EffectiveDate "
          f"ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) AS next FROM {table}) WHERE EndDate != next")
        q(table+' exact StatusType names', f"SELECT count() FROM {table} WHERE Status NOT IN ('Active','Inactive')")
    q('DimCustomer row count = consolidated customer days', 'SELECT abs((SELECT count() FROM DimCustomer) - '
      '(SELECT count() FROM _b_customer_daily))')
    q('DimCustomer natural keys = NEW actions', "SELECT abs((SELECT uniqExact(CustomerID) FROM DimCustomer) - "
      "(SELECT count() FROM stg_CustomerMgmt WHERE ActionType='NEW'))")
    q('DimAccount natural keys = NEW + ADDACCT', "SELECT abs((SELECT uniqExact(AccountID) FROM DimAccount) - "
      "(SELECT count() FROM stg_CustomerMgmt WHERE ActionType IN ('NEW','ADDACCT')))")
    q('DimAccount starts at account creation', "SELECT count() FROM (SELECT AccountID,min(EffectiveDate) AS start "
      "FROM DimAccount GROUP BY AccountID) a INNER JOIN (SELECT AccountID,min(EffectiveDate) AS start "
      "FROM _b_account_periods GROUP BY AccountID) s USING AccountID WHERE a.start != s.start")
    q('account foreign keys exist', 'SELECT count() FROM DimAccount WHERE SK_CustomerID NOT IN '
      '(SELECT SK_CustomerID FROM DimCustomer) OR SK_BrokerID NOT IN (SELECT SK_BrokerID FROM DimBroker)')
    q('account intervals lie inside referenced customer versions', 'SELECT count() FROM DimAccount a '
      'INNER JOIN DimCustomer c ON c.SK_CustomerID=a.SK_CustomerID '
      'WHERE a.EffectiveDate < c.EffectiveDate OR a.EndDate > c.EndDate')
    q('account intervals lie inside referenced broker versions', 'SELECT count() FROM DimAccount a '
      'INNER JOIN DimBroker b ON b.SK_BrokerID=a.SK_BrokerID '
      'WHERE a.EffectiveDate < b.EffectiveDate OR a.EndDate > b.EndDate')
    q('inactive customer accounts are inactive', "SELECT count() FROM DimAccount a INNER JOIN DimCustomer c "
      "ON a.SK_CustomerID=c.SK_CustomerID WHERE c.Status='Inactive' AND a.Status!='Inactive'")
    q('customer gender domain', "SELECT count() FROM DimCustomer WHERE ifNull(Gender, '') NOT IN ('M','F','U')")
    q('historical customer versions have no current demographics', 'SELECT count() FROM DimCustomer WHERE '
      'NOT IsCurrent AND (AgencyID IS NOT NULL OR CreditRating IS NOT NULL OR NetWorth IS NOT NULL OR MarketingNameplate IS NOT NULL)')
    q('Prospect count matches staging', 'SELECT abs((SELECT count() FROM Prospect) - (SELECT count() FROM stg_Prospect))')
    q('Prospect keys unique', 'SELECT count()-uniqExact(AgencyID) FROM Prospect')
    q('Prospect batch metadata', "SELECT count() FROM Prospect WHERE BatchID != 1 OR SK_RecordDateID != SK_UpdateDateID "
      "OR SK_RecordDateID NOT IN (SELECT SK_DateID FROM DimDate)")
    for table in TARGETS:
        print(f'  {table}: {scalar(ch, db, "SELECT count() FROM " + table)} rows', flush=True)


def load(ch, db, batch_date):
    """Called after initialization, for both the CLI and the integration test."""
    params = {'batch_date':batch_date}
    source_checks(ch, db)
    execute_file(ch, db, 'etl/'+FILES[0], params)
    prepared_checks(ch, db)
    for name in FILES[1:]:
        execute_file(ch, db, 'etl/'+name, params)
    validate(ch, db)


def main():
    parser=argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--sf',type=int,required=True)
    parser.add_argument('--database')
    parser.add_argument('--url',default='http://localhost:8123')
    parser.add_argument('--user',default='default')
    parser.add_argument('--password',default='infoh419')
    parser.add_argument('--rebuild',action='store_true')
    args=parser.parse_args()
    db=args.database or f'tpcdi_sf{args.sf}'
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',db):
        parser.error('database must be a simple SQL identifier')
    batch=REPO / f'data/tpcdi/sf{args.sf}/Batch1'
    date=(batch/'BatchDate.txt').read_text().strip()
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',date):
        raise SystemExit('Unexpected BatchDate.txt format: '+repr(date))
    ch=ClickHouse(args.url,args.user,args.password)
    print('ClickHouse:',ch.query('SELECT version()'),flush=True)
    if ch.query("SELECT toString(toDate32('1800-01-01')),toString(toDate32('9999-12-31'))") != '1800-01-01\t9999-12-31':
        raise SystemExit('Date32 cannot preserve the required date range on this server.')
    tables={row['name'] for row in json.loads(ch.query('SHOW TABLES FORMAT JSON',db))['data']}
    # Refuse to invalidate previously loaded downstream foreign keys.
    for name in DEPENDENTS:
        if name in tables and scalar(ch,db,f'SELECT count() FROM {name}'):
            raise SystemExit(f'{name} is populated. Use a separate development database and load A/staging there first.')
    for name in TARGETS:
        if name in tables:
            if scalar(ch,db,f'SELECT count() FROM {name} WHERE BatchID != 1'):
                raise SystemExit(f'{name} contains incremental batches. Use a fresh development database.')
            if scalar(ch,db,f'SELECT count() FROM {name}') and not args.rebuild:
                raise SystemExit(f'{name} is populated. For a deliberate development reload, use --rebuild.')
    if scalar(ch,db,"SELECT count() FROM DimDate WHERE DateValue=toDate32('"+date+"')") != 1:
        raise SystemExit('BatchDate has no unique DimDate key. Run cluster A first.')
    audit=audit_values(batch)
    expected= [('stg_Prospect','1',('Prospect','P_RECORDS'))] + [
        ('stg_CustomerMgmt',"ActionType='"+action+"'",key) for action,key in AUDIT_ACTIONS.items()]
    for table,where,key in expected:
        if key not in audit:
            raise SystemExit('Missing Batch 1 audit value: '+repr(key))
        actual=scalar(ch,db,f'SELECT count() FROM {table} WHERE {where}')
        if actual != int(Decimal(audit[key])):
            raise SystemExit(f'{table} ({where}): {actual} rows, expected {audit[key]}. Restage Batch 1.')
    # Preflight source prerequisites before replacing any target table.
    source_checks(ch, db)
    for name in TARGETS:
        if name in tables:
            ch.query(f'DROP TABLE {name} SYNC',db)
    execute_file(ch,db,'ddl/cluster_b.sql',{})
    ch.query("CREATE TABLE IF NOT EXISTS DImessages (MessageDateAndTime DateTime64(3),BatchID UInt32,"
             "MessageSource Nullable(String),MessageText String,MessageType String,MessageData Nullable(String)) "
             "ENGINE=MergeTree ORDER BY (BatchID,MessageDateAndTime)",db)
    ch.query("ALTER TABLE DImessages DELETE WHERE BatchID=1 AND MessageSource IN ('DimCustomer','Prospect') SETTINGS mutations_sync=1",db)
    start=time.perf_counter()
    load(ch,db,date)
    print(f'OK  cluster B historical load of SF {args.sf} in {db} ({time.perf_counter()-start:.2f} s, development only)')


if __name__ == '__main__':
    main()
