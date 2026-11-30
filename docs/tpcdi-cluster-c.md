# Cluster C: DimTrade, FactCashBalances, FactHoldings

**Owner:** ② · **Source:** TPC-DI v1.1.0 specification; the § numbers refer to it.
These are reading notes for the historical load (weeks 6–7) and the incremental batches (weeks 8–9). The measurement rules are in `docs/benchmark-protocol-part2.md`.

## 1. Source files (§2.2.2)
- **Format:** the files are `|`-delimited text, without a header row. An empty field is NULL.
- **Batch2 and Batch3:** each row starts with two extra fields, `CDC_FLAG` and `CDC_DSN`, and the rows are ordered by `CDC_DSN`.

| File | Batches | Fields (after `CDC_FLAG`, `CDC_DSN` in Batch2/3) | Notes |
|---|---|---|---|
| `Trade.txt` (§2.2.2.17) | 1, 2, 3 | T_ID, T_DTS, T_ST_ID, T_TT_ID, T_IS_CASH, T_S_SYMB, T_QTY, T_BID_PRICE, T_CA_ID, T_EXEC_NAME, T_TRADE_PRICE, T_CHRG, T_COMM, T_TAX | `CDC_FLAG` is 'I' or 'U'. Price, fee, commission and tax are NULL except in CMPT (completed) rows. Batch1 is ordered by T_ID. |
| `TradeHistory.txt` (§2.2.2.16) | 1 only | TH_T_ID, TH_DTS, TH_ST_ID | One row per status change of a trade, ordered by TH_T_ID. |
| `CashTransaction.txt` (§2.2.2.3) | 1, 2, 3 | CT_CA_ID, CT_DTS, CT_AMT, CT_NAME | `CDC_FLAG` is always 'I'. |
| `HoldingHistory.txt` (§2.2.2.9) | 1, 2, 3 | HH_H_T_ID, HH_T_ID, HH_BEFORE_QTY, HH_AFTER_QTY | HH_H_T_ID is the trade that opened the holding, HH_T_ID the current trade. `CDC_FLAG` is always 'I'. |
| `BatchDate.txt` (§2.2.2.2) | 1, 2, 3 | BatchDate | Gives SK_DateID of FactCashBalances in Batch2/3. |

**Types (Table 2.2.2):**

| Fields | Spec type | Meaning |
|---|---|---|
| T_ID, TH_T_ID, HH_H_T_ID, HH_T_ID | TRADE_T = NUM(15) | trade ids |
| T_CA_ID, CT_CA_ID | IDENT_T = NUM(11) | account ids |
| T_QTY, HH_*_QTY | S_QTY_T = NUM(6) | quantities |
| prices | S_PRICE_T = SNUM(8,2) | |
| fees, CT_AMT | VALUE_T = SNUM(10,2) | |
| T_DTS, CT_DTS | DATETIME | `YYYY-MM-DD HH:MM:SS` |

**Lookups from other clusters:**
- cluster A: StatusType (ST_ID → ST_NAME), TradeType (TT_ID → TT_NAME), DimDate (DateValue), DimTime (TimeValue) and DimSecurity;
- cluster B: DimAccount.

## 2. Target tables (Clause 3.2)
- **DimTrade** (§3.2.7.1, Table 3.2.10):
  - Columns: TradeID, SK_BrokerID, SK_CreateDateID, SK_CreateTimeID, SK_CloseDateID, SK_CloseTimeID, Status, Type, CashFlag, SK_SecurityID, SK_CompanyID, Quantity, BidPrice, SK_CustomerID, SK_AccountID, ExecutedBy, TradePrice, Fee, Commission, Tax, BatchID.
  - It is not history-tracking: one row per trade, with the create and close date/time, updated in place.
  - There is no surrogate key: TradeID is the key.
- **FactCashBalances** (§3.2.9): SK_CustomerID, SK_AccountID, SK_DateID, Cash (SNUM(15,2)), BatchID.
- **FactHoldings** (§3.2.10):
  - Columns: TradeID, CurrentTradeID, SK_CustomerID, SK_AccountID, SK_SecurityID, SK_CompanyID, SK_DateID, SK_TimeID, CurrentPrice (> 0), CurrentHolding (SNUM(6), may be negative), BatchID.
  - The dependency table of §4.3.3 names the first two columns SK_TradeID and SK_CurrentTradeID. Table 3.2.13 calls them TradeID and CurrentTradeID, with trade ids as values. We follow Table 3.2.13.
- **Columns:** none may be added or removed (§3.4.5). BatchID is the batch that created the row.

## 3. Dependencies (§4.3.3)
- DimTrade needs:
  - DimDate, DimTime, StatusType, TradeType and DimSecurity (cluster A);
  - DimAccount (cluster B).

  The dimension updates of the same batch must be finished first (§4.5.8.2, §4.6.7.2).
- FactCashBalances needs DimAccount and DimDate.
- FactHoldings needs DimTrade of the same batch.
- So cluster C runs last in every phase. Until clusters A and B exist, we develop against a few dummy dimension rows.

## 4. Historical load (Batch1)
### DimTrade (§4.5.8)
- **Source:** one row per trade, from `Trade.txt` joined with `TradeHistory.txt` on T_ID = TH_T_ID. The history rows of a trade are its status changes.
- **Create:** SK_CreateDateID and SK_CreateTimeID come from the TH_DTS of one history row. That is the 'PNDG' row, or the 'SBMT' row when T_TT_ID is 'TMB' or 'TMS'. The time is truncated to the second.
- **Close:** SK_CloseDateID and SK_CloseTimeID come from the TH_DTS of the 'CMPT' or 'CNCL' row. They stay NULL while the trade is open.
- **Copied fields:** TradeID ← T_ID, CashFlag ← T_IS_CASH, Quantity ← T_QTY, BidPrice ← T_BID_PRICE, ExecutedBy ← T_EXEC_NAME, TradePrice ← T_TRADE_PRICE, Fee ← T_CHRG, Commission ← T_COMM, Tax ← T_TAX.
- **Lookups:** Status ← StatusType.ST_NAME for T_ST_ID; Type ← TradeType.TT_NAME for T_TT_ID.
- **Dimension keys, taken at the first time the trade appears** (its earliest TH_DTS):
  - SK_SecurityID and SK_CompanyID come from the DimSecurity row with Symbol = T_S_SYMB that is valid at that time.
  - SK_AccountID, SK_CustomerID and SK_BrokerID come from the DimAccount row with AccountID = T_CA_ID that is valid at that time.
  - A row is valid when EffectiveDate ≤ date < EndDate.
  - These keys do not change when the trade closes later.
- **BatchID** = 1.
- **Alerts** to DImessages, with MessageSource 'DimTrade' and MessageType 'Alert':
  - 'Invalid trade commission' when T_COMM is not NULL and > T_TRADE_PRICE × T_QTY. MessageData is `T_ID = <T_ID>, T_COMM = <T_COMM>`.
  - 'Invalid trade fee' when T_CHRG is not NULL and > T_TRADE_PRICE × T_QTY. MessageData is `T_ID = <T_ID>, T_CHRG = <T_CHRG>`.
- **ClickHouse sketch:** a single `INSERT … SELECT`:
  1. aggregate `TradeHistory` per TH_T_ID, taking the create, close and first times with `minIf(TH_DTS, …)`;
  2. join the result to `Trade` and to the two lookup tables;
  3. find the valid versions of the two history-tracking dimensions with `ASOF JOIN` on (natural key, EffectiveDate ≤ date).

### FactCashBalances (§4.5.9)
- **Rows:** one row per account and day with transactions: the sum of CT_AMT per (CT_CA_ID, date of CT_DTS).
- **Cash:** a running total per account, the previous Cash of the account plus the day's sum (0 before the first row): `sum(day_amount) OVER (PARTITION BY CT_CA_ID ORDER BY day)`.
  - Partition on the natural key, not on SK_AccountID, because the account may get a new surrogate key in between (note of §4.5.9.2).
- **Keys:**
  - SK_CustomerID and SK_AccountID come from the DimAccount row with AccountID = CT_CA_ID that is valid on that day.
  - SK_DateID comes from DimDate, for the date of CT_DTS.
- **BatchID** = 1.

### FactHoldings (§4.5.10)
- **Rows:** one row per `HoldingHistory` row.
- **From DimTrade, where TradeID = HH_T_ID:** SK_CustomerID, SK_AccountID, SK_SecurityID, SK_CompanyID, CurrentPrice ← TradePrice, SK_DateID ← SK_CloseDateID, SK_TimeID ← SK_CloseTimeID.
- **From the file:** TradeID ← HH_H_T_ID, CurrentTradeID ← HH_T_ID, CurrentHolding ← HH_AFTER_QTY.
- **BatchID** = 1.

## 5. Incremental updates (Batch2, Batch3)
### DimTrade (§4.6.7)
- **Source:** `Trade.txt` only. `CDC_FLAG` 'I' is a new trade. 'U' updates the DimTrade row with TradeID = T_ID.
- **New trade:** SK_CreateDateID and SK_CreateTimeID come from T_DTS, and the close keys are NULL.
- **Close:** when T_ST_ID is 'CMPT' or 'CNCL' (in an 'I' or 'U' row), SK_CloseDateID and SK_CloseTimeID come from T_DTS.
- **Copied fields and lookups:** as in the historical load.
- **Dimension keys of a new trade:**
  - SK_SecurityID and SK_CompanyID come from DimSecurity where Symbol = T_S_SYMB and IsCurrent = 1.
  - SK_AccountID, SK_CustomerID and SK_BrokerID come from DimAccount where AccountID = T_CA_ID and IsCurrent = 1.
- **An update keeps:** these keys and SK_CreateDateID/SK_CreateTimeID.
- **BatchID: the batch of the latest change** (decided 29 Nov, see section 9).
  - §4.6.7.2 says BatchID is set "at the time the record is initially created".
  - But the audit test 'DimTrade date check' requires the close date of a BatchID 1 row to lie in Batch1. At SF 10, 429 trades of Batch1 close in Batch2, so they must carry BatchID 2.
  - The same test lets a 'Limit' trade with BatchID 2 or 3 keep a create date back to Batch1. That only happens when the BatchID follows the update.
  - The Databricks implementation (shannon-barrow/databricks-tpc-di, where our copy of the Appendix SQL comes from) also overwrites BatchID on update.
- **Alerts:** as in the historical load.
- **Our approach (decision 2 of the protocol):**
  - DimTrade is a `ReplacingMergeTree ORDER BY TradeID` without a version column, so the last inserted row of a TradeID wins.
  - An update inserts the full new row: the new values from the file, plus the kept columns from the current row, read with FINAL.
  - If a T_ID appears more than once in one batch, first build one row per T_ID in `CDC_DSN` order, then insert.
- **Readers:** everything that reads DimTrade does so with FINAL (`final = 1`). That covers FactHoldings of the same batch and the validation, visibility and audit queries.

### FactCashBalances (§4.6.8)
- **Rows:** a batch is one day, so there is one row per account with transactions in the batch: the sum of CT_AMT per CT_CA_ID.
- **Cash:** the account's last Cash plus the batch's sum (0 if the account has no row yet).
  - The last Cash is the latest FactCashBalances row of the same AccountID. Find it through DimAccount, because the surrogate key may have changed.
- **Keys:**
  - SK_CustomerID and SK_AccountID come from DimAccount where AccountID = CT_CA_ID and IsCurrent = 1.
  - SK_DateID is the DimDate row of the Batch Date (`BatchDate.txt`).
- **BatchID** = 2 or 3.

### FactHoldings (§4.6.9)
- **Rules:** as in the historical load, from `HoldingHistory.txt` and DimTrade (read with FINAL). Rows are only appended, with BatchID 2 or 3.
- **SK_DateID and SK_TimeID:** §4.6.9.2 says they come "from DimTrade", but DimTrade only has the create and close keys. As in §4.5.10.2, we use SK_CloseDateID and SK_CloseTimeID. The audit test "FactHoldings CurrentTradeID" confirms this.

## 6. Checked on the SF 10 data (10 Nov)
We read the DIGen output with ClickHouse `file()` (CSV format, `|` delimiter). Every count below matches DIGen's audit files.

- **Line endings:** the files use CRLF. ClickHouse's CSV format handles this: no `\r` is left in the last field. TSV would keep the `\r`.
- **Every trade has exactly one creating row in TradeHistory:**
  - It is 'PNDG' for limit orders (TLB, TLS) and 'SBMT' for market orders (TMB, TMS). So SK_CreateDateID is always set.
  - Patterns in Batch1: limit orders go PNDG>SBMT>CMPT, PNDG>CNCL, or stay at PNDG (still open). Market orders go SBMT>CMPT or stay at SBMT. There are no Stop Loss (TSL) trades.
  - The last history status always equals T_ST_ID.
- **Batch1 audit counts, reproduced with the rules of section 4:** 76,173 canceled trades, 135 invalid commissions, 111 invalid fees.
- **A T_ID often appears several times in one incremental batch** (660 of the 1,143 trades in Batch2).
  - Patterns per trade in Batch2: `I:PNDG` (431), `U:SBMT > U:CMPT` (380), `I:SBMT > U:CMPT` (278), `U:CNCL` (47), and a few others.
  - Updates only touch open trades (PNDG or SBMT), created in an earlier batch or earlier in the same batch.
  - So collapse the rows of each trade in `CDC_DSN` order before writing DimTrade.
- **Incremental counts:** inserts per batch equal `T_NEW` (712 in Batch2 and in Batch3). There are 47 and 42 canceled trades, and no invalid commission or fee.
- **Quantities:** HH_BEFORE_QTY and HH_AFTER_QTY are never negative (they range from 0 to 10,000). CurrentHolding is SNUM(6) in the DW, so keep it signed (`Int32`).
- **Every HH_T_ID is a completed trade:** in Batch1 it has a 'CMPT' row in TradeHistory, and in Batch2 a CMPT row in the same Trade.txt. So FactHoldings always gets a close date. In an incremental batch, DimTrade must be updated before FactHoldings.
- **CashTransaction:** the 1,203,664 rows of Batch1 form 1,087,041 (account, day) pairs, so the daily sum matters. Each incremental batch covers exactly its Batch Date (Batch2: 2017-07-08).
- **Zero-length dimension versions cannot occur.** The audit requires daily consolidation (§4.4.1.5), so an `ASOF JOIN` on EffectiveDate finds exactly one version.

## 7. What the audit checks (`tpcdi_audit.sql`)
- **DimTrade:**
  - The validation 'Row count' of DimTrade equals the sum of `T_NEW` up to the batch, and `count(distinct TradeID) = count(*)`. Both need FINAL on the ReplacingMergeTree (`final = 1`).
  - Status values: 'Canceled', 'Pending', 'Submitted', 'Active', 'Completed'. Type values: 'Market Buy', 'Market Sell', 'Stop Loss', 'Limit Sell', 'Limit Buy'. The comparison is exact and ClickHouse is case-sensitive, so copy the StatusType and TradeType names as they are.
  - The number of 'Canceled' trades equals `T_CanceledTrades`.
  - Alerts (MessageType 'Alert'): the count of 'Invalid trade commission' equals `T_InvalidCommision`, and the count of 'Invalid trade fee' equals `T_InvalidCharge`.
  - SK_BrokerID, SK_CompanyID, SK_SecurityID, SK_CustomerID and SK_AccountID point to a dimension version valid on the create date (EffectiveDate ≤ create date ≤ EndDate). So every trade needs SK_CreateDateID.
  - Create and close dates fall inside the batch window. Limit orders may have create dates back to the first day of Batch1. SK_CloseDateID ≥ SK_CreateDateID.
  - Three distinct BatchIDs.
- **FactHoldings:**
  - The row count grows by `HH_RECORDS` in every batch: append only, one row per HoldingHistory row.
  - `CurrentTradeID` joins DimTrade with SK_DateID = SK_CloseDateID and SK_TimeID = SK_CloseTimeID.
  - Each dimension version has EffectiveDate ≤ the holding date, and SK_DateID lies inside the batch window.
  - Three distinct BatchIDs.
- **FactCashBalances:**
  - SK_CustomerID and SK_AccountID point to versions valid on the SK_DateID date.
  - SK_DateID lies inside the batch window.
  - Three distinct BatchIDs.

## 8. Historical load: files and test
| File | What it does |
|---|---|
| `part2-tpcdi/ddl/staging_cluster_c.sql` | `stg_Trade`, `stg_TradeHistory`, `stg_CashTransaction`, `stg_HoldingHistory` (one table per source file, with `CDC_FLAG`/`CDC_DSN` for the incremental files) |
| `part2-tpcdi/ddl/cluster_c.sql` | DimTrade (`ReplacingMergeTree`, no version column), FactCashBalances, FactHoldings |
| `part2-tpcdi/etl/staging_cluster_c_historical.sql` | loads the four Batch1 files; parameter `{batch_dir:String}`, e.g. `data/tpcdi/sf10/Batch1` |
| `part2-tpcdi/etl/dimtrade_historical.sql` | DimTrade and its two alerts |
| `part2-tpcdi/etl/factcashbalances_historical.sql` | daily running balance per account |
| `part2-tpcdi/etl/factholdings_historical.sql` | holdings from DimTrade (`FINAL`) |
| `part2-tpcdi/scripts/test_cluster_c.py` | runs all of the above, and the incremental files of section 9, on DIGen data and checks the result |

**Order inside the Historical Load:**
1. the staging load;
2. DimTrade, after cluster A's DimSecurity and cluster B's DimAccount;
3. FactCashBalances;
4. FactHoldings.

**What cluster C reads from the other clusters.** Spec column names, with the type each column must have:
- `DimDate(SK_DateID UInt64, DateValue Date32)`
- `DimTime(SK_TimeID UInt64, TimeValue Time64(3))`: TIME maps to `Time64(3)`
- `StatusType(ST_ID, ST_NAME)` and `TradeType(TT_ID, TT_NAME)`, as `String`
- `DimSecurity(SK_SecurityID, Symbol, SK_CompanyID, EffectiveDate Date32, EndDate Date32)`
- `DimAccount(SK_AccountID, AccountID, SK_BrokerID, SK_CustomerID, EffectiveDate Date32, EndDate Date32)`

  These two dimensions must have contiguous versions, as the audit requires. The `ASOF JOIN` on EffectiveDate then finds the version valid on a date.
- `DImessages`: the spec columns. `MessageDateAndTime` is `DateTime64(3)`.

**Test:** `python3 part2-tpcdi/scripts/test_cluster_c.py --sf 10`, with the ClickHouse container running and DIGen output in `data/tpcdi/sf10/`.
- The test uses a throwaway database. DimDate, DimTime, StatusType and TradeType come from the real files.
- DimSecurity and DimAccount are synthetic history-tracking stand-ins: a quarter of the symbols and a third of the accounts get a second version.
- 19 checks after the Historical Load:
  - the DIGen audit values (T_NEW, T_CanceledTrades, both alert counts, HH_RECORDS);
  - the cluster C tests of `tpcdi_audit.sql`;
  - version validity with an exclusive end date;
  - the running balance across a surrogate-key change.
- On 10 Nov, all 19 checks pass at SF 3 and SF 10 on ClickHouse 26.8.24.9.
- Since 29 Nov the test also runs both incremental batches (section 9). `--batches 1` runs the Historical Load only.

**Still to do:** step timing, once the orchestrator exists.

## 9. Incremental Updates: files and test (29 Nov)
| File | What it does |
|---|---|
| `part2-tpcdi/etl/staging_cluster_c_incremental.sql` | loads `Trade.txt`, `CashTransaction.txt`, `HoldingHistory.txt` of the batch, with CDC_FLAG and CDC_DSN; parameter `{batch_dir:String}`, e.g. `data/tpcdi/sf10/Batch2` |
| `part2-tpcdi/etl/dimtrade_incremental.sql` | DimTrade (new and updated trades) and its two alerts; parameter `{batch:UInt32}` |
| `part2-tpcdi/etl/factcashbalances_incremental.sql` | one balance per account of the batch; parameters `{batch:UInt32}`, `{batch_date:String}` |
| `part2-tpcdi/etl/factholdings_incremental.sql` | appends the holdings of the batch; parameter `{batch:UInt32}` |

The parameter names are the ones of cluster B's `dimaccount_incremental.sql` (`batch`, `batch_date` from `BatchDate.txt`).

**Order inside each Incremental Update:**
1. the staging load (it can run at any time in the phase);
2. DimTrade, after cluster B's DimAccount update of the same batch;
3. FactCashBalances, after the same DimAccount update;
4. FactHoldings, after DimTrade.

**How the rules are implemented:**
- **DimTrade:**
  - The rows of each trade are collapsed into its latest state with `argMax(tuple(...), CDC_DSN)`. The tuple matters: `argMax` skips NULL arguments, and the prices are NULL in open-trade rows.
  - A trade with an 'I' row takes its create date and time from that row, and its keys from the current DimSecurity and DimAccount rows.
  - Any other trade takes them from its current DimTrade row (FINAL, filtered on TradeID, the sorting key).
  - One full new row per trade is inserted, with BatchID = the batch. The ReplacingMergeTree keeps it over the older row.
- **FactCashBalances:** the previous Cash is the latest row (by date) of any surrogate key of the AccountID, searched only for the accounts of the batch. The Batch Date is a CROSS JOIN, so a missing DimDate row inserts nothing (the check fails) instead of writing a 0 key.
- **FactHoldings:** as in the Historical Load, reading only the batch's current trades from DimTrade FINAL.

**Checked on the SF 10 Batch2 and Batch3 files:**
- Every 'U' row is for a trade that exists: open in Batch1 or Batch2, or created earlier in the same file. No trade has a second 'I' row, and type, account, symbol and quantity never change between the rows of a trade.
- At SF 10, 429 trades of Batch1 close in Batch2 and 2 stay open after an update (limit orders PNDG → SBMT). In Batch3, 413 older trades close.
- CashTransaction has 637 and 642 rows for 611 and 621 accounts, all on the Batch Date. So each batch gives 611 and 621 FactCashBalances rows.
- Every HH_T_ID of the batch completes in the batch's own Trade.txt.
- With the real cluster A of main, the 1,923 symbols of the Batch2/3 trades each have exactly one current DimSecurity row, so the IsCurrent lookup cannot duplicate or drop a trade.

**Test:** `python3 part2-tpcdi/scripts/test_cluster_c.py --sf 10` runs HL → IU1 → IU2 and checks after every batch: 70 checks, 51 of them on the incremental batches.
- The stand-in DimSecurity holds the symbols of all three batches: the real one holds every security from the Historical Load on, and does not change later (§4.6.6.1).
- A stand-in for cluster B's DimAccount update gives a third of each batch's accounts a new version on the Batch Date, and a first version to accounts not seen before.
- The checks of an incremental batch:
  - the cumulative T_NEW and T_CanceledTrades, the batch's alert counts and HH_RECORDS;
  - 'DimTrade date check' for every BatchID so far;
  - BatchID b on exactly the trades of the batch, and the latest status of each;
  - the keys: new trades use the current account version, and older updated trades keep the key of an account changed in the same batch;
  - FactCashBalances: one row per account on the Batch Date, the latest Cash equal to the sum of all the account's transactions so far, and balances that continue under a new key;
  - at the end, 'DimTrade batches', 'FactHoldings batches', 'FactCashBalances batches' (3 BatchIDs).
- On 29 Nov, all 70 checks pass at SF 3 and SF 10 on ClickHouse 26.8.24.9.
- Keeping BatchID 1 on updated trades fails 'DimTrade date check' for BatchID 1: 429 trades after Batch2 and 842 after Batch3 (tried on 29 Nov).
- Not tested yet: the real DimAccount update of cluster B, which does not exist yet.
