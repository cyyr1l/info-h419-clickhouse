#!/usr/bin/env python3
"""Cluster B Batch2/3 development runner. Standard-library HTTP client.

Requires the corrected historical loader from PR #14 and the preceding batch.
Builds and checks all replacement tables before publishing any DW table.
Three EXCHANGEs are individually atomic, not a transaction. Single writer only.
A publication marker blocks automatic retries after an interrupted publication.
This helper reports development timings, not benchmark measurements.
"""
import argparse
import json
import re
from pathlib import Path
from decimal import Decimal
from load_staging_cluster_b import ClickHouse, statements, audit_values
from load_cluster_b import execute_file, scalar, zero, PART2

PREPARE = ('cluster_b_prepare_incremental.sql', 'dimcustomer_batch_incremental.sql',
           'dimaccount_batch_incremental.sql', 'prospect_incremental.sql')


def init(ch, db):
    execute_file(ch, db, 'ddl/staging_cluster_b_incremental.sql', {})
    ch.query('CREATE TABLE IF NOT EXISTS _bi_runs '
             '(BatchID UInt32, BatchDate Date32, State String, At DateTime64(3)) '
             'ENGINE=MergeTree ORDER BY (BatchID, At)', db)


def preflight(ch, db, batch, batch_date):
    if batch not in (2, 3):
        raise ValueError('Only Batch2 and Batch3 are supported')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', db):
        raise ValueError('Invalid database name')
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', batch_date):
        raise ValueError('BatchDate must be YYYY-MM-DD')
    engine = ch.query(f"SELECT engine FROM system.databases WHERE name='{db}'")
    if engine not in ('Atomic', 'Shared'):
        raise RuntimeError('EXCHANGE requires an Atomic/Shared database')
    # Check before changing staging. A marker survives a partial EXCHANGE sequence.
    if scalar(ch, db, "SELECT count() FROM system.tables WHERE database=currentDatabase() AND name='_bi_runs'"):
        if scalar(ch, db, 'SELECT count() FROM _bi_runs WHERE State=\'STARTED\' '
                  'AND BatchID NOT IN (SELECT BatchID FROM _bi_runs WHERE State=\'COMPLETED\')'):
            raise RuntimeError('Interrupted publication: inspect _bi_*_next tables and restore a consistent '
                               'snapshot before retrying. Do not delete the marker to bypass this check.')
        if scalar(ch, db, f'SELECT count() FROM _bi_runs WHERE BatchID>={batch}'):
            raise RuntimeError('Batch already attempted/completed; replay refused')
    latest = scalar(ch, db, 'SELECT greatest((SELECT max(BatchID) FROM DimCustomer),'
                    '(SELECT max(BatchID) FROM DimAccount),(SELECT max(BatchID) FROM Prospect))')
    completed = 1
    if scalar(ch, db, "SELECT count() FROM system.tables WHERE database=currentDatabase() AND name='_bi_runs'"):
        completed = max(completed, scalar(ch, db, "SELECT max(BatchID) FROM _bi_runs WHERE State='COMPLETED'"))
    # A batch with no changed records need not increase any DW BatchID.
    previous = max(latest, completed)
    if previous != batch - 1:
        raise RuntimeError(f'Expected completed Batch{batch-1}, found batch {previous}')
    zero(ch, db, 'batch date follows existing customer/account versions',
         f"SELECT count() FROM (SELECT EffectiveDate FROM DimCustomer UNION ALL SELECT EffectiveDate FROM DimAccount) "
         f"WHERE EffectiveDate>=toDate32('{batch_date}')")
    if scalar(ch, db, f"SELECT count() FROM DimDate WHERE DateValue=toDate32('{batch_date}')") != 1:
        raise RuntimeError('BatchDate must resolve to exactly one DimDate row')


def source_checks(ch, db):
    q = lambda label, sql: zero(ch, db, label, sql)
    for table, nk, target, key in [('stg_Customer','C_ID','DimCustomer','CustomerID'),
                                    ('stg_Account','CA_ID','DimAccount','AccountID')]:
        q(table+' valid CDC flags', f"SELECT count() FROM {table} WHERE CDC_FLAG NOT IN ('I','U')")
        q(table+' unique CDC_DSN', f'SELECT count()-uniqExact(CDC_DSN) FROM {table}')
        q(table+' insert/update key contract', f"SELECT count() FROM (SELECT {nk},countIf(CDC_FLAG='I') AS n,"
          f"argMin(CDC_FLAG,CDC_DSN) AS first FROM {table} GROUP BY {nk} HAVING n>1 OR "
          f"(n=1 AND (first!='I' OR {nk} IN (SELECT {key} FROM {target}))) OR "
          f"(n=0 AND {nk} NOT IN (SELECT {key} FROM {target})))")
    for table, col in [('stg_Customer','C_ST_ID'),('stg_Account','CA_ST_ID')]:
        q(table+' status lookup', f"SELECT count() FROM {table} WHERE {col} NOT IN "
          "(SELECT ST_ID FROM StatusType WHERE ST_NAME IN ('Active','Inactive'))")
    for col in ('C_NAT_TX_ID','C_LCL_TX_ID'):
        q(col+' lookup', f'SELECT count() FROM stg_Customer WHERE {col} IS NOT NULL AND '
          f"{col}!='' AND {col} NOT IN (SELECT TX_ID FROM TaxRate)")
    q('account broker lookup', 'SELECT count() FROM stg_Account WHERE CA_B_ID NOT IN '
      '(SELECT BrokerID FROM DimBroker WHERE IsCurrent)')
    q('account customer lookup', 'SELECT count() FROM stg_Account WHERE CA_C_ID NOT IN '
      '(SELECT CustomerID FROM DimCustomer WHERE IsCurrent UNION ALL SELECT C_ID FROM stg_Customer)')
    q('tax status domain', "SELECT count() FROM stg_Account WHERE CA_TAX_ST IS NOT NULL AND "
      "ifNull(accurateCastOrNull(nullIf(CA_TAX_ST,''),'UInt8'),255) NOT IN (0,1,2)")
    q('static broker unique keys', 'SELECT count()-uniqExact(BrokerID) FROM DimBroker')
    q('unique TaxRate lookup', 'SELECT count()-uniqExact(TX_ID) FROM TaxRate')
    q('unique StatusType lookup', 'SELECT count()-uniqExact(ST_ID) FROM StatusType')


def metadata_checks(ch, db, values, date, dob_mismatches=None):
    """Reject disagreement with supplied DIGen counters before publication."""
    checks = [
        (('DimCustomer','C_NEW'), "SELECT countIf(CDC_FLAG='I') FROM stg_Customer"),
        (('DimAccount','CA_ADDACCT'), "SELECT countIf(CDC_FLAG='I') FROM stg_Account"),
        (('Prospect','P_RECORDS'), 'SELECT count() FROM stg_Prospect'),
        (('DimCustomer','C_TIER_INV'), "SELECT count() FROM stg_Customer WHERE CDC_FLAG IN ('I','U') AND "
         "ifNull(accurateCastOrNull(nullIf(C_TIER,''),'UInt8'),0) NOT IN (1,2,3)"),
    ]
    for key, sql in checks:
        if key in values:
            actual=scalar(ch,db,sql)
            if actual != int(Decimal(values[key])):
                raise RuntimeError(f'{key}: staging has {actual}, DIGen expects {values[key]}; DW unchanged')
            print('  PASS ', key, actual, flush=True)
    keys=[('DimCustomer','C_DOB_TO'),('DimCustomer','C_DOB_TY')]
    if all(k in values for k in keys):
        actual=scalar(ch,db,"SELECT count() FROM stg_Customer WHERE CDC_FLAG IN ('I','U') AND "
          f"(toDate32(C_DOB)<subtractYears(toDate32('{date}'),100) OR toDate32(C_DOB)>toDate32('{date}'))")
        expected=sum(int(Decimal(values[k])) for k in keys)
        if actual!=expected:
            if dob_mismatches is None:
                raise RuntimeError(f'DOB alerts: staging has {actual}, DIGen expects {expected}; DW unchanged')
            record={'batch_date':date,'source_dob_alerts':actual,'audit_dob_alerts':expected}
            dob_mismatches.append(record)
            print('  AUDIT DISCREPANCY (diagnostic only):',json.dumps(record),flush=True)
        else:
            print('  PASS  DOB alert metadata',actual,flush=True)


def prepared_checks(ch, db):
    q=lambda label,sql: zero(ch,db,label,sql)
    q('required customer fields', "SELECT count() FROM _bi_customer_base WHERE TaxID IS NULL OR "
      "LastName IS NULL OR FirstName IS NULL OR DOB IS NULL OR AddressLine1 IS NULL OR "
      "PostalCode IS NULL OR City IS NULL OR StateProv IS NULL")
    q('required prospect fields', 'SELECT count() FROM _bi_prospect_seed WHERE AgencyID IS NULL OR '
      'LastName IS NULL OR FirstName IS NULL OR City IS NULL OR State IS NULL')
    q('unique prospect keys', 'SELECT count()-uniqExact(AgencyID) FROM _bi_prospect_seed')
    q('unambiguous prospect matching', 'SELECT count() FROM (SELECT MatchKey FROM _bi_prospect_seed '
      'GROUP BY MatchKey HAVING count()>1)')


def validate(ch, db):
    q=lambda label,sql: zero(ch,db,label,sql)
    for name,nk,sk,changed in [('customer','CustomerID','SK_CustomerID','CustomerID'),
                               ('account','AccountID','SK_AccountID','AccountID')]:
        table='_bi_'+name+'_next'
        old='Dim'+name.title()
        q(name+' unique surrogate keys', f'SELECT count()-uniqExact({sk}) FROM {table}')
        q(name+' one current version', f'SELECT count() FROM (SELECT {nk} FROM {table} GROUP BY {nk} HAVING countIf(IsCurrent)!=1)')
        q(name+' consecutive intervals', f"SELECT count() FROM (SELECT *,leadInFrame(EffectiveDate,1,toDate32('9999-12-31')) "
          f"OVER (PARTITION BY {nk} ORDER BY EffectiveDate ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) AS next "
          f"FROM {table}) WHERE EffectiveDate>=EndDate OR EndDate!=next OR IsCurrent!=(EndDate=toDate32('9999-12-31'))")
        q(name+' no duplicate day', f'SELECT count() FROM (SELECT {nk},EffectiveDate FROM {table} '
          f'GROUP BY {nk},EffectiveDate HAVING count()>1)')
        q(name+' old keys retained', f'SELECT count() FROM {old} WHERE {sk} NOT IN (SELECT {sk} FROM {table})')
        # Compare every original attribute except the two fields that close a period.
        cols=[line.split('\t')[0] for line in ch.query(f'DESCRIBE TABLE {old}',db).splitlines()]
        kept=[x for x in cols if x not in ('IsCurrent','EndDate')]
        signature=lambda alias: 'tuple('+','.join(f"tuple(isNull({alias}.{c}),ifNull(toString({alias}.{c}),''))" for c in kept)+')'
        q(name+' previous attributes/keys preserved',f'SELECT count() FROM {old} o INNER JOIN {table} n USING ({sk}) '
          f'WHERE {signature("o")}!={signature("n")}')
        expected=scalar(ch,db,f'SELECT count() FROM {old}')+scalar(ch,db,f'SELECT count() FROM _bi_{name}_changed')
        if scalar(ch,db,f'SELECT count() FROM {table}')!=expected:
            raise RuntimeError(name+' wrong append count')
    q('gender including NULL', "SELECT count() FROM _bi_customer_next WHERE ifNull(Gender,'') NOT IN ('M','F','U')")
    q('customer status', "SELECT count() FROM _bi_customer_next WHERE Status NOT IN ('Active','Inactive')")
    q('account status', "SELECT count() FROM _bi_account_next WHERE Status NOT IN ('Active','Inactive')")
    q('account customer foreign keys', 'SELECT count() FROM _bi_account_next WHERE SK_CustomerID NOT IN '
      '(SELECT SK_CustomerID FROM _bi_customer_next)')
    q('account periods inside customer versions', 'SELECT count() FROM _bi_account_next a INNER JOIN '
      '_bi_customer_next c USING (SK_CustomerID) WHERE a.EffectiveDate<c.EffectiveDate OR a.EndDate>c.EndDate')
    q('account broker foreign keys', 'SELECT count() FROM _bi_account_next WHERE SK_BrokerID NOT IN (SELECT SK_BrokerID FROM DimBroker)')
    q('account periods inside broker versions', 'SELECT count() FROM _bi_account_next a INNER JOIN '
      'DimBroker b USING (SK_BrokerID) WHERE a.EffectiveDate<b.EffectiveDate OR a.EndDate>b.EndDate')
    q('inactive customer closes account', "SELECT count() FROM _bi_account_next a INNER JOIN _bi_customer_next c "
      "USING (SK_CustomerID) WHERE c.Status='Inactive' AND a.Status!='Inactive'")
    q('prospect keys unique', 'SELECT count()-uniqExact(AgencyID) FROM _bi_prospect_next')
    q('prospect rows retained', 'SELECT count() FROM Prospect WHERE AgencyID NOT IN (SELECT AgencyID FROM _bi_prospect_next)')


def load(ch, db, batch, batch_date, values=None, *, dob_mismatches=None):
    """Apply already-staged batch. Caller owns exclusive database access.

    dob_mismatches is reserved for isolated diagnostic tests. Passing a list
    records DOB counter disagreements there without changing the alert SQL.
    Normal callers and this module's CLI remain strict.

    Source/staging failures and candidate validation failures leave all DW targets
    unchanged. On a publication error stop the pipeline and recover a consistent
    snapshot manually. Never run downstream Cluster C after an exception.
    """
    preflight(ch,db,batch,batch_date)
    init(ch,db)
    source_checks(ch,db)
    metadata_checks(ch,db,values or {},batch_date,dob_mismatches)
    params={'batch':batch,'batch_date':batch_date}
    for filename in PREPARE:
        execute_file(ch,db,'etl/'+filename,params)
        if filename=='cluster_b_prepare_incremental.sql': prepared_checks(ch,db)
    validate(ch,db)
    ch.query(f"INSERT INTO _bi_runs VALUES ({batch},'{batch_date}','STARTED',now64(3))",db)
    execute_file(ch,db,'etl/cluster_b_publish_incremental.sql',params)
    execute_file(ch,db,'etl/cluster_b_incremental_messages.sql',params)
    ch.query(f"INSERT INTO _bi_runs VALUES ({batch},'{batch_date}','COMPLETED',now64(3))",db)
    for table in ('DimCustomer','DimAccount','Prospect'):
        print(f'  {table}: {scalar(ch,db,"SELECT count() FROM "+table)} rows',flush=True)
    print(f'OK cluster B Batch{batch} in {db} (development run)',flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sf',type=int,required=True)
    parser.add_argument('--batch',type=int,choices=(2,3),required=True)
    parser.add_argument('--database')
    parser.add_argument('--url',default='http://localhost:8123')
    parser.add_argument('--user',default='default')
    parser.add_argument('--password',default='infoh419')
    parser.add_argument('--skip-staging',action='store_true',help='Use caller-prepared staging for this batch')
    args=parser.parse_args()
    db=args.database or f'tpcdi_sf{args.sf}'
    path=PART2.parent/'data'/'tpcdi'/f'sf{args.sf}'/f'Batch{args.batch}'
    date=(path/'BatchDate.txt').read_text().strip()
    ch=ClickHouse(args.url,args.user,args.password)
    preflight(ch,db,args.batch,date)
    init(ch,db)
    if not args.skip_staging:
        params={'batch_dir':f'data/tpcdi/sf{args.sf}/Batch{args.batch}'}
        execute_file(ch,db,'etl/staging_cluster_b_incremental.sql',params)
        execute_file(ch,db,'etl/staging_prospect.sql',params)
    load(ch,db,args.batch,date,audit_values(path))


if __name__=='__main__': main()
