#!/usr/bin/env python3
"""Run the cluster C loads (Historical Load, then Incremental Updates 1 and 2) on DIGen data and
check them against DIGen's audit values.

The script works in a throwaway database. The dimensions of clusters A and B are replaced by
stand-ins: DimDate, DimTime, StatusType and TradeType come from the real Batch1 files, while
DimSecurity and DimAccount are synthetic history-tracking tables built from the keys of the
trades and cash transactions. A quarter of the symbols and a third of the accounts get a second
version, so the ASOF joins and the running cash balance are tested across a surrogate-key change.
In each incremental batch, a stand-in for cluster B's DimAccount update gives a third of the
batch's accounts a new version on the Batch Date, and a first version to accounts not seen before.

It then runs the cluster C DDL and ETL files, and checks the result after every batch with the
expected values of DIGen's audit files and with the tests of tpcdi_audit.sql that concern cluster C.

Usage, from anywhere:  python3 part2-tpcdi/scripts/test_cluster_c.py [--sf 10] [--batches 3] [--keep]
Needs the ClickHouse container (docker/docker-compose.yml) and DIGen output in data/tpcdi/sf<SF>/.
Standard library only.
"""
import argparse
import csv
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

PART2 = Path(__file__).resolve().parents[1]   # part2-tpcdi/
REPO = PART2.parent

# Stand-ins for the tables of clusters A and B, with the columns cluster C uses.
REFERENCE_FIXTURES = """
CREATE TABLE DimDate (SK_DateID UInt64, DateValue Date32) ENGINE = MergeTree ORDER BY DateValue;
INSERT INTO DimDate SELECT c1, c2 FROM file(concat({batch_dir:String}, '/Date.txt'), 'CSV', 'c1 UInt64, c2 Date32')
SETTINGS format_csv_delimiter = '|', input_format_csv_allow_variable_number_of_columns = 1;
CREATE TABLE DimTime (SK_TimeID UInt64, TimeValue Time64(3)) ENGINE = MergeTree ORDER BY TimeValue;
INSERT INTO DimTime SELECT c1, c2 FROM file(concat({batch_dir:String}, '/Time.txt'), 'CSV', 'c1 UInt64, c2 Time64(3)')
SETTINGS format_csv_delimiter = '|', input_format_csv_allow_variable_number_of_columns = 1;
CREATE TABLE StatusType (ST_ID String, ST_NAME String) ENGINE = MergeTree ORDER BY ST_ID;
INSERT INTO StatusType SELECT * FROM file(concat({batch_dir:String}, '/StatusType.txt'), 'CSV', 'ST_ID String, ST_NAME String')
SETTINGS format_csv_delimiter = '|';
CREATE TABLE TradeType (TT_ID String, TT_NAME String, TT_IS_SELL UInt8, TT_IS_MRKT UInt8) ENGINE = MergeTree ORDER BY TT_ID;
INSERT INTO TradeType SELECT * FROM file(concat({batch_dir:String}, '/TradeType.txt'), 'CSV', 'TT_ID String, TT_NAME String, TT_IS_SELL UInt8, TT_IS_MRKT UInt8')
SETTINGS format_csv_delimiter = '|';
CREATE TABLE DImessages (MessageDateAndTime DateTime64(3), BatchID UInt32, MessageSource Nullable(String),
    MessageText String, MessageType String, MessageData Nullable(String))
ENGINE = MergeTree ORDER BY (BatchID, MessageDateAndTime);
CREATE TABLE test_AllCash (CT_CA_ID UInt64, CT_AMT Decimal(10, 2)) ENGINE = MergeTree ORDER BY CT_CA_ID;
"""

# Synthetic history-tracking dimensions, built once the staging tables are loaded.
SCD2_FIXTURES = """
CREATE TABLE DimSecurity (SK_SecurityID UInt64, Symbol String, SK_CompanyID UInt64, IsCurrent Bool,
    EffectiveDate Date32, EndDate Date32) ENGINE = MergeTree ORDER BY (Symbol, EffectiveDate);
INSERT INTO DimSecurity
WITH s AS (SELECT Symbol, row_number() OVER (ORDER BY Symbol) AS n FROM (
    SELECT T_S_SYMB AS Symbol FROM stg_Trade
    UNION DISTINCT
    SELECT c8 FROM file(concat(replaceOne({batch_dir:String}, 'Batch1', 'Batch'), '{2,3}/Trade.txt'), 'CSV',
        'c1 String, c2 String, c3 String, c4 String, c5 String, c6 String, c7 String, c8 String')
    SETTINGS format_csv_delimiter = '|', input_format_csv_allow_variable_number_of_columns = 1))
SELECT n * 10, Symbol, n, n % 4 != 0, toDate32('1950-01-01'),
    if(n % 4 = 0, toDate32('2015-01-01'), toDate32('9999-12-31')) FROM s
UNION ALL
SELECT n * 10 + 1, Symbol, n, true, toDate32('2015-01-01'), toDate32('9999-12-31') FROM s WHERE n % 4 = 0;
CREATE TABLE DimAccount (SK_AccountID UInt64, AccountID UInt64, SK_BrokerID UInt64, SK_CustomerID UInt64,
    IsCurrent Bool, EffectiveDate Date32, EndDate Date32) ENGINE = MergeTree ORDER BY (AccountID, EffectiveDate);
INSERT INTO DimAccount
WITH a AS (SELECT DISTINCT AccountID FROM (SELECT T_CA_ID AS AccountID FROM stg_Trade UNION ALL SELECT CT_CA_ID FROM stg_CashTransaction))
SELECT AccountID * 10, AccountID, 1 + AccountID % 7, 100000 + AccountID, AccountID % 3 != 0,
    toDate32('1950-01-01'), if(AccountID % 3 = 0, toDate32('2016-01-01'), toDate32('9999-12-31')) FROM a
UNION ALL
SELECT AccountID * 10 + 1, AccountID, 1 + AccountID % 7, 200000 + AccountID, true,
    toDate32('2016-01-01'), toDate32('9999-12-31') FROM a WHERE AccountID % 3 = 0;
"""

# Stand-in for cluster B's DimAccount update of an incremental batch, on the accounts of the batch's
# trades and cash transactions (new version key: AccountID * 10 + batch, from the Batch Date):
# - a third of the known accounts get a new version, the old one ends on the Batch Date;
# - accounts the stand-in has not seen yet get their first version.
DIMACCOUNT_UPDATE = """
CREATE TABLE test_Seen ENGINE = Memory AS
SELECT DISTINCT AccountID FROM (SELECT T_CA_ID AS AccountID FROM stg_Trade UNION ALL SELECT CT_CA_ID FROM stg_CashTransaction);
CREATE TABLE test_Changed ENGINE = Memory AS
SELECT AccountID FROM test_Seen WHERE AccountID IN (SELECT AccountID FROM DimAccount)
    AND cityHash64(AccountID, {batch:UInt32}) % 3 = 0;
ALTER TABLE DimAccount UPDATE IsCurrent = false, EndDate = toDate32({batch_date:String})
WHERE IsCurrent AND AccountID IN (SELECT AccountID FROM test_Changed) SETTINGS mutations_sync = 2;
INSERT INTO DimAccount SELECT AccountID * 10 + {batch:UInt32}, AccountID, 1 + AccountID % 7,
    toUInt64({batch:UInt32}) * 1000000000 + AccountID, true, toDate32({batch_date:String}), toDate32('9999-12-31')
FROM test_Seen WHERE AccountID IN (SELECT AccountID FROM test_Changed) OR AccountID NOT IN (SELECT AccountID FROM DimAccount);
DROP TABLE test_Seen;
DROP TABLE test_Changed;
"""

KEEP_CASH = "INSERT INTO test_AllCash SELECT CT_CA_ID, CT_AMT FROM stg_CashTransaction"

ETL_HISTORICAL = [
    "etl/dimtrade_historical.sql",
    "etl/factcashbalances_historical.sql",
    "etl/factholdings_historical.sql",
]
ETL_INCREMENTAL = [
    "etl/dimtrade_incremental.sql",
    "etl/factcashbalances_incremental.sql",
    "etl/factholdings_incremental.sql",
]

DIMTRADE = "(SELECT * FROM DimTrade FINAL)"


def historical_checks(audit):
    """(name, query returning one value, expected value as text). The quoted names are the
    tests of tpcdi_audit.sql that each check reproduces."""
    t_new = audit[("DimTrade", "1", "T_NEW")]
    hh = audit[("FactHoldings", "1", "HH_RECORDS")]
    return [
        ("DimTrade rows = T_NEW ('DimTrade row count')",
         f"SELECT count() FROM {DIMTRADE}", t_new),
        ("DimTrade TradeID unique ('DimTrade distinct keys')",
         f"SELECT count() - uniqExact(TradeID) FROM {DIMTRADE}", "0"),
        ("canceled trades = T_CanceledTrades ('DimTrade canceled trades')",
         f"SELECT countIf(Status = 'Canceled') FROM {DIMTRADE}", audit[("DimTrade", "1", "T_CanceledTrades")]),
        ("commission alerts = T_InvalidCommision ('DimTrade commission alerts')",
         "SELECT count() FROM DImessages WHERE BatchID = 1 AND MessageType = 'Alert' "
         "AND MessageText = 'Invalid trade commission'", audit[("DimTrade", "1", "T_InvalidCommision")]),
        ("fee alerts = T_InvalidCharge ('DimTrade charge alerts')",
         "SELECT count() FROM DImessages WHERE BatchID = 1 AND MessageType = 'Alert' "
         "AND MessageText = 'Invalid trade fee'", audit[("DimTrade", "1", "T_InvalidCharge")]),
        ("Status values ('DimTrade Status')",
         f"SELECT countIf(Status NOT IN ('Canceled', 'Pending', 'Submitted', 'Active', 'Completed')) FROM {DIMTRADE}", "0"),
        ("Type values ('DimTrade Type')",
         f"SELECT countIf(Type NOT IN ('Market Buy', 'Market Sell', 'Stop Loss', 'Limit Sell', 'Limit Buy')) FROM {DIMTRADE}", "0"),
        ("close keys set exactly for completed and canceled trades",
         f"SELECT countIf((SK_CloseDateID IS NULL) != (Status IN ('Pending', 'Submitted'))) "
         f"+ countIf((SK_CloseTimeID IS NULL) != (SK_CloseDateID IS NULL)) FROM {DIMTRADE}", "0"),
        date_check(audit, 1),
        ("DimAccount version valid on the create date, keys copied from it ('DimTrade SK_AccountID')",
         ACCOUNT_VALID_ON_CREATE, t_new),
        ("DimSecurity version valid on the create date ('DimTrade SK_SecurityID', 'SK_CompanyID')",
         SECURITY_VALID_ON_CREATE, t_new),
        ("some trades use the second version of their account (the ASOF test is not empty)",
         f"SELECT countIf(SK_AccountID % 10 = 1) > 0 FROM {DIMTRADE}", "1"),
        ("FactHoldings rows = HH_RECORDS ('FactHoldings row count')",
         "SELECT count() FROM FactHoldings", hh),
        ("FactHoldings date and time = close of the current trade ('FactHoldings CurrentTradeID')",
         HOLDINGS_CURRENT_TRADE, hh),
        ("FactCashBalances: one row per account and day",
         "SELECT (SELECT count() FROM FactCashBalances) "
         "- (SELECT uniqExact(CT_CA_ID, toDate32(CT_DTS)) FROM stg_CashTransaction)", "0"),
        ("FactCashBalances: Cash of the last day = sum of all the account's transactions",
         LAST_CASH, "0"),
        ("FactCashBalances: DimAccount version valid on the day ('FactCashBalances SK_AccountID')",
         CASH_VALID_ON_DAY, "0"),
        ("some balances continue across a surrogate-key change of their account",
         "SELECT count() > 0 FROM (SELECT a.AccountID FROM FactCashBalances AS f "
         "INNER JOIN DimAccount AS a ON a.SK_AccountID = f.SK_AccountID GROUP BY a.AccountID "
         "HAVING uniqExact(f.SK_AccountID) = 2)", "1"),
        ("BatchID = 1 everywhere",
         f"SELECT (SELECT countIf(BatchID != 1) FROM {DIMTRADE}) + (SELECT countIf(BatchID != 1) FROM FactHoldings) "
         "+ (SELECT countIf(BatchID != 1) FROM FactCashBalances)", "0"),
    ]


# Checks shared by all batches. Validity uses an exclusive end date, stricter than the audit's <=.
ACCOUNT_VALID_ON_CREATE = (
    f"SELECT count() FROM {DIMTRADE} AS t INNER JOIN DimDate AS d ON d.SK_DateID = t.SK_CreateDateID "
    "INNER JOIN DimAccount AS a ON a.SK_AccountID = t.SK_AccountID "
    "WHERE a.EffectiveDate <= d.DateValue AND d.DateValue < a.EndDate "
    "AND t.SK_CustomerID = a.SK_CustomerID AND t.SK_BrokerID = a.SK_BrokerID")
SECURITY_VALID_ON_CREATE = (
    f"SELECT count() FROM {DIMTRADE} AS t INNER JOIN DimDate AS d ON d.SK_DateID = t.SK_CreateDateID "
    "INNER JOIN DimSecurity AS s ON s.SK_SecurityID = t.SK_SecurityID "
    "WHERE s.EffectiveDate <= d.DateValue AND d.DateValue < s.EndDate AND t.SK_CompanyID = s.SK_CompanyID")
HOLDINGS_CURRENT_TRADE = (
    f"SELECT count() FROM FactHoldings AS f INNER JOIN {DIMTRADE} AS t ON f.CurrentTradeID = t.TradeID "
    "AND f.SK_DateID = t.SK_CloseDateID AND f.SK_TimeID = t.SK_CloseTimeID")
LAST_CASH = (
    # FULL JOIN with join_use_nulls: an account missing on one side has a NULL AccountID there
    # (0 is a real AccountID, so the default value cannot mark a missing side).
    "SELECT countIf(x.AccountID IS NULL OR y.AccountID IS NULL OR x.last_cash != y.total) FROM "
    "(SELECT a.AccountID AS AccountID, argMax(f.Cash, d.DateValue) AS last_cash FROM FactCashBalances AS f "
    "INNER JOIN DimAccount AS a ON a.SK_AccountID = f.SK_AccountID INNER JOIN DimDate AS d ON d.SK_DateID = f.SK_DateID "
    "GROUP BY a.AccountID) AS x "
    "FULL JOIN (SELECT CT_CA_ID AS AccountID, sum(CT_AMT) AS total FROM test_AllCash GROUP BY CT_CA_ID) AS y "
    "ON x.AccountID = y.AccountID SETTINGS join_use_nulls = 1")
CASH_VALID_ON_DAY = (
    "SELECT count() FROM FactCashBalances AS f INNER JOIN DimDate AS d ON d.SK_DateID = f.SK_DateID "
    "INNER JOIN DimAccount AS a ON a.SK_AccountID = f.SK_AccountID "
    "WHERE NOT (a.EffectiveDate <= d.DateValue AND d.DateValue < a.EndDate) OR f.SK_CustomerID != a.SK_CustomerID")


def date_check(audit, batch):
    """'DimTrade date check' of tpcdi_audit.sql for one BatchID: an open trade was created inside
    the batch window (a limit order back to Batch1's first day), a closed trade closed inside it."""
    first, last, first1 = (audit[("Batch", str(batch), "FirstDay")], audit[("Batch", str(batch), "LastDay")],
                           audit[("Batch", "1", "FirstDay")])
    return (f"trades with BatchID {batch} inside the batch window ('DimTrade date check')",
            f"SELECT count() FROM {DIMTRADE} AS w INNER JOIN DimDate AS cd ON cd.SK_DateID = w.SK_CreateDateID "
            "LEFT JOIN DimDate AS xd ON xd.SK_DateID = w.SK_CloseDateID "
            f"WHERE w.BatchID = {batch} AND ("
            f"(w.SK_CloseDateID IS NULL AND (cd.DateValue > '{last}' "
            f"OR cd.DateValue < if(w.Type LIKE 'Limit%', toDate32('{first1}'), toDate32('{first}')))) "
            f"OR (w.SK_CloseDateID IS NOT NULL AND (xd.DateValue > '{last}' OR xd.DateValue < '{first}' "
            "OR w.SK_CloseDateID < w.SK_CreateDateID))) SETTINGS join_use_nulls = 1", "0")


def incremental_checks(audit, b, batch_date):
    """Checks after Incremental Update b (BatchID b = 2 or 3)."""
    total = lambda attribute: str(sum(int(audit[("DimTrade", str(i), attribute)]) for i in range(1, b + 1)))
    hh_total = str(sum(int(audit[("FactHoldings", str(i), "HH_RECORDS")]) for i in range(1, b + 1)))
    first, last = audit[("Batch", str(b), "FirstDay")], audit[("Batch", str(b), "LastDay")]
    return [
        (f"DimTrade rows = T_NEW of Batch1..{b} ('DimTrade row count')",
         f"SELECT count() FROM {DIMTRADE}", total("T_NEW")),
        ("DimTrade TradeID unique ('DimTrade distinct keys')",
         f"SELECT count() - uniqExact(TradeID) FROM {DIMTRADE}", "0"),
        ("canceled trades = T_CanceledTrades so far ('DimTrade canceled trades')",
         f"SELECT countIf(Status = 'Canceled') FROM {DIMTRADE}", total("T_CanceledTrades")),
        (f"commission alerts of batch {b} = T_InvalidCommision ('DimTrade commission alerts')",
         f"SELECT count() FROM DImessages WHERE BatchID = {b} AND MessageType = 'Alert' "
         "AND MessageText = 'Invalid trade commission'", audit[("DimTrade", str(b), "T_InvalidCommision")]),
        (f"fee alerts of batch {b} = T_InvalidCharge ('DimTrade charge alerts')",
         f"SELECT count() FROM DImessages WHERE BatchID = {b} AND MessageType = 'Alert' "
         "AND MessageText = 'Invalid trade fee'", audit[("DimTrade", str(b), "T_InvalidCharge")]),
        (f"BatchID {b} on exactly the trades of the batch's Trade.txt",
         f"SELECT (SELECT countIf(BatchID = {b}) FROM {DIMTRADE}) - (SELECT uniqExact(T_ID) FROM stg_Trade)", "0"),
        (f"each trade has the latest status of the batch",
         f"SELECT count() FROM {DIMTRADE} AS t INNER JOIN (SELECT T_ID, argMax(T_ST_ID, CDC_DSN) AS st "
         "FROM stg_Trade GROUP BY T_ID) AS s ON s.T_ID = t.TradeID INNER JOIN StatusType AS x ON x.ST_ID = s.st "
         "WHERE t.Status != x.ST_NAME", "0"),
        ("close keys set exactly for completed and canceled trades",
         f"SELECT countIf((SK_CloseDateID IS NULL) != (Status IN ('Pending', 'Submitted'))) "
         f"+ countIf((SK_CloseTimeID IS NULL) != (SK_CloseDateID IS NULL)) FROM {DIMTRADE}", "0"),
        *[date_check(audit, x) for x in range(1, b + 1)],
        (f"older trades closed in batch {b} carry BatchID {b} (what 'DimTrade date check' needs)",
         f"SELECT count() > 0 FROM {DIMTRADE} AS t INNER JOIN DimDate AS d ON d.SK_DateID = t.SK_CreateDateID "
         f"WHERE t.BatchID = {b} AND d.DateValue < '{first}' AND t.SK_CloseDateID IS NOT NULL", "1"),
        ("DimAccount version valid on the create date, keys copied from it ('DimTrade SK_AccountID')",
         ACCOUNT_VALID_ON_CREATE, total("T_NEW")),
        ("DimSecurity version valid on the create date ('DimTrade SK_SecurityID', 'SK_CompanyID')",
         SECURITY_VALID_ON_CREATE, total("T_NEW")),
        (f"some new trades use an account version created in batch {b} (IsCurrent lookup)",
         f"SELECT countIf(BatchID = {b} AND SK_AccountID % 10 = {b}) > 0 FROM {DIMTRADE}", "1"),
        (f"some older trades updated in batch {b} keep the key of an account changed in batch {b}",
         f"SELECT count() > 0 FROM {DIMTRADE} AS t INNER JOIN DimAccount AS a ON a.SK_AccountID = t.SK_AccountID "
         f"WHERE t.BatchID = {b} AND a.EndDate = '{batch_date}'", "1"),
        (f"FactHoldings rows of batch {b} = HH_RECORDS ('FactHoldings row count')",
         f"SELECT countIf(BatchID = {b}) FROM FactHoldings", audit[("FactHoldings", str(b), "HH_RECORDS")]),
        ("FactHoldings date and time = close of the current trade ('FactHoldings CurrentTradeID')",
         HOLDINGS_CURRENT_TRADE, hh_total),
        (f"FactHoldings dates of batch {b} inside the batch window ('FactHoldings SK_DateID')",
         f"SELECT count() FROM FactHoldings AS f INNER JOIN DimDate AS d ON d.SK_DateID = f.SK_DateID "
         f"WHERE f.BatchID = {b} AND (d.DateValue < '{first}' OR d.DateValue > '{last}')", "0"),
        ("FactHoldings dimension versions start before the holding date ('FactHoldings SK_AccountID', ...)",
         "SELECT count() FROM FactHoldings AS f INNER JOIN DimDate AS d ON d.SK_DateID = f.SK_DateID "
         "INNER JOIN DimAccount AS a ON a.SK_AccountID = f.SK_AccountID "
         "INNER JOIN DimSecurity AS s ON s.SK_SecurityID = f.SK_SecurityID "
         "WHERE a.EffectiveDate > d.DateValue OR s.EffectiveDate > d.DateValue", "0"),
        (f"FactCashBalances: one row per account of batch {b}",
         f"SELECT (SELECT countIf(BatchID = {b}) FROM FactCashBalances) "
         "- (SELECT uniqExact(CT_CA_ID) FROM stg_CashTransaction)", "0"),
        (f"FactCashBalances: rows of batch {b} on the Batch Date ('FactCashBalances SK_DateID')",
         f"SELECT count() FROM FactCashBalances AS f INNER JOIN DimDate AS d ON d.SK_DateID = f.SK_DateID "
         f"WHERE f.BatchID = {b} AND d.DateValue != '{batch_date}'", "0"),
        (f"FactCashBalances: latest Cash = sum of all the account's transactions of Batch1..{b}",
         LAST_CASH, "0"),
        ("FactCashBalances: DimAccount version valid on the day ('FactCashBalances SK_AccountID')",
         CASH_VALID_ON_DAY, "0"),
        (f"some balances of batch {b} continue under the account's new key of batch {b}",
         f"SELECT count() > 0 FROM FactCashBalances AS f INNER JOIN DimAccount AS a ON a.SK_AccountID = f.SK_AccountID "
         f"WHERE f.BatchID = {b} AND a.EffectiveDate = '{batch_date}' AND a.AccountID IN "
         "(SELECT a2.AccountID FROM FactCashBalances AS f2 INNER JOIN DimAccount AS a2 ON a2.SK_AccountID = f2.SK_AccountID "
         f"WHERE f2.BatchID < {b})", "1"),
    ]


FINAL_CHECKS = [
    ("three BatchIDs in DimTrade, FactHoldings, FactCashBalances ('... batches')",
     f"SELECT (SELECT uniqExact(BatchID) = 3 AND max(BatchID) = 3 FROM {DIMTRADE}) "
     "AND (SELECT uniqExact(BatchID) = 3 AND max(BatchID) = 3 FROM FactHoldings) "
     "AND (SELECT uniqExact(BatchID) = 3 AND max(BatchID) = 3 FROM FactCashBalances)", "1"),
    ("Status and Type values ('DimTrade Status', 'DimTrade Type')",
     f"SELECT countIf(Status NOT IN ('Canceled', 'Pending', 'Submitted', 'Active', 'Completed') "
     f"OR Type NOT IN ('Market Buy', 'Market Sell', 'Stop Loss', 'Limit Sell', 'Limit Buy')) FROM {DIMTRADE}", "0"),
]


class ClickHouse:
    def __init__(self, url, user, password):
        self.url = url.rstrip("/")
        self.headers = {"X-ClickHouse-User": user, "X-ClickHouse-Key": password}

    def query(self, sql, database=None, params=None):
        args = {"database": database} if database else {}
        args.update({"param_" + name: str(value) for name, value in (params or {}).items()})
        request = urllib.request.Request(self.url + "/?" + urllib.parse.urlencode(args),
                                         data=sql.encode(), headers=self.headers)
        try:
            with urllib.request.urlopen(request, timeout=3600) as response:
                return response.read().decode().strip()
        except urllib.error.HTTPError as error:
            message = error.read().decode().strip()
            raise RuntimeError(f"{message}\n--- in query:\n{sql[:1500]}") from None


def statements(text):
    """Split SQL on ';'. Full-line '--' comments are dropped; no literal may contain ';'."""
    kept = [line for line in text.splitlines() if not line.lstrip().startswith("--")]
    return [part.strip() for part in "\n".join(kept).split(";") if part.strip()]


def audit_values(sf_dir):
    """{(DataSet, BatchID, Attribute): Value} from all of DIGen's *_audit.csv files. The 'Batch'
    rows (FirstDay, LastDay) carry their value in the Date column."""
    values = {}
    for path in sorted(sf_dir.glob("Batch*_audit.csv")) + sorted(sf_dir.glob("Batch*/*_audit.csv")):
        with path.open(newline="") as handle:
            rows = csv.reader(handle)
            header = [name.strip() for name in next(rows)]
            for row in rows:
                record = dict(zip(header, (cell.strip() for cell in row)))
                values[(record["DataSet"], record["BatchID"], record["Attribute"])] = record["Value"] or record["Date"]
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sf", type=int, default=10)
    parser.add_argument("--batches", type=int, choices=(1, 2, 3), default=3,
                        help="1 = Historical Load only, 3 = also both Incremental Updates (default)")
    parser.add_argument("--url", default="http://localhost:8123")
    parser.add_argument("--user", default="default")
    parser.add_argument("--password", default="infoh419")
    parser.add_argument("--keep", action="store_true", help="keep the test database")
    args = parser.parse_args()

    sf_dir = REPO / "data" / "tpcdi" / f"sf{args.sf}"
    if not (sf_dir / "digen_report.txt").is_file():
        raise SystemExit(f"No DIGen output in {sf_dir}: generate SF {args.sf} first.")
    audit = audit_values(sf_dir)

    def params(batch):
        """Query parameters of a phase. batch_dir is relative to ClickHouse's user_files."""
        return {"batch_dir": f"data/tpcdi/sf{args.sf}/Batch{batch}", "batch": batch,
                "batch_date": (sf_dir / f"Batch{batch}" / "BatchDate.txt").read_text().strip()}

    ch = ClickHouse(args.url, args.user, args.password)
    print("ClickHouse", ch.query("SELECT version()"), "| SF", args.sf)
    db = "tpcdi_clusterc_test_" + uuid.uuid4().hex[:8]
    ch.query(f"CREATE DATABASE {db} ENGINE = Atomic")
    print("Test database:", db)

    def run(label, text, batch):
        start = time.perf_counter()
        for sql in statements(text):
            ch.query(sql, db, params(batch))
        print(f"  {label:45s} {time.perf_counter() - start:7.2f} s")

    failures = 0

    def check(title, items):
        nonlocal failures
        print(title)
        for name, sql, expected in items:
            actual = ch.query(sql, db)
            ok = actual == expected
            failures += not ok
            print(f"{'PASS' if ok else 'FAIL'}  {name}: {actual}" + ("" if ok else f" (expected {expected})"))

    passed = False
    try:
        print("Historical Load (Batch1)")
        run("DDL: staging + cluster C", (PART2 / "ddl/staging_cluster_c.sql").read_text()
            + ";\n" + (PART2 / "ddl/cluster_c.sql").read_text(), 1)
        run("fixtures: DimDate, DimTime, StatusType...", REFERENCE_FIXTURES, 1)
        run("etl/staging_cluster_c_historical.sql", (PART2 / "etl/staging_cluster_c_historical.sql").read_text(), 1)
        run("fixtures: DimSecurity, DimAccount (SCD2)", SCD2_FIXTURES + ";\n" + KEEP_CASH, 1)
        for step in ETL_HISTORICAL:
            run(step, (PART2 / step).read_text(), 1)
        check("Checks after the Historical Load", historical_checks(audit))

        for b in range(2, args.batches + 1):
            print(f"Incremental Update {b - 1} (Batch{b}, {params(b)['batch_date']})")
            run("etl/staging_cluster_c_incremental.sql", (PART2 / "etl/staging_cluster_c_incremental.sql").read_text(), b)
            run("fixture: DimAccount update of the batch", DIMACCOUNT_UPDATE + ";\n" + KEEP_CASH, b)
            for step in ETL_INCREMENTAL:
                run(step, (PART2 / step).read_text(), b)
            check(f"Checks after Incremental Update {b - 1}", incremental_checks(audit, b, params(b)["batch_date"]))
        if args.batches == 3:
            check("Checks at the end", FINAL_CHECKS)
        print("Durations above are development timings, not measurements (see the protocol, 1.1).")

        if failures:
            raise SystemExit(f"{failures} check(s) failed; database {db} kept for inspection.")
        print(f"SUCCESS: cluster C, {'Historical Load' if args.batches == 1 else f'Historical Load + {args.batches - 1} Incremental Updates'}")
        passed = True
    finally:
        if passed and not args.keep:
            ch.query(f"DROP DATABASE {db} SYNC")
            print("Test database removed.")
        elif not passed:
            print("Test database kept:", db)


if __name__ == "__main__":
    main()
