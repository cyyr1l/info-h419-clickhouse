#!/usr/bin/env python3
"""Isolated HL -> Batch2 -> Batch3 integration test of real Cluster B SQL.

Default: Docker HTTP, no extra packages. Optional --embedded requires chDB.
Success drops the unique test database. Failure keeps it for diagnosis.
"""
import argparse
import json
import re
import sys
import uuid
from pathlib import Path

PART2=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PART2/'scripts'))
from load_staging_cluster_b import ClickHouse, statements
from load_cluster_b import load as historical
import load_cluster_b_incremental as inc


class Embedded:
    def __init__(self):
        from chdb import session
        self.session=session.Session()
    def query(self,sql,database=None,params=None,data=None):
        for name,value in (params or {}).items():
            value=str(value)
            sql=re.sub(r'\{'+re.escape(name)+r':(String|UInt32)\}',
                       lambda m: "'"+value.replace("'","''")+"'" if m[1]=='String' else value,sql)
        if data is not None: sql+='\n'+data.decode()
        return str(self.session.query(('USE '+database+'; ' if database else '')+sql,'TSV')).strip()


def run(ch):
    db='tpcdi_b_incremental_'+uuid.uuid4().hex[:12]
    ch.query('CREATE DATABASE '+db+' ENGINE=Atomic')
    ok=False
    def query(sql): return ch.query(sql,db)
    def scalar(sql): return int(query(sql))
    def rows(sql): return json.loads(query(sql+' FORMAT JSON'))['data']
    def insert(table,records):
        if records: ch.query('INSERT INTO '+table+' FORMAT JSONEachRow',db,
                            data=('\n'.join(json.dumps(x) for x in records)+'\n').encode())
    def eq(sql,expected):
        actual=rows(sql)
        assert actual==expected,(sql,actual,expected)
    def reject(call,word):
        try: call()
        except (RuntimeError,ValueError) as error:
            assert word in str(error),(word,str(error))
        else: raise AssertionError('Expected rejection: '+word)
    def stage(customers,accounts,prospects):
        for table,data in [('stg_Customer',customers),('stg_Account',accounts),('stg_Prospect',prospects)]:
            query('TRUNCATE TABLE '+table)
            insert(table,data)
    def customer(cid,seq,flag='U',**changes):
        row=dict(CDC_FLAG=flag,CDC_DSN=seq,C_ID=cid,C_TAX_ID='TX'+str(cid),C_ST_ID='ACTV',
                 C_L_NAME='Last'+str(cid),C_F_NAME='First',C_GNDR='M',C_TIER='1',C_DOB='1980-01-01',
                 C_ADLINE1='Street'+str(cid),C_ZIPCODE='1000',C_CITY='City',C_STATE_PROV='State',
                 C_NAT_TX_ID='N',C_LCL_TX_ID='L')
        row.update(changes)
        return row
    def account(aid,cid,seq,flag='U',**changes):
        row=dict(CDC_FLAG=flag,CDC_DSN=seq,CA_ID=aid,CA_B_ID=11,CA_C_ID=cid,
                 CA_NAME='Account'+str(aid),CA_TAX_ST='1',CA_ST_ID='ACTV')
        row.update(changes)
        return row
    def prospect(cid,credit='700'):
        return dict(AgencyID='P'+str(cid),LastName='Last'+str(cid),FirstName='First',
                    AddressLine1='Street'+str(cid),PostalCode='1000',City='City',State='State',
                    CreditRating=credit,NetWorth='200000',Age='50')
    def snapshot():
        return {t:rows('SELECT * FROM '+t+' ORDER BY '+k) for t,k in
                [('DimCustomer','SK_CustomerID'),('DimAccount','SK_AccountID'),('Prospect','AgencyID')]}
    try:
        print('Engine:',ch.query('SELECT version()'),flush=True)
        print('Test database:',db,flush=True)
        for file in ('staging_cluster_b.sql','cluster_a.sql','cluster_b.sql','dimessages_audit.sql'):
            for sql in statements((PART2/'ddl'/file).read_text()): query(sql)
        query("INSERT INTO DimDate (SK_DateID,DateValue) VALUES (20150110,'2015-01-10'),(20150111,'2015-01-11'),(20150112,'2015-01-12')")
        query("INSERT INTO DimBroker VALUES (111,11,NULL,'B','One',NULL,NULL,NULL,NULL,true,1,'1800-01-01','9999-12-31')")
        query("INSERT INTO TaxRate VALUES ('N','National',0.1),('L','Local',0.2)")
        query("INSERT INTO StatusType VALUES ('ACTV','Active'),('INAC','Inactive')")
        actions=[]
        for cid in (1,2,3):
            actions.append(dict(ActionSeq=cid,ActionType='NEW',ActionTS='2015-01-01T10:00:00',
                C_ID=str(cid),C_TAX_ID='TX'+str(cid),C_L_NAME='Last'+str(cid),C_F_NAME='First',
                C_GNDR='M',C_TIER='1',C_DOB='1980-01-01',C_ADLINE1='Street'+str(cid),
                C_ZIPCODE='1000',C_CITY='City',C_STATE_PROV='State',C_NAT_TX_ID='N',C_LCL_TX_ID='L',
                C_PRIM_EMAIL='old@example.com',CA_ID=str(cid*100),CA_B_ID='11',CA_TAX_ST='1',CA_NAME='Account'+str(cid*100)))
        insert('stg_CustomerMgmt',actions)
        insert('stg_Prospect',[prospect(x) for x in (1,2,3)])
        historical(ch,db,'2015-01-10')
        before=snapshot()
        inc.init(ch,db)
        # Batch2: direct full-snapshot update clears email and gender; customer 2 changes
        # only because Prospect changed; customer 3 and its account stay untouched.
        # New customer 4 has I+U in one day: latest full snapshot, one dimension row.
        stage([customer(1,10,C_GNDR=None,C_TIER='9',C_DOB='1800-01-01'),
               customer(4,11,'I',C_GNDR=None,C_TIER=None,C_DOB='1800-01-01'),
               customer(4,12,'U',C_GNDR='',C_TIER='2')],
              [account(100,1,20,CA_NAME=None),account(400,4,21,'I')],
              [prospect(1),prospect(2,'800'),prospect(4)])
        reject(lambda: inc.load(ch,db,3,'2015-01-11'),'Expected completed')
        reject(lambda: inc.load(ch,db,2,'2015-01-11',
               {('DimCustomer','C_TIER_INV'):'1'}), 'DIGen expects')
        assert snapshot()==before
        wrong_dob={('DimCustomer','C_DOB_TO'):'0',('DimCustomer','C_DOB_TY'):'0'}
        reject(lambda: inc.metadata_checks(ch,db,wrong_dob,'2015-01-11'),'DOB alerts')
        discrepancies=[]
        inc.metadata_checks(ch,db,wrong_dob,'2015-01-11',discrepancies)
        assert discrepancies==[{'batch_date':'2015-01-11','source_dob_alerts':2,'audit_dob_alerts':0}]
        assert snapshot()==before
        inc.load(ch,db,2,'2015-01-11', {('DimCustomer','C_NEW'):'1',('DimAccount','CA_ADDACCT'):'1',
                    ('DimCustomer','C_TIER_INV'):'2',('DimCustomer','C_DOB_TO'):'2',('DimCustomer','C_DOB_TY'):'0'})
        eq('SELECT CustomerID,Gender,Email1 FROM DimCustomer WHERE IsCurrent AND CustomerID IN (1,4) ORDER BY CustomerID',
           [{'CustomerID':1,'Gender':'U','Email1':None},{'CustomerID':4,'Gender':'U','Email1':None}])
        eq('SELECT CreditRating FROM DimCustomer WHERE IsCurrent AND CustomerID=2',[{'CreditRating':800}])
        assert scalar('SELECT count() FROM DimCustomer')==6
        assert scalar('SELECT count() FROM DimAccount')==6
        assert scalar('SELECT count() FROM DimAccount WHERE AccountID=200')==2
        assert scalar('SELECT count() FROM DimAccount WHERE AccountID=100 AND BatchID=2')==1
        assert scalar('SELECT count() FROM DimAccount WHERE AccountID=300')==1
        eq('SELECT AccountDesc FROM DimAccount WHERE AccountID=100 AND IsCurrent',[{'AccountDesc':None}])
        eq("SELECT SK_RecordDateID,SK_UpdateDateID FROM Prospect WHERE AgencyID='P1'",[{'SK_RecordDateID':20150111,'SK_UpdateDateID':20150110}])
        eq("SELECT SK_RecordDateID,SK_UpdateDateID FROM Prospect WHERE AgencyID='P2'",[{'SK_RecordDateID':20150111,'SK_UpdateDateID':20150111}])
        assert scalar("SELECT count() FROM Prospect WHERE AgencyID='P3' AND SK_RecordDateID=20150110")==1
        # I and U alerts are each counted once per source row, before daily
        # consolidation. The new customer's later valid U must not erase its I alert.
        eq("SELECT MessageText,count() AS n FROM DImessages WHERE BatchID=2 AND "
           "MessageType='Alert' GROUP BY MessageText ORDER BY MessageText",
           [{'MessageText':'DOB out of range','n':2},{'MessageText':'Invalid customer tier','n':2}])
        for text in ('DOB out of range','Invalid customer tier'):
            assert scalar("SELECT count() FROM DImessages WHERE BatchID=2 AND MessageText='"+text+
                          "' AND (MessageData LIKE 'C_ID = 1,%' OR MessageData LIKE 'C_ID = 4,%')")==2
        eq("SELECT MessageText,MessageData FROM DImessages WHERE BatchID=2 AND MessageSource='Prospect' ORDER BY MessageText",
           [{'MessageText':'Inserted rows','MessageData':'1'},{'MessageText':'Source rows','MessageData':'3'},{'MessageText':'Updated rows','MessageData':'1'}])
        # Simulate a downstream fact retaining each original account surrogate key.
        query('CREATE TABLE test_FactKeys ENGINE=MergeTree ORDER BY SK_AccountID AS SELECT SK_AccountID FROM DimAccount')
        reject(lambda: inc.load(ch,db,2,'2015-01-11'),'replay refused')
        stable=snapshot()
        # A bad lookup fails before any target is published.
        stage([customer(1,30,C_ST_ID='INAC')],[account(100,1,40,CA_B_ID=999)], [prospect(1),prospect(2,'800'),prospect(4)])
        reject(lambda: inc.load(ch,db,3,'2015-01-12'),'account broker lookup')
        assert snapshot()==stable
        stage([customer(1,30,C_ST_ID='INAC')],[],[prospect(1),prospect(2,'800'),prospect(4)])
        # A failed shadow-table build/validation must leave published targets unchanged.
        from unittest.mock import patch
        with patch.object(inc,'validate',side_effect=RuntimeError('injected candidate failure')):
            reject(lambda: inc.load(ch,db,3,'2015-01-12'),'injected candidate failure')
        assert snapshot()==stable
        assert scalar("SELECT count() FROM _bi_runs WHERE BatchID=3")==0
        inc.load(ch,db,3,'2015-01-12')
        eq('SELECT Status FROM DimAccount WHERE IsCurrent AND AccountID=100',[{'Status':'Inactive'}])
        eq("SELECT IsCustomer,SK_RecordDateID,SK_UpdateDateID FROM Prospect WHERE AgencyID='P1'",
           [{'IsCustomer':False,'SK_RecordDateID':20150112,'SK_UpdateDateID':20150110}])
        assert scalar('SELECT count() FROM test_FactKeys WHERE SK_AccountID NOT IN (SELECT SK_AccountID FROM DimAccount)')==0
        # Every historical row retains its key and all content except its closing metadata.
        after=snapshot()
        for table in ('DimCustomer','DimAccount'):
            sk='SK_CustomerID' if table=='DimCustomer' else 'SK_AccountID'
            new={x[sk]:x for x in after[table]}
            for old in before[table]:
                assert {k:v for k,v in old.items() if k not in ('IsCurrent','EndDate')}=={
                    k:v for k,v in new[old[sk]].items() if k not in ('IsCurrent','EndDate')}
        # A persisted incomplete publication blocks a later call before it can touch data.
        query("INSERT INTO _bi_runs VALUES (3,'2015-01-12','STARTED',now64(3))")
        query("ALTER TABLE _bi_runs DELETE WHERE BatchID=3 AND State='COMPLETED' SETTINGS mutations_sync=1")
        reject(lambda: inc.preflight(ch,db,3,'2015-01-12'),'Interrupted publication')
        print('PASS HL -> Batch2 -> Batch3: snapshots, cascades, stable keys, Prospect dates/status counts, I/U source-row alerts',flush=True)
        print('PASS replay/order guards, lookup failure, pre-publication failure, interrupted-publication guard',flush=True)
        ok=True
    finally:
        if ok: ch.query('DROP DATABASE '+db+' SYNC')
        else: print('Failure: kept test database',db,flush=True)
    print('SUCCESS: Cluster B incremental synthetic integration',flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--embedded',action='store_true')
    parser.add_argument('--url',default='http://localhost:8123')
    parser.add_argument('--user',default='default')
    parser.add_argument('--password',default='infoh419')
    args=parser.parse_args()
    run(Embedded() if args.embedded else ClickHouse(args.url,args.user,args.password))


if __name__=='__main__': main()
