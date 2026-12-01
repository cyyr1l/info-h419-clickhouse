#!/usr/bin/env python3
"""Integration test of the real staging-to-DW SQL with small synthetic inputs.

Default: existing Docker ClickHouse via HTTP. Standard library only.
  python3 part2-tpcdi/tests/test_cluster_b_historical.py
Optional embedded engine for contributors: --embedded (requires chDB).
Creates a unique test database. Success removes it, failure retains it.
"""
import argparse
import json
from pathlib import Path
import sys
import uuid
import tempfile
import csv
from unittest.mock import patch

PART2 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PART2/'scripts'))
import load_cluster_b as loader
from load_staging_cluster_b import ClickHouse, statements
from load_cluster_b import load, prepared_checks


class Embedded:
    def __init__(self):
        from chdb import session
        self.session=session.Session()
    def query(self,sql,database=None,params=None,data=None):
        for name,value in (params or {}).items():
            sql=sql.replace('{'+name+':String}',"'"+str(value).replace("'","''")+"'")
        if data is not None:
            sql+='\n'+data.decode()
        return str(self.session.query(('USE '+database+'; ' if database else '')+sql,'TSV')).strip()


def run(ch):
    db='tpcdi_b_test_'+uuid.uuid4().hex[:12]
    ch.query('CREATE DATABASE '+db+' ENGINE=Atomic')
    success=False
    try:
        print('Engine:',ch.query('SELECT version()'),flush=True)
        print('Test database:',db,flush=True)
        for name in ['ddl/staging_cluster_b.sql','ddl/cluster_a.sql','ddl/cluster_b.sql','ddl/dimessages_audit.sql']:
            for sql in statements((PART2/name).read_text()):
                ch.query(sql,db)
        ch.query("INSERT INTO DimDate (SK_DateID,DateValue) VALUES (20150110,'2015-01-10')",db)
        ch.query("INSERT INTO DimBroker VALUES (111,11,NULL,'B','One',NULL,NULL,NULL,NULL,true,1,'1800-01-01','9999-12-31')",db)
        ch.query("INSERT INTO TaxRate VALUES ('N','National',0.1),('L','Local',0.2)",db)
        ch.query("INSERT INTO StatusType VALUES ('ACTV','Active'),('INAC','Inactive')",db)
        actions=[]
        def action(kind,cid,day,clock='10:00:00',**fields):
            row={'ActionSeq':len(actions)+1,'ActionType':kind,'ActionTS':f'2015-01-{day:02d}T{clock}','C_ID':str(cid)}
            row.update(fields)
            actions.append(row)
        def new(cid,day,ca,name,**fields):
            base={'C_TAX_ID':'TX_'+str(cid),'C_GNDR':'f','C_TIER':'1','C_DOB':'1980-01-01',
                  'C_L_NAME':name,'C_F_NAME':'Alice' if cid==1 else 'Tom' if cid==2 else 'Ben',
                  'C_ADLINE1':'Street '+str(cid),'C_ZIPCODE':'1000','C_CITY':'Brussels','C_STATE_PROV':'BRU',
                  'C_NAT_TX_ID':'N','C_LCL_TX_ID':'L','CA_ID':str(ca),'CA_B_ID':'11','CA_TAX_ST':'0','CA_NAME':'Initial'}
            base.update(fields)
            action('NEW',cid,day,**base)
        new(1,1,100,'Original', C_PRIM_EMAIL='old@mail',C_PHONE_1_C_CTRY_CODE='32',
            C_PHONE_1_C_AREA_CODE='2',C_PHONE_1_C_LOCAL='1234',C_PHONE_1_C_EXT='x')
        new(2,1,200,'Two',C_TIER='4',C_DOB='2110-01-01',C_GNDR='?',C_ADLINE2='Unit',
            C_PHONE_1_C_LOCAL='55', C_PHONE_2_C_AREA_CODE='9',C_PHONE_2_C_LOCAL='77',
            C_PHONE_3_C_CTRY_CODE='32',C_PHONE_3_C_LOCAL='33')
        action('UPDACCT',1,2,'09:00:00',CA_ID='100',CA_NAME='',CA_TAX_ST='1')
        action('ADDACCT',1,2,'09:30:00',CA_ID='101',CA_B_ID='11',CA_NAME='Second',CA_TAX_ST='2')
        action('UPDCUST',1,2,C_L_NAME='Final',C_PHONE_1_C_AREA_CODE='3',C_TIER='9')
        # Same timestamp, last file position wins. Empty clears while other fields carry forward.
        action('UPDCUST',1,2,C_PRIM_EMAIL='',C_PHONE_1_C_AREA_CODE='',C_TIER='')
        action('UPDCUST',2,2,C_CTRY='',C_GNDR='',C_DOB='1800-01-01')
        new(3,3,300,'Three',C_DOB='1915-01-10',C_GNDR=None,C_TIER=None)
        action('CLOSEACCT',1,3,CA_ID='100')
        action('INACT',1,4)
        action('UPDACCT',2,5,CA_ID='200',CA_NAME='Changed',CA_TAX_ST='')
        ch.query('INSERT INTO stg_CustomerMgmt FORMAT JSONEachRow',db,
                 data=('\n'.join(json.dumps(x) for x in actions)+'\n').encode())
        prospects=[
            {'AgencyID':'P1','LastName':'FINAL','FirstName':'ALICE','AddressLine1':'STREET 1',
             'PostalCode':'1000','City':'Brussels','State':'BRU','NetWorth':'2000001','Income':'300000',
             'NumberChildren':'4','NumberCreditCards':'8','Age':'24','CreditRating':'500','NumberCars':'4'},
            {'AgencyID':'P2','LastName':'two','FirstName':'tom','AddressLine1':'Street 2','AddressLine2':'Unit',
             'PostalCode':'1000','City':'Brussels','State':'BRU','NetWorth':'200000','Income':'60000',
             'Age':'50','CreditRating':'700'},
            {'AgencyID':'P3','LastName':'Three','FirstName':'Ben','AddressLine1':'Street 3',
             'PostalCode':'1000','City':'Brussels','State':'BRU'},
            {'AgencyID':'P4','LastName':'Nobody','FirstName':'Else','City':'City','State':'S',
             'Income':'40000','NumberChildren':'4','Age':'50','CreditRating':'500','NetWorth':'10'},
        ]
        ch.query('INSERT INTO stg_Prospect FORMAT JSONEachRow',db,
                 data=('\n'.join(json.dumps(x) for x in prospects)+'\n').encode())
        load(ch,db,'2015-01-10')
        def rows(sql):
            return json.loads(ch.query(sql+' FORMAT JSON',db))['data']
        def exactly(sql,expected):
            actual=rows(sql)
            for row in actual:
                if 'n' in row:
                    row['n']=int(row['n'])
                for field in ('CustomerID','AccountID'):
                    if field in row:
                        row[field]=str(row[field])
            if actual != expected:
                raise AssertionError(f'{sql}\nexpected={expected}\nactual={actual}')
        exactly('SELECT CustomerID,EffectiveDate,EndDate,LastName,Email1,Phone1,Country,Gender,AgencyID FROM DimCustomer ORDER BY CustomerID,EffectiveDate',[
            {'CustomerID':'1','EffectiveDate':'2015-01-01','EndDate':'2015-01-02','LastName':'Original','Email1':'old@mail','Phone1':'+32 (2) 1234x','Country':None,'Gender':'F','AgencyID':None},
            {'CustomerID':'1','EffectiveDate':'2015-01-02','EndDate':'2015-01-04','LastName':'Final','Email1':None,'Phone1':'1234x','Country':None,'Gender':'F','AgencyID':None},
            {'CustomerID':'1','EffectiveDate':'2015-01-04','EndDate':'9999-12-31','LastName':'Final','Email1':None,'Phone1':'1234x','Country':None,'Gender':'F','AgencyID':'P1'},
            {'CustomerID':'2','EffectiveDate':'2015-01-01','EndDate':'2015-01-02','LastName':'Two','Email1':None,'Phone1':'55','Country':None,'Gender':'U','AgencyID':None},
            {'CustomerID':'2','EffectiveDate':'2015-01-02','EndDate':'9999-12-31','LastName':'Two','Email1':None,'Phone1':'55','Country':None,'Gender':'U','AgencyID':'P2'},
            {'CustomerID':'3','EffectiveDate':'2015-01-03','EndDate':'9999-12-31','LastName':'Three','Email1':None,'Phone1':None,'Country':None,'Gender':'U','AgencyID':'P3'},
        ])
        exactly("SELECT Phone2,Phone3,NationalTaxRate,LocalTaxRate FROM DimCustomer WHERE CustomerID=2 AND IsCurrent",[
            {'Phone2':'(9) 77','Phone3':'33','NationalTaxRate':0.1,'LocalTaxRate':0.2}])
        # Explicit expected account history checks the cascade with no account input event.
        exactly('SELECT AccountID,EffectiveDate,EndDate,Status,AccountDesc,TaxStatus FROM DimAccount ORDER BY AccountID,EffectiveDate',[
            {'AccountID':'100','EffectiveDate':'2015-01-01','EndDate':'2015-01-02','Status':'Active','AccountDesc':'Initial','TaxStatus':0},
            {'AccountID':'100','EffectiveDate':'2015-01-02','EndDate':'2015-01-03','Status':'Active','AccountDesc':None,'TaxStatus':1},
            {'AccountID':'100','EffectiveDate':'2015-01-03','EndDate':'2015-01-04','Status':'Inactive','AccountDesc':None,'TaxStatus':1},
            {'AccountID':'100','EffectiveDate':'2015-01-04','EndDate':'9999-12-31','Status':'Inactive','AccountDesc':None,'TaxStatus':1},
            {'AccountID':'101','EffectiveDate':'2015-01-02','EndDate':'2015-01-04','Status':'Active','AccountDesc':'Second','TaxStatus':2},
            {'AccountID':'101','EffectiveDate':'2015-01-04','EndDate':'9999-12-31','Status':'Inactive','AccountDesc':'Second','TaxStatus':2},
            {'AccountID':'200','EffectiveDate':'2015-01-01','EndDate':'2015-01-02','Status':'Active','AccountDesc':'Initial','TaxStatus':0},
            {'AccountID':'200','EffectiveDate':'2015-01-02','EndDate':'2015-01-05','Status':'Active','AccountDesc':'Initial','TaxStatus':0},
            {'AccountID':'200','EffectiveDate':'2015-01-05','EndDate':'9999-12-31','Status':'Active','AccountDesc':'Changed','TaxStatus':None},
            {'AccountID':'300','EffectiveDate':'2015-01-03','EndDate':'9999-12-31','Status':'Active','AccountDesc':'Initial','TaxStatus':0},
        ])
        exactly('SELECT AgencyID,toUInt8(IsCustomer) AS IsCustomer,MarketingNameplate FROM Prospect ORDER BY AgencyID',[
            {'AgencyID':'P1','IsCustomer':0,'MarketingNameplate':'HighValue+Expenses+MoneyAlert+Spender+Inherited'},
            {'AgencyID':'P2','IsCustomer':1,'MarketingNameplate':'Boomer'},
            {'AgencyID':'P3','IsCustomer':1,'MarketingNameplate':None},
            {'AgencyID':'P4','IsCustomer':0,'MarketingNameplate':'Expenses+Boomer+MoneyAlert'},
        ])
        exactly('SELECT MessageText,MessageData FROM DImessages WHERE MessageType=\'Alert\' ORDER BY MessageText,MessageData',[
            {'MessageText':'DOB out of range','MessageData':'C_ID = 2, C_DOB = 2110-01-01'},
            {'MessageText':'Invalid customer tier','MessageData':'C_ID = 2, C_TIER = 4'},
            {'MessageText':'Invalid customer tier','MessageData':'C_ID = 3, C_TIER = NULL'},
        ])
        exactly("SELECT MessageData FROM DImessages WHERE MessageSource='Prospect' AND MessageType='Status' AND MessageText='Inserted rows'",[{'MessageData':'4'}])
        # Invalid/empty UPDCUST tiers remain in history but create no NEW-action alerts.
        exactly("SELECT Tier FROM DimCustomer WHERE CustomerID=1 AND EffectiveDate>=toDate32('2015-01-02') ORDER BY EffectiveDate",
                [{'Tier':None},{'Tier':None}])
        exactly("SELECT count() AS n FROM DimCustomer WHERE isNull(Gender)",[{'n':0}])
        # Prove the domain check catches NULL, rather than passing UNKNOWN in SQL.
        ch.query("ALTER TABLE DimCustomer UPDATE Gender=NULL WHERE CustomerID=3 SETTINGS mutations_sync=1",db)
        try:
            loader.validate(ch,db)
        except RuntimeError as exc:
            assert 'customer gender domain' in str(exc)
        else:
            raise AssertionError('NULL gender must fail validation')
        ch.query("ALTER TABLE DimCustomer UPDATE Gender='U' WHERE CustomerID=3 SETTINGS mutations_sync=1",db)
        print('PASS NEW-only alerts, missing tier, NULL/empty gender -> U, NULL-gender rejection',flush=True)
        # Empty matches in joins must remain NULL, not default empty strings or zeroes.
        columns=[r['name'] for r in rows('DESCRIBE TABLE _b_prospect')]
        selected=','.join("'P5'" if c=='AgencyID' else 'p.'+c for c in columns)
        ch.query("INSERT INTO _b_prospect SELECT "+selected+" FROM _b_prospect p WHERE p.AgencyID='P1'",db)
        try:
            prepared_checks(ch,db)
        except RuntimeError as exc:
            assert 'unambiguous Prospect match keys' in str(exc)
        else:
            raise AssertionError('ambiguous matches must fail instead of multiplying customers')
        ch.query("ALTER TABLE _b_prospect DELETE WHERE AgencyID='P5' SETTINGS mutations_sync=1",db)
        with tempfile.TemporaryDirectory() as tmp:
            fake_repo=Path(tmp)
            batch=fake_repo/'data/tpcdi/sf10/Batch1'
            batch.mkdir(parents=True)
            (batch/'BatchDate.txt').write_text('2015-01-10\n')
            with (batch/'CustomerMgmt_audit.csv').open('w',newline='') as handle:
                writer=csv.writer(handle)
                writer.writerow(['DataSet','Attribute','Value'])
                for kind,key in loader.AUDIT_ACTIONS.items():
                    writer.writerow([*key,sum(a['ActionType']==kind for a in actions)])
                writer.writerow(['Prospect','P_RECORDS',4])
            def invoke(*extra):
                with patch.object(loader,'REPO',fake_repo), patch.object(loader,'ClickHouse',lambda *a:ch), \
                     patch.object(sys,'argv',['load_cluster_b.py','--sf','10','--database',db,*extra]):
                    loader.main()
            try:
                invoke()
            except SystemExit as exc:
                assert 'populated' in str(exc)
            else:
                raise AssertionError('default reload must refuse a populated target')
            invoke('--rebuild')
            exactly("SELECT count() AS n FROM DImessages WHERE MessageSource='Prospect'",[{'n':1}])
            ch.query('CREATE TABLE DimTrade (x UInt8) ENGINE=Memory',db)
            ch.query('INSERT INTO DimTrade VALUES (1)',db)
            try:
                invoke('--rebuild')
            except SystemExit as exc:
                assert 'DimTrade is populated' in str(exc)
            else:
                raise AssertionError('reload must refuse populated dependent tables')
        print('PASS reload refusal, explicit rebuild, message cleanup and downstream-key protection',flush=True)
        print('PASS explicit expected rows, phone cases, demographic timing, exact alerts, duplicate-match rejection',flush=True)
        success=True
        print('SUCCESS: real Cluster B historical transformations on synthetic staging',flush=True)
    finally:
        if success:
            ch.query('DROP DATABASE '+db+' SYNC')
        else:
            print('Test failed. Database retained:',db,flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--embedded',action='store_true')
    p.add_argument('--url',default='http://localhost:8123')
    p.add_argument('--password',default='infoh419')
    a=p.parse_args()
    run(Embedded() if a.embedded else ClickHouse(a.url,'default',a.password))

if __name__=='__main__':
    main()
