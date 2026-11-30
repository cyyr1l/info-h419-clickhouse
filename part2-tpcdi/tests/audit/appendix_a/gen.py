"""Random, mostly consistent TPC-DI DW data with injected faults, for differential tests of audit.sql."""
import datetime as dt
import random

D = dt.date
EOT = D(9999, 12, 31)
WIN = {1: (D(1950, 1, 1), D(2017, 7, 7)), 2: (D(2017, 7, 8), D(2017, 7, 8)), 3: (D(2017, 7, 9), D(2017, 7, 9))}
ISO = lambda d: d.isoformat()
SK = lambda d: int(d.strftime('%Y%m%d'))


def gen(seed, f):
    r = random.Random(seed)
    bad = lambda: r.random() < f          # inject a fault?
    T = {}

    def rdate(b):
        lo, hi = WIN[b]
        return lo + dt.timedelta(days=r.randint(0, (hi - lo).days)) if b == 1 else lo

    dates = set()

    def use(d):
        dates.add(d)
        return SK(d)

    # ---- SCD2 helper: versions of n entities; batch 1 history, maybe more versions in batches 2, 3
    def scd2(n, multi_batch):
        rows = []
        for e in range(1, n + 1):
            k = r.randint(1, 3)
            eff = sorted({rdate(1) for _ in range(k)})
            vers = [(d, 1) for d in eff]
            if multi_batch:
                for b in (2, 3):
                    if r.random() < 0.4:
                        vers.append((WIN[b][0], b))
            for i, (d, b) in enumerate(vers):
                end = vers[i + 1][0] if i + 1 < len(vers) else EOT
                rows.append(dict(id=e, eff=d, end=end, batch=b, cur=end == EOT))
        for x in rows:                     # faults
            if bad(): x['end'] = x['eff'] if r.random() < 0.5 else x['end'] - dt.timedelta(days=1)
            if bad(): x['cur'] = not x['cur']
            if bad(): x['batch'] = r.choice([1, 2, 3, 4])
            if bad() and x['batch'] == 1: x['eff'] = D(1949, 12, 31)
        sks = list(range(1, len(rows) + 1))
        if bad() and len(sks) > 1: sks[-1] = sks[0]
        for x, s in zip(rows, sks): x['sk'] = s
        return rows

    # ---- reference tables
    T['Industry'] = [dict(IN_ID=f'I{i}', IN_NAME=n, IN_SC_ID='S') for i, n in enumerate(['Tech', 'Food', 'Oil', 'Tech'])]
    taxes = [(f'TX{i}', f'Rate {i}', round(r.choice([0.01, 0.02, 0.05, 0.1]), 5)) for i in range(12)]
    T['TaxRate'] = [dict(TX_ID=a, TX_NAME=b, TX_RATE=c) for a, b, c in taxes]

    # ---- DimBroker
    nb = r.randint(2, 5)
    T['DimBroker'] = [dict(SK_BrokerID=i, BrokerID=i, ManagerID=None, FirstName='F', LastName='L', MiddleInitial=None, Branch=None,
                           Office=None, Phone=None, IsCurrent=not bad(), BatchID=2 if bad() else 1,
                           EffectiveDate=ISO(D(1950, 1, 2) if bad() else D(1950, 1, 1)), EndDate=ISO(D(2000, 1, 1) if bad() else EOT))
                      for i in range(1, nb + 1)]

    # ---- DimCompany
    comp = scd2(r.randint(2, 5), False)
    T['DimCompany'] = []
    for x in comp:
        T['DimCompany'].append(dict(SK_CompanyID=x['sk'], CompanyID=x['id'], Status='Gone' if bad() else r.choice(['Active', 'Inactive']),
            Name=f"Co{1 if bad() else x['id']}", Industry='Nope' if bad() else r.choice(['Tech', 'Food', 'Oil']),
            SPrating=r.choice(['AAA', 'B-', None, 'ZZ' if bad() else 'A']), isLowGrade=None, CEO='c', AddressLine1='a', AddressLine2=None,
            PostalCode='p', City='c', StateProv='s', Country=r.choice(['Canada', 'United States of America', '', None, 'France' if bad() else '']),
            Description='d', FoundingDate=None, IsCurrent=x['cur'], BatchID=x['batch'], EffectiveDate=ISO(x['eff']), EndDate=ISO(x['end'])))
    comp_sks = [x['SK_CompanyID'] for x in T['DimCompany']]

    # ---- DimSecurity (SK_CompanyID: a company version valid at the security's dates, unless fault)
    sec = scd2(r.randint(2, 6), False)
    T['DimSecurity'] = []
    for x in sec:
        okc = [c for c in T['DimCompany'] if c['EffectiveDate'] <= ISO(x['eff']) and ISO(x['end']) <= c['EndDate']]
        c = r.choice(okc)['SK_CompanyID'] if okc and not bad() else r.choice(comp_sks)
        T['DimSecurity'].append(dict(SK_SecurityID=x['sk'], Symbol=f"S{x['id']}", Issue='X' if bad() else r.choice(['COMMON', 'PREF_A']),
            Status='Dead' if bad() else r.choice(['Active', 'Inactive']), Name='n', ExchangeID='LSE' if bad() else r.choice(['NYSE', 'AMEX']), SK_CompanyID=c,
            SharesOutstanding=1, FirstTrade=ISO(D(1990, 1, 1)), FirstTradeOnExchange=ISO(D(1990, 1, 1)), Dividend=1,
            IsCurrent=x['cur'], BatchID=x['batch'], EffectiveDate=ISO(x['eff']), EndDate=ISO(x['end'])))
    sec_sks = [x['SK_SecurityID'] for x in T['DimSecurity']]

    # ---- Financial
    T['Financial'] = []
    for _ in range(r.randint(1, 6)):
        y, q = r.randint(1950, 2018 if bad() else 2017), r.choice([1, 2, 3, 4, 5] if bad() else [1, 2, 3, 4])
        start = D(y, (min(q, 4) - 1) * 3 + 1, 2 if bad() else 1)
        rev, earn, ob, od = r.randint(100, 900) * 10, r.randint(10, 90) * 10, r.randint(1, 9) * 10, r.randint(1, 9) * 10
        T['Financial'].append(dict(SK_CompanyID=99 if bad() else r.choice(comp_sks), FI_YEAR=y, FI_QTR=q, FI_QTR_START_DATE=ISO(start),
            FI_REVENUE=rev, FI_NET_EARN=earn, FI_BASIC_EPS=round(earn / ob + (1 if bad() else 0.1), 2), FI_DILUT_EPS=round(earn / od, 2),
            FI_MARGIN=round(earn / rev, 2), FI_INVENTORY=0, FI_ASSETS=0, FI_LIABILITY=0, FI_OUT_BASIC=ob, FI_OUT_DILUT=od))

    # ---- DimCustomer
    cust = scd2(r.randint(3, 7), True)
    T['DimCustomer'] = []
    for x in cust:
        lt, nt = r.choice(taxes), r.choice(taxes)
        T['DimCustomer'].append(dict(SK_CustomerID=x['sk'], CustomerID=x['id'], TaxID='12345' if bad() else '123-45-6789',
            Status='Weird' if bad() else r.choice(['Active', 'Inactive']), LastName=f"L{x['id']}", FirstName='F', MiddleInitial=None,
            Gender='X' if bad() else r.choice(['M', 'F', 'U', None]), Tier=1, DOB=ISO(D(1970, 1, 1)), AddressLine1='A', AddressLine2=r.choice([None, 'B']),
            PostalCode='P', City='C', StateProv='S', Country=None,
            Phone1=r.choice(['+1 (123) 456-7890', '(123) 456-7890 x1', '456-7890', '', None, 'bad' if bad() else '']),
            Phone2=r.choice(['456-7890', None, '12' if bad() else '']), Phone3=r.choice([None, '(123) 456-7890', 'x' if bad() else None]),
            Email1=r.choice(['a.b@c.com', None, 'abc' if bad() else 'x.y@z.org']), Email2=r.choice(['', None, 'a.b@c.d', 'q@q' if bad() else '']),
            NationalTaxRateDesc=nt[1], NationalTaxRate=0.99 if bad() else nt[2], LocalTaxRateDesc=lt[1], LocalTaxRate=lt[2],
            AgencyID=r.choice([None, f"AG{x['id']}"]), CreditRating=r.choice([None, 500, 700]), NetWorth=r.choice([None, 50000, 2000000]),
            MarketingNameplate=r.choice([None, 'Boomer']), IsCurrent=x['cur'], BatchID=x['batch'], EffectiveDate=ISO(x['eff']), EndDate=ISO(x['end'])))

    # ---- DimAccount (SK_CustomerID / SK_BrokerID valid at its dates unless fault)
    acc = scd2(r.randint(3, 8), True)
    T['DimAccount'] = []
    for x in acc:
        okc = [c for c in T['DimCustomer'] if c['EffectiveDate'] <= ISO(x['eff']) and ISO(x['end']) <= c['EndDate']]
        c = r.choice(okc)['SK_CustomerID'] if okc and not bad() else r.choice(T['DimCustomer'])['SK_CustomerID']
        T['DimAccount'].append(dict(SK_AccountID=x['sk'], AccountID=x['id'], SK_BrokerID=99 if bad() else r.randint(1, nb), SK_CustomerID=c,
            Status='Zzz' if bad() else r.choice(['Active', 'Inactive']), AccountDesc=None, TaxStatus=5 if bad() else r.choice([0, 1, 2, None]),
            IsCurrent=x['cur'], BatchID=x['batch'], EffectiveDate=ISO(x['eff']), EndDate=ISO(x['end'])))

    # ---- Prospect (some match current customers exactly, some differ in a demographic field)
    T['Prospect'] = []
    for i, c in enumerate([c for c in T['DimCustomer'] if c['IsCurrent']] + [None] * r.randint(1, 4)):
        b = r.choice([1, 2, 3])
        rec = rdate(b) - dt.timedelta(days=1 if bad() else 0)
        upd = rec + dt.timedelta(days=1) if bad() else rec - dt.timedelta(days=r.randint(0, 3))
        nw, inc, age, kids, cars, cards, cr = (r.choice([None, 50000, 2000000]), r.choice([None, 30000, 300000]), r.choice([None, 20, 50]),
                                              r.choice([None, 1, 4]), r.choice([None, 1, 4]), r.choice([None, 2, 6, 8]), r.choice([None, 500, 700]))
        tags = []
        if (nw or 0) > 1000000 or (inc or 0) > 200000: tags.append('HighValue')
        if (kids or 0) > 3 or (cards or 0) > 5: tags.append('Expenses')
        if (age or 0) > 45: tags.append('Boomer')
        if (inc if inc is not None else 50000) < 50000 or (cr if cr is not None else 600) < 600 or (nw if nw is not None else 100000) < 100000: tags.append('MoneyAlert')
        if (cars or 0) > 3 or (cards or 0) > 7: tags.append('Spender')
        if (age if age is not None else 25) < 25 and (nw or 0) > 1000000: tags.append('Inherited')
        mn = '+'.join(tags)
        if bad(): mn = r.choice(['Bogus', 'HighValue+HighValue', None])
        row = dict(AgencyID=f'P{i}', SK_RecordDateID=use(rec), SK_UpdateDateID=use(upd), BatchID=b, IsCustomer=False,
                   LastName=f'Q{i}', FirstName='F', MiddleInitial=None, Gender=None, AddressLine1='A', AddressLine2=None, PostalCode='P',
                   City='C', State='S', Country=r.choice(['Canada', 'United States of America', None, 'Mars' if bad() else None]), Phone=None,
                   Income=inc, NumberCars=cars, NumberChildren=kids, MaritalStatus=None, Age=age, CreditRating=cr, OwnOrRentFlag=None,
                   Employer=None, NumberCreditCards=cards, NetWorth=nw, MarketingNameplate=mn)
        if c is not None and c['AgencyID'] is not None:
            row.update(LastName=c['LastName'], FirstName=c['FirstName'], AddressLine1=c['AddressLine1'], AddressLine2=c['AddressLine2'],
                       PostalCode=c['PostalCode'], CreditRating=c['CreditRating'], NetWorth=c['NetWorth'], MarketingNameplate=c['MarketingNameplate'])
            if bad(): row['CreditRating'] = 1
        T['Prospect'].append(row)

    def valid_at(tab, skcol, sk, d):
        return any(x[skcol] == sk and x['EffectiveDate'] <= ISO(d) <= x['EndDate'] for x in T[tab])

    def pick_valid(tab, skcol, d):
        ok = [x[skcol] for x in T[tab] if x['EffectiveDate'] <= ISO(d) <= x['EndDate']]
        return r.choice(ok) if ok and not bad() else r.choice([x[skcol] for x in T[tab]])

    # ---- DimTrade
    T['DimTrade'] = []
    for i in range(1, r.randint(2, 8)):
        b = r.choice([1, 2, 3])
        typ = 'Weird' if bad() else r.choice(['Market Buy', 'Limit Sell', 'Stop Loss'])
        cre = rdate(b) if not (typ.startswith('Limit') and b > 1 and r.random() < 0.5) else rdate(1)
        if bad(): cre = WIN[b][1] + dt.timedelta(days=1)
        clo = None if r.random() < 0.4 else (cre if b == 1 else WIN[b][0])
        if clo and bad(): clo = clo - dt.timedelta(days=400)
        st = 'Lost' if bad() else r.choice(['Canceled', 'Completed', 'Active'])
        T['DimTrade'].append(dict(TradeID=i, SK_BrokerID=r.choice([None, 1]) if bad() else r.randint(1, nb), SK_CreateDateID=use(cre),
            SK_CreateTimeID=1, SK_CloseDateID=use(clo) if clo else None, SK_CloseTimeID=1 if clo else None, Status=st, Type=typ, CashFlag=True,
            SK_SecurityID=pick_valid('DimSecurity', 'SK_SecurityID', cre), SK_CompanyID=pick_valid('DimCompany', 'SK_CompanyID', cre),
            Quantity=1, BidPrice=1, SK_CustomerID=pick_valid('DimCustomer', 'SK_CustomerID', cre),
            SK_AccountID=pick_valid('DimAccount', 'SK_AccountID', cre), ExecutedBy='e', TradePrice=None, Fee=None, Commission=None, Tax=None,
            BatchID=b))

    # ---- facts
    def factdate(b):
        d = rdate(b)
        return d + dt.timedelta(days=5) if bad() else d

    T['FactCashBalances'] = []
    T['FactHoldings'] = []
    T['FactMarketHistory'] = []
    T['FactWatches'] = []
    for _ in range(r.randint(2, 7)):
        b = r.choice([1, 2, 3]); d = factdate(b)
        T['FactCashBalances'].append(dict(SK_CustomerID=pick_valid('DimCustomer', 'SK_CustomerID', d), SK_AccountID=pick_valid('DimAccount', 'SK_AccountID', d),
                                          SK_DateID=use(d), Cash=1, BatchID=b))
    closed = [t for t in T['DimTrade'] if t['SK_CloseDateID']]
    for _ in range(r.randint(1, 6)):
        t = r.choice(closed) if closed else None
        b = t['BatchID'] if t else 1
        dsk = t['SK_CloseDateID'] if t and not bad() else use(factdate(b))
        d = dt.datetime.strptime(str(dsk), '%Y%m%d').date()
        T['FactHoldings'].append(dict(TradeID=1, CurrentTradeID=t['TradeID'] if t else 77, SK_CustomerID=pick_valid('DimCustomer', 'SK_CustomerID', d),
            SK_AccountID=pick_valid('DimAccount', 'SK_AccountID', d), SK_SecurityID=pick_valid('DimSecurity', 'SK_SecurityID', d),
            SK_CompanyID=pick_valid('DimCompany', 'SK_CompanyID', d), SK_DateID=dsk, SK_TimeID=1 if not bad() else 2,
            CurrentPrice=None, CurrentHolding=1, BatchID=b))
    for _ in range(r.randint(2, 7)):
        b = r.choice([1, 2, 3]); d = factdate(b) - dt.timedelta(days=1)
        lo, dl, cp, dh, hi = sorted(r.randint(1, 50) for _ in range(5))
        if bad(): lo, hi = hi, lo
        T['FactMarketHistory'].append(dict(SK_SecurityID=pick_valid('DimSecurity', 'SK_SecurityID', d), SK_CompanyID=pick_valid('DimCompany', 'SK_CompanyID', d),
            SK_DateID=use(d), PERatio=None, Yield=1, FiftyTwoWeekHigh=hi, SK_FiftyTwoWeekHighDate=1, FiftyTwoWeekLow=lo, SK_FiftyTwoWeekLowDate=1,
            ClosePrice=cp, DayHigh=dh, DayLow=dl, Volume=1, BatchID=b))
    for _ in range(r.randint(2, 7)):   # one watch per (customer, security): FactWatches is a ReplacingMergeTree on that key
        b = r.choice([1, 2, 3]); dp = factdate(b)
        rem = None if r.random() < 0.5 else (dp if not bad() else dp - dt.timedelta(days=1))
        T['FactWatches'].append(dict(SK_CustomerID=pick_valid('DimCustomer', 'SK_CustomerID', dp), SK_SecurityID=pick_valid('DimSecurity', 'SK_SecurityID', dp),
            SK_DateID_DatePlaced=use(dp), SK_DateID_DateRemoved=use(rem) if rem else None, BatchID=b))
        w = T['FactWatches']
        if any((x['SK_CustomerID'], x['SK_SecurityID']) == (w[-1]['SK_CustomerID'], w[-1]['SK_SecurityID']) for x in w[:-1]): w.pop()

    # ---- DimDate: every used date, sometimes one missing
    for b in WIN: dates.update(WIN[b])
    dl = sorted(dates)
    if bad() and len(dl) > 3: dl.remove(r.choice(dl))
    T['DimDate'] = [dict(SK_DateID=SK(d), DateValue=ISO(d), DateDesc='', CalendarYearID=d.year, CalendarYearDesc='', CalendarQtrID=0, CalendarQtrDesc='',
                         CalendarMonthID=0, CalendarMonthDesc='', CalendarWeekID=0, CalendarWeekDesc='', DayOfWeekNum=0, DayOfWeekDesc='',
                         FiscalYearID=0, FiscalYearDesc='', FiscalQtrID=0, FiscalQtrDesc='', HolidayFlag=False) for d in dl]

    # ---- Audit: values derived from the data, sometimes off by one
    A = []
    def aud(ds, b, attr, v=None, date=None):
        if v is not None and bad(): v += r.choice([-1, 1])
        A.append(dict(DataSet=ds, BatchID=b, Date=ISO(date) if date else None, Attribute=attr, Value=v, DValue=None))
    cnt = lambda tab, b, cond=lambda x: True: sum(1 for x in T[tab] if x['BatchID'] == b and cond(x))
    for b in (1, 2, 3):
        if bad() and b == 3: continue                      # a missing batch
        aud('Batch', b, 'FirstDay', date=WIN[b][0]); aud('Batch', b, 'LastDay', date=WIN[b][1])
        nc = cnt('DimCustomer', b)
        aud('DimCustomer', b, 'C_NEW', nc // 2); aud('DimCustomer', b, 'C_UPDCUST', nc - nc // 2); aud('DimCustomer', b, 'C_ID_HIST', 0)
        aud('DimCustomer', b, 'C_INACT', r.randint(0, 2)); aud('DimCustomer', b, 'C_DOB_TO', r.randint(0, 2)); aud('DimCustomer', b, 'C_DOB_TY', 0)
        aud('DimCustomer', b, 'C_TIER_INV', r.randint(0, 2))
        na = cnt('DimAccount', b)
        aud('DimAccount', b, 'CA_ADDACCT', na - (1 if b == 1 else 0)); aud('DimAccount', b, 'CA_CLOSEACCT', 0); aud('DimAccount', b, 'CA_UPDACCT', 0)
        aud('DimAccount', b, 'CA_ID_HIST', nc - nc // 2 if b == 1 else 0)
        if b == 1:
            aud('DimSecurity', 1, 'FW_SEC', len(T['DimSecurity'])); aud('DimCompany', 1, 'FW_CMP', len(T['DimCompany']))
            aud('DimBroker', 1, 'HR_BROKERS', nb); aud('Financial', 1, 'FW_FIN', len(T['Financial']))
            aud('Generator', 1, 'SF', 1)
        aud('FactWatches', b, 'WH_ACTIVE', cnt('FactWatches', b)); aud('FactWatches', b, 'WH_RECORDS', cnt('FactWatches', b))
        aud('FactMarketHistory', b, 'DM_RECORDS', cnt('FactMarketHistory', b)); aud('FactHoldings', b, 'HH_RECORDS', cnt('FactHoldings', b))
        aud('DimTrade', b, 'T_NEW', cnt('DimTrade', b)); aud('DimTrade', b, 'T_CanceledTrades', cnt('DimTrade', b, lambda x: x['Status'] == 'Canceled'))
        aud('DimTrade', b, 'T_InvalidCommision', r.randint(0, 1)); aud('DimTrade', b, 'T_InvalidCharge', r.randint(0, 1))
        aud('Prospect', b, 'P_RECORDS', cnt('Prospect', b))
    T['Audit'] = A

    # ---- DImessages: batch 0..3 validation (24 rows, cumulative counts), PCR, alerts, visibility
    M = []
    ts = [dt.datetime(2026, 11, 1, 10, 0, 0)]
    def msg(b, src, txt, typ, data, t=None):
        ts[0] += dt.timedelta(milliseconds=150)
        M.append(dict(MessageDateAndTime=(t or ts[0]).isoformat(sep=' ', timespec='milliseconds'), BatchID=b, MessageSource=src,
                      MessageText=txt, MessageType=typ, MessageData=None if data is None else str(data)))
    alerts = {}
    for a in A:
        if a['Attribute'] in ('C_DOB_TO', 'C_DOB_TY'): alerts[(a['BatchID'], 'DOB out of range')] = alerts.get((a['BatchID'], 'DOB out of range'), 0) + a['Value']
        if a['Attribute'] == 'C_TIER_INV': alerts[(a['BatchID'], 'Invalid customer tier')] = a['Value']
        if a['Attribute'] == 'T_InvalidCommision': alerts[(a['BatchID'], 'Invalid trade commission')] = a['Value']
        if a['Attribute'] == 'T_InvalidCharge': alerts[(a['BatchID'], 'Invalid trade fee')] = a['Value']
    inact = 0
    ren = 'TaxRates' if bad() else 'TaxRate'
    if bad(): A[:] = [a for a in A if a['DataSet'] != 'Prospect']
    srcs = ['DimAccount', 'DimBroker', 'DimCompany', 'DimCustomer', 'DimDate', 'DimSecurity', 'DimTime', 'DimTrade', 'FactCashBalances',
            'FactHoldings', 'FactMarketHistory', 'FactWatches', 'Financial', 'Industry', 'Prospect', 'StatusType', 'TaxRate', 'TradeType']
    for b in ((0, 1, 2) if bad() else (0, 1, 2, 3)):
        for (ab, txt), v in alerts.items():
            if ab == b:
                for _ in range(max(0, v + (1 if bad() else 0))): msg(b, 'DimCustomer' if 'tier' in txt or 'DOB' in txt else 'DimTrade', txt, 'Alert', None)
        t = ts[0] + dt.timedelta(seconds=1)
        rows = {s: (sum(1 for x in T[s] if x.get('BatchID', 1) <= b) if s in T else (10 if b else 0)) for s in srcs}
        if b == 0 and bad(): rows['DimBroker'] = 1
        if b == 3 and bad(): rows['DimTrade'] -= 5
        if b == 2 and bad(): rows[r.choice(srcs)] -= 100
        n = 0
        for s in srcs:
            if bad() and b == 2 and s == 'Industry': continue
            msg(b, ren if s == 'TaxRate' else s, 'Row count', 'Validation', rows[s], t); n += 1
        for s in ('FactCashBalances', 'FactHoldings', 'FactMarketHistory', 'FactWatches'):
            msg(b, s, 'Row count joined', 'Validation', rows[s] - (1 if bad() else 0), t)
        if b:
            inact += sum(a['Value'] for a in A if a['BatchID'] == b and a['Attribute'] == 'C_INACT')
        msg(b, 'DimCustomer', 'Inactive customers', 'Validation', inact + (1 if bad() else 0), t)
        wr = sum(a['Value'] for a in A if a['BatchID'] is not None and a['BatchID'] <= b and a['Attribute'] == 'WH_RECORDS')
        msg(b, 'FactWatches', 'Inactive watches', 'Validation', (wr - rows['FactWatches'] if b else 0) + (1 if bad() else 0), t)
        if not (bad() and b == 3): msg(b, None, 'Phase Complete Record', 'PCR', None)
        for k in range(2):
            t2 = ts[0] + dt.timedelta(seconds=2)
            for s in ('DimAccount', 'DimTrade', 'FactHoldings'):
                v = rows[s] + k - (3 if bad() else 0)
                msg(b, s, 'Row count', 'Visibility_1', v, t2)
                msg(b, s, 'Row count joined', 'Visibility_1', v - (1 if bad() else 0), t2)
            msg(b, 'DimCustomer', 'Row count', 'Visibility_2', rows['DimCustomer'] + k, t2)
    T['DImessages'] = M
    return T
