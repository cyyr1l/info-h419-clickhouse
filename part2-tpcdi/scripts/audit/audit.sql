-- TPC-DI Appendix A (v1.1.0): automated audit query, ported to ClickHouse 26.8.
-- One SELECT that returns (Test, Batch, Result, Description), like the original. Every row should say 'OK'.
-- upto = the last batch loaded (and validated): 1 after the historical load, 2 after IU1, 3 after IU2.
-- With upto = 3 it is exactly the original audit, which the spec runs once, at the end.
--   clickhouse client --password infoh419 -d tpcdi_sf10 --param_upto=3 --multiquery < part2-tpcdi/scripts/audit/audit.sql
--
-- Same 130 tests as the original, in the same order and with the same names and messages.
-- Changes from the original:
--   * "FROM DUMMY TABLE" removed, UNION -> UNION ALL (every row has a different Test/Batch).
--   * Correlated subqueries are rewritten as joins. The tests that loop over the batches
--     ("select distinct BatchID ... from Audit a") join the batches CTE with per-batch values:
--     audit_b (one column per Audit attribute, NULL when the attribute is missing, like the original
--     scalar subquery) and msg_b (one column per Validation message). Per-batch row counts are
--     wrapped in coalesce(..., 0), because with join_use_nulls a batch without rows gives NULL.
--   * Lookups like (select DateValue from DimDate where SK_DateID = x) become a join with DimDate.
--   * Non-equality conditions of an INNER JOIN are moved to WHERE (same result for an INNER JOIN).
--   * Cumulative values (sum(Value) ... where BatchID <= a.BatchID) use a CROSS JOIN of the batches
--     with Audit, which is small (1,402 rows at SF 10).
--   * MessageData is a string: compared as toInt64OrNull(MessageData).
--   * count(distinct x) -> uniqExact(x), year/month/day -> toYear/toMonth/toDayOfMonth,
--     Date - 1 day -> Date - 1, string concatenation with concat (|| also works).
--   * Join keys of different integer types are cast (DimCustomer.NetWorth Int64, Prospect.NetWorth UInt64).
--   * Kept as in the original, even where it looks odd: 'DimCompany row count' uses <=,
--     'DimAccount row count' for Batch1 uses a strict >, 'DimAccount inactive customers' can never fail.
--   * Parameter upto (not in the original, which always uses 3): the per-batch tests only look at batches <= upto,
--     the 'batches' tests expect upto batches (upto + 1 in DImessages, with batch 0), and the DimTrade totals only
--     add the Audit values of batches <= upto.
--   * SETTINGS final = 1 (DimTrade is a ReplacingMergeTree), join_use_nulls = 1 (missing values are NULL
--     and give 'Mismatch', like in the original).

WITH
    batches AS (SELECT DISTINCT assumeNotNull(BatchID) AS BatchID FROM Audit WHERE BatchID IN (1, 2, 3) AND BatchID <= {upto:UInt32}),
    audit_b AS (
        SELECT assumeNotNull(BatchID) AS BatchID,
            anyIf(Date,  DataSet = 'Batch'             AND Attribute = 'FirstDay')     AS FirstDay,
            anyIf(Date,  DataSet = 'Batch'             AND Attribute = 'LastDay')      AS LastDay,
            anyIf(Value, DataSet = 'DimCustomer'       AND Attribute = 'C_NEW')        AS C_NEW,
            anyIf(Value, DataSet = 'DimCustomer'       AND Attribute = 'C_INACT')      AS C_INACT,
            anyIf(Value, DataSet = 'DimCustomer'       AND Attribute = 'C_UPDCUST')    AS C_UPDCUST,
            anyIf(Value, DataSet = 'DimCustomer'       AND Attribute = 'C_ID_HIST')    AS C_ID_HIST,
            anyIf(Value, DataSet = 'DimCustomer'       AND Attribute = 'C_DOB_TO')     AS C_DOB_TO,
            anyIf(Value, DataSet = 'DimCustomer'       AND Attribute = 'C_DOB_TY')     AS C_DOB_TY,
            anyIf(Value, DataSet = 'DimCustomer'       AND Attribute = 'C_TIER_INV')   AS C_TIER_INV,
            anyIf(Value, DataSet = 'DimAccount'        AND Attribute = 'CA_ADDACCT')   AS CA_ADDACCT,
            anyIf(Value, DataSet = 'DimAccount'        AND Attribute = 'CA_CLOSEACCT') AS CA_CLOSEACCT,
            anyIf(Value, DataSet = 'DimAccount'        AND Attribute = 'CA_UPDACCT')   AS CA_UPDACCT,
            anyIf(Value, DataSet = 'DimAccount'        AND Attribute = 'CA_ID_HIST')   AS CA_ID_HIST,
            anyIf(Value, DataSet = 'FactWatches'       AND Attribute = 'WH_ACTIVE')    AS WH_ACTIVE,
            anyIf(Value, DataSet = 'FactMarketHistory' AND Attribute = 'DM_RECORDS')   AS DM_RECORDS,
            anyIf(Value, DataSet = 'FactHoldings'      AND Attribute = 'HH_RECORDS')   AS HH_RECORDS
        FROM Audit WHERE BatchID IS NOT NULL GROUP BY BatchID),
    audit_cum AS (   -- sum(Value) over all batches <= the current one
        SELECT b.BatchID AS BatchID, a.DataSet AS DataSet, a.Attribute AS Attribute, sum(a.Value) AS Value
        FROM batches b CROSS JOIN Audit a
        WHERE a.BatchID <= b.BatchID
        GROUP BY b.BatchID, a.DataSet, a.Attribute),
    msg_b AS (
        SELECT BatchID,
            anyIf(Data, MessageSource = 'DimCompany'        AND MessageText = 'Row count')          AS DimCompany_rows,
            anyIf(Data, MessageSource = 'DimSecurity'       AND MessageText = 'Row count')          AS DimSecurity_rows,
            anyIf(Data, MessageSource = 'DimCustomer'       AND MessageText = 'Inactive customers') AS DimCustomer_inactive,
            anyIf(Data, MessageSource = 'DimTrade'          AND MessageText = 'Row count')          AS DimTrade_rows,
            anyIf(Data, MessageSource = 'FactWatches'       AND MessageText = 'Row count')          AS FactWatches_rows,
            anyIf(Data, MessageSource = 'FactWatches'       AND MessageText = 'Inactive watches')   AS FactWatches_inactive,
            anyIf(Data, MessageSource = 'FactMarketHistory' AND MessageText = 'Row count')          AS FactMarketHistory_rows,
            anyIf(Data, MessageSource = 'FactHoldings'      AND MessageText = 'Row count')          AS FactHoldings_rows
        FROM (SELECT BatchID, MessageSource, MessageText, toInt64OrNull(MessageData) AS Data
              FROM DImessages WHERE MessageType = 'Validation')
        GROUP BY BatchID),
    batch1 AS (SELECT FirstDay, LastDay FROM audit_b WHERE BatchID = 1)

SELECT Test, Batch, Result, Description FROM (

--
-- Checks against the Audit table.
--
SELECT 'Audit table batches' AS Test, CAST(NULL, 'Nullable(UInt32)') AS Batch, if(
    (SELECT uniqExact(BatchID) FROM Audit) = 3 AND (SELECT max(BatchID) FROM Audit) = 3,
    'OK', 'Not 3 batches') AS Result, 'There must be audit data for 3 batches' AS Description

UNION ALL SELECT 'Audit table sources', NULL, if(
    (SELECT uniqExact(DataSet) FROM Audit WHERE DataSet IN ('Batch', 'DimAccount', 'DimBroker', 'DimCompany', 'DimCustomer',
        'DimSecurity', 'DimTrade', 'FactHoldings', 'FactMarketHistory', 'FactWatches', 'Financial', 'Generator', 'Prospect')) = 13,
    'OK', 'Mismatch'), 'There must be audit data for all data sets'

--
-- Checks against the DImessages table.
--
UNION ALL SELECT 'DImessages validation reports', b.BatchID,
    if(coalesce(v.n, 0) = 24, 'OK', 'Validation checks not fully reported'),
    'Every batch must have a full set of validation reports'
FROM (SELECT DISTINCT BatchID FROM DImessages) b
LEFT JOIN (SELECT BatchID, count() AS n FROM DImessages WHERE MessageType = 'Validation' GROUP BY BatchID) v ON v.BatchID = b.BatchID

UNION ALL SELECT 'DImessages batches', NULL, if(
    (SELECT uniqExact(BatchID) FROM DImessages) = {upto:UInt32} + 1 AND (SELECT max(BatchID) FROM DImessages) = {upto:UInt32},
    'OK', 'Not 3 batches plus batch 0'), 'Must have 3 distinct batches reported in DImessages'

UNION ALL SELECT 'DImessages Phase complete records', NULL, if(
    (SELECT uniqExact(BatchID) FROM DImessages WHERE MessageType = 'PCR') = {upto:UInt32} + 1 AND (SELECT max(BatchID) FROM DImessages WHERE MessageType = 'PCR') = {upto:UInt32},
    'OK', 'Not 4 Phase Complete Records'), 'Must have 4 Phase Complete records'

UNION ALL SELECT 'DImessages sources', NULL, if(
    (SELECT uniqExact(MessageSource) FROM DImessages WHERE MessageType = 'Validation' AND MessageSource IN
        ('DimAccount', 'DimBroker', 'DimCustomer', 'DimDate', 'DimSecurity', 'DimTime', 'DimTrade', 'FactCashBalances', 'FactHoldings',
         'FactMarketHistory', 'FactWatches', 'Financial', 'Industry', 'Prospect', 'StatusType', 'TaxRate', 'TradeType')) = 17,
    'OK', 'Mismatch'), 'Messages must be present for all tables/transforms'

UNION ALL SELECT 'DImessages initial condition', NULL, if(
    (SELECT count() FROM DImessages WHERE BatchID = 0 AND MessageType = 'Validation' AND MessageData <> '0') = 0,
    'OK', 'Non-empty table in before Batch1'), 'All DW tables must be empty before Batch1'

--
-- Checks against the DimBroker table.
--
UNION ALL SELECT 'DimBroker row count', NULL, if(
    (SELECT count() FROM DimBroker) = (SELECT Value FROM Audit WHERE DataSet = 'DimBroker' AND Attribute = 'HR_BROKERS'),
    'OK', 'Mismatch'), 'Actual row count matches Audit table'

UNION ALL SELECT 'DimBroker distinct keys', NULL, if(
    (SELECT uniqExact(SK_BrokerID) FROM DimBroker) = (SELECT Value FROM Audit WHERE DataSet = 'DimBroker' AND Attribute = 'HR_BROKERS'),
    'OK', 'Not unique'), 'All SKs are distinct'

UNION ALL SELECT 'DimBroker BatchID', 1, if(
    (SELECT count() FROM DimBroker WHERE BatchID <> 1) = 0,
    'OK', 'Not batch 1'), 'All rows report BatchID = 1'

UNION ALL SELECT 'DimBroker IsCurrent', NULL, if(
    (SELECT count() FROM DimBroker WHERE NOT IsCurrent) = 0,
    'OK', 'Not current'), 'All rows have IsCurrent = 1'

UNION ALL SELECT 'DimBroker EffectiveDate', NULL, if(
    (SELECT count() FROM DimBroker WHERE EffectiveDate <> toDate32('1950-01-01')) = 0,
    'OK', 'Wrong date'), 'All rows have Batch1 BatchDate as EffectiveDate'

UNION ALL SELECT 'DimBroker EndDate', NULL, if(
    (SELECT count() FROM DimBroker WHERE EndDate <> toDate32('9999-12-31')) = 0,
    'OK', 'Wrong date'), 'All rows have end of time as EndDate'

--
-- Checks against the DimAccount table.
--
UNION ALL SELECT 'DimAccount row count', 1, if(
    (SELECT count() FROM DimAccount WHERE BatchID = 1) >
    (SELECT C_NEW + CA_ADDACCT + CA_CLOSEACCT + CA_UPDACCT + C_UPDCUST + C_INACT - C_ID_HIST - CA_ID_HIST FROM audit_b WHERE BatchID = 1),
    'OK', 'Too few rows'), 'Actual row count matches or exceeds Audit table minimum'

UNION ALL SELECT 'DimAccount row count', b.BatchID,
    if(coalesce(c.n, 0) >= a.CA_ADDACCT + a.CA_CLOSEACCT + a.CA_UPDACCT - a.CA_ID_HIST, 'OK', 'Too few rows'),
    'Actual row count matches or exceeds Audit table minimum'
FROM batches b
LEFT JOIN audit_b a ON a.BatchID = b.BatchID
LEFT JOIN (SELECT BatchID, count() AS n FROM DimAccount GROUP BY BatchID) c ON c.BatchID = b.BatchID
WHERE b.BatchID IN (2, 3)

UNION ALL SELECT 'DimAccount distinct keys', NULL, if(
    (SELECT uniqExact(SK_AccountID) FROM DimAccount) = (SELECT count() FROM DimAccount),
    'OK', 'Not unique'), 'All SKs are distinct'

UNION ALL SELECT 'DimAccount EndDate', NULL, if(
    (SELECT count() FROM DimAccount) =
    (SELECT count() FROM DimAccount a JOIN DimAccount b ON a.AccountID = b.AccountID AND a.EndDate = b.EffectiveDate) +
    (SELECT count() FROM DimAccount WHERE EndDate = toDate32('9999-12-31')),
    'OK', 'Dates not aligned'), 'EndDate of one record matches EffectiveDate of another, or the end of time'

UNION ALL SELECT 'DimAccount Overlap', NULL, if(
    (SELECT count() FROM DimAccount a JOIN DimAccount b ON a.AccountID = b.AccountID
     WHERE a.SK_AccountID <> b.SK_AccountID AND a.EffectiveDate >= b.EffectiveDate AND a.EffectiveDate < b.EndDate) = 0,
    'OK', 'Dates overlap'), 'Date ranges do not overlap for a given Account'

UNION ALL SELECT 'DimAccount End of Time', NULL, if(
    (SELECT uniqExact(AccountID) FROM DimAccount) = (SELECT count() FROM DimAccount WHERE EndDate = toDate32('9999-12-31')),
    'OK', 'End of tome not reached'), 'Every Account has one record with a date range reaching the end of time'

UNION ALL SELECT 'DimAccount consolidation', NULL, if(
    (SELECT count() FROM DimAccount WHERE EffectiveDate = EndDate) = 0,
    'OK', 'Not consolidated'), 'No records become effective and end on the same day'

UNION ALL SELECT 'DimAccount batches', NULL, if(
    (SELECT uniqExact(BatchID) FROM DimAccount) = {upto:UInt32} AND (SELECT max(BatchID) FROM DimAccount) = {upto:UInt32},
    'OK', 'Mismatch'), 'BatchID values must match Audit table'

UNION ALL SELECT 'DimAccount EffectiveDate', b.BatchID,
    if(coalesce(c.n, 0) = 0, 'OK', 'Data out of range - see ticket #71'),
    'All records from a batch have an EffectiveDate in the batch time window'
FROM batches b
LEFT JOIN (SELECT t.BatchID AS BatchID, count() AS n FROM DimAccount t JOIN audit_b a ON a.BatchID = t.BatchID
           WHERE t.EffectiveDate < a.FirstDay OR t.EffectiveDate > a.LastDay GROUP BY t.BatchID) c ON c.BatchID = b.BatchID

UNION ALL SELECT 'DimAccount IsCurrent', NULL, if(
    (SELECT count() FROM DimAccount) =
    (SELECT countIf(EndDate = toDate32('9999-12-31') AND IsCurrent) + countIf(EndDate < toDate32('9999-12-31') AND NOT IsCurrent) FROM DimAccount),
    'OK', 'Not current'), 'IsCurrent is 1 if EndDate is the end of time, else Iscurrent is 0'

UNION ALL SELECT 'DimAccount Status', NULL, if(
    (SELECT count() FROM DimAccount WHERE Status NOT IN ('Active', 'Inactive')) = 0,
    'OK', 'Bad value'), 'All Status values are valid'

UNION ALL SELECT 'DimAccount TaxStatus', NULL, if(
    (SELECT count() FROM DimAccount WHERE BatchID = 1 AND TaxStatus NOT IN (0, 1, 2)) = 0,
    'OK', 'Bad value'), 'All TaxStatus values are valid'

UNION ALL SELECT 'DimAccount SK_CustomerID', NULL, if(
    (SELECT count() FROM DimAccount) =
    (SELECT count() FROM DimAccount a JOIN DimCustomer c ON a.SK_CustomerID = c.SK_CustomerID
     WHERE c.EffectiveDate <= a.EffectiveDate AND a.EndDate <= c.EndDate),
    'OK', 'Bad join'), 'All SK_CustomerIDs match a DimCustomer record with a valid date range'

UNION ALL SELECT 'DimAccount SK_BrokerID', NULL, if(
    (SELECT count() FROM DimAccount) =
    (SELECT count() FROM DimAccount a JOIN DimBroker c ON a.SK_BrokerID = c.SK_BrokerID
     WHERE c.EffectiveDate <= a.EffectiveDate AND a.EndDate <= c.EndDate),
    'OK', 'Bad join - spec problem with DimBroker EffectiveDate values'), 'All SK_BrokerIDs match a broker record with a valid date range'

UNION ALL SELECT 'DimAccount inactive customers', NULL, if(   -- as in the original: "having count(*) < 1" never matches
    (SELECT count() FROM (
        SELECT c.SK_CustomerID FROM (SELECT SK_CustomerID FROM DimCustomer WHERE Status = 'Inactive') c
        LEFT JOIN DimAccount a ON a.SK_CustomerID = c.SK_CustomerID
        WHERE a.Status = 'Inactive' GROUP BY c.SK_CustomerID HAVING count() < 1)) = 0,
    'OK', 'Bad value'), 'If a customer is inactive, the corresponding accounts must also have been inactive'

--
-- Checks against the DimCustomer table.
--
UNION ALL SELECT 'DimCustomer row count', b.BatchID,
    if(coalesce(c.n, 0) >= a.C_NEW + a.C_INACT + a.C_UPDCUST - a.C_ID_HIST, 'OK', 'Too few rows'),
    'Actual row count matches or exceeds Audit table minimum'
FROM batches b
LEFT JOIN audit_b a ON a.BatchID = b.BatchID
LEFT JOIN (SELECT BatchID, count() AS n FROM DimCustomer GROUP BY BatchID) c ON c.BatchID = b.BatchID

UNION ALL SELECT 'DimCustomer distinct keys', NULL, if(
    (SELECT uniqExact(SK_CustomerID) FROM DimCustomer) = (SELECT count() FROM DimCustomer),
    'OK', 'Not unique'), 'All SKs are distinct'

UNION ALL SELECT 'DimCustomer EndDate', NULL, if(
    (SELECT count() FROM DimCustomer) =
    (SELECT count() FROM DimCustomer a JOIN DimCustomer b ON a.CustomerID = b.CustomerID AND a.EndDate = b.EffectiveDate) +
    (SELECT count() FROM DimCustomer WHERE EndDate = toDate32('9999-12-31')),
    'OK', 'Dates not aligned'), 'EndDate of one record matches EffectiveDate of another, or the end of time'

UNION ALL SELECT 'DimCustomer Overlap', NULL, if(
    (SELECT count() FROM DimCustomer a JOIN DimCustomer b ON a.CustomerID = b.CustomerID
     WHERE a.SK_CustomerID <> b.SK_CustomerID AND a.EffectiveDate >= b.EffectiveDate AND a.EffectiveDate < b.EndDate) = 0,
    'OK', 'Dates overlap'), 'Date ranges do not overlap for a given Customer'

UNION ALL SELECT 'DimCustomer End of Time', NULL, if(
    (SELECT uniqExact(CustomerID) FROM DimCustomer) = (SELECT count() FROM DimCustomer WHERE EndDate = toDate32('9999-12-31')),
    'OK', 'End of time not reached'), 'Every Customer has one record with a date range reaching the end of time'

UNION ALL SELECT 'DimCustomer consolidation', NULL, if(
    (SELECT count() FROM DimCustomer WHERE EffectiveDate = EndDate) = 0,
    'OK', 'Not consolidated'), 'No records become effective and end on the same day'

UNION ALL SELECT 'DimCustomer batches', NULL, if(
    (SELECT uniqExact(BatchID) FROM DimCustomer) = {upto:UInt32} AND (SELECT max(BatchID) FROM DimCustomer) = {upto:UInt32},
    'OK', 'Mismatch'), 'BatchID values must match Audit table'

UNION ALL SELECT 'DimCustomer IsCurrent', NULL, if(
    (SELECT count() FROM DimCustomer) =
    (SELECT countIf(EndDate = toDate32('9999-12-31') AND IsCurrent) + countIf(EndDate < toDate32('9999-12-31') AND NOT IsCurrent) FROM DimCustomer),
    'OK', 'Not current'), 'IsCurrent is 1 if EndDate is the end of time, else Iscurrent is 0'

UNION ALL SELECT 'DimCustomer EffectiveDate', b.BatchID,
    if(coalesce(c.n, 0) = 0, 'OK', 'Data out of range'),
    'All records from a batch have an EffectiveDate in the batch time window'
FROM batches b
LEFT JOIN (SELECT t.BatchID AS BatchID, count() AS n FROM DimCustomer t JOIN audit_b a ON a.BatchID = t.BatchID
           WHERE t.EffectiveDate < a.FirstDay OR t.EffectiveDate > a.LastDay GROUP BY t.BatchID) c ON c.BatchID = b.BatchID

UNION ALL SELECT 'DimCustomer Status', NULL, if(
    (SELECT count() FROM DimCustomer WHERE Status NOT IN ('Active', 'Inactive')) = 0,
    'OK', 'Bad value'), 'All Status values are valid'

UNION ALL SELECT 'DimCustomer inactive customers', b.BatchID,
    if(m.DimCustomer_inactive = s.Value, 'OK', 'Mismatch'),
    'Inactive customer count matches Audit table'
FROM batches b
LEFT JOIN msg_b m ON m.BatchID = b.BatchID
LEFT JOIN (SELECT BatchID, Value FROM audit_cum WHERE DataSet = 'DimCustomer' AND Attribute = 'C_INACT') s ON s.BatchID = b.BatchID

UNION ALL SELECT 'DimCustomer Gender', NULL, if(
    (SELECT count() FROM DimCustomer WHERE Gender NOT IN ('M', 'F', 'U')) = 0,
    'OK', 'Bad value'), 'All Gender values are valid'

UNION ALL SELECT 'DimCustomer age range alerts', b.BatchID,
    if(coalesce(c.n, 0) = a.C_DOB_TO + a.C_DOB_TY, 'OK', 'Mismatch'),
    'Count of age range alerts matches audit table'
FROM batches b
LEFT JOIN audit_b a ON a.BatchID = b.BatchID
LEFT JOIN (SELECT BatchID, count() AS n FROM DImessages WHERE MessageType = 'Alert' AND MessageText = 'DOB out of range' GROUP BY BatchID) c ON c.BatchID = b.BatchID

UNION ALL SELECT 'DimCustomer customer tier alerts', b.BatchID,
    if(coalesce(c.n, 0) = a.C_TIER_INV, 'OK', 'Mismatch'),
    'Count of customer tier alerts matches audit table'
FROM batches b
LEFT JOIN audit_b a ON a.BatchID = b.BatchID
LEFT JOIN (SELECT BatchID, count() AS n FROM DImessages WHERE MessageType = 'Alert' AND MessageText = 'Invalid customer tier' GROUP BY BatchID) c ON c.BatchID = b.BatchID

UNION ALL SELECT 'DimCustomer TaxID', NULL, if(
    (SELECT count() FROM DimCustomer WHERE TaxID NOT LIKE '___-__-____') = 0,
    'OK', 'Mismatch'), 'TaxID values are properly formatted'

UNION ALL SELECT 'DimCustomer Phone1', NULL, if(
    (SELECT count() FROM DimCustomer WHERE Phone1 NOT LIKE '+1 (___) ___-____%' AND Phone1 NOT LIKE '(___) ___-____%'
        AND Phone1 NOT LIKE '___-____%' AND Phone1 <> '' AND Phone1 IS NOT NULL) = 0,
    'OK', 'Mismatch'), 'Phone1 values are properly formatted'

UNION ALL SELECT 'DimCustomer Phone2', NULL, if(
    (SELECT count() FROM DimCustomer WHERE Phone2 NOT LIKE '+1 (___) ___-____%' AND Phone2 NOT LIKE '(___) ___-____%'
        AND Phone2 NOT LIKE '___-____%' AND Phone2 <> '' AND Phone2 IS NOT NULL) = 0,
    'OK', 'Mismatch'), 'Phone2 values are properly formatted'

UNION ALL SELECT 'DimCustomer Phone3', NULL, if(
    (SELECT count() FROM DimCustomer WHERE Phone3 NOT LIKE '+1 (___) ___-____%' AND Phone3 NOT LIKE '(___) ___-____%'
        AND Phone3 NOT LIKE '___-____%' AND Phone3 <> '' AND Phone3 IS NOT NULL) = 0,
    'OK', 'Mismatch'), 'Phone3 values are properly formatted'

UNION ALL SELECT 'DimCustomer Email1', NULL, if(
    (SELECT count() FROM DimCustomer WHERE Email1 NOT LIKE '_%.%@%.%' AND Email1 IS NOT NULL) = 0,
    'OK', 'Mismatch'), 'Email1 values are properly formatted'

UNION ALL SELECT 'DimCustomer Email2', NULL, if(
    (SELECT count() FROM DimCustomer WHERE Email2 NOT LIKE '_%.%@%.%' AND Email2 <> '' AND Email2 IS NOT NULL) = 0,
    'OK', 'Mismatch'), 'Email2 values are properly formatted'

UNION ALL SELECT 'DimCustomer LocalTaxRate', NULL, if(
    (SELECT count() FROM DimCustomer) =
    (SELECT count() FROM DimCustomer c JOIN TaxRate t ON c.LocalTaxRateDesc = t.TX_NAME AND c.LocalTaxRate = t.TX_RATE)
    AND (SELECT uniqExact(LocalTaxRateDesc) FROM DimCustomer) > 300,
    'OK', 'Mismatch'), 'LocalTaxRateDesc and LocalTaxRate values are from TaxRate table'

UNION ALL SELECT 'DimCustomer NationalTaxRate', NULL, if(
    (SELECT count() FROM DimCustomer) =
    (SELECT count() FROM DimCustomer c JOIN TaxRate t ON c.NationalTaxRateDesc = t.TX_NAME AND c.NationalTaxRate = t.TX_RATE)
    AND (SELECT uniqExact(NationalTaxRateDesc) FROM DimCustomer) >= 9,
    'OK', 'Mismatch'), 'NationalTaxRateDesc and NationalTaxRate values are from TaxRate table'

UNION ALL SELECT 'DimCustomer demographic fields', NULL, if(
    (SELECT count() FROM DimCustomer c JOIN Prospect p
        ON upper(c.FirstName || c.LastName || c.AddressLine1 || coalesce(c.AddressLine2, '') || c.PostalCode)
         = upper(p.FirstName || p.LastName || p.AddressLine1 || coalesce(p.AddressLine2, '') || p.PostalCode)
        AND toInt64(coalesce(c.CreditRating, 0)) = toInt64(coalesce(p.CreditRating, 0))
        AND toInt64(coalesce(c.NetWorth, 0)) = toInt64(coalesce(p.NetWorth, 0))
        AND coalesce(c.MarketingNameplate, '') = coalesce(p.MarketingNameplate, '')
     WHERE c.IsCurrent) =
    (SELECT count() FROM DimCustomer WHERE AgencyID IS NOT NULL AND IsCurrent),
    'OK', 'Mismatch'), 'For current customer records that match Prospect records, the demographic fields also match'

--
-- Checks against the DimSecurity table.
--
UNION ALL SELECT 'DimSecurity row count', b.BatchID,
    if(m.DimSecurity_rows >= s.Value, 'OK', 'Too few rows'),
    'Actual row count matches or exceeds Audit table minimum'
FROM batches b
LEFT JOIN msg_b m ON m.BatchID = b.BatchID
LEFT JOIN (SELECT BatchID, Value FROM audit_cum WHERE DataSet = 'DimSecurity' AND Attribute = 'FW_SEC') s ON s.BatchID = b.BatchID
WHERE b.BatchID = 1

UNION ALL SELECT 'DimSecurity distinct keys', NULL, if(
    (SELECT uniqExact(SK_SecurityID) FROM DimSecurity) = (SELECT count() FROM DimSecurity),
    'OK', 'Not unique'), 'All SKs are distinct'

UNION ALL SELECT 'DimSecurity EndDate', NULL, if(
    (SELECT count() FROM DimSecurity) =
    (SELECT count() FROM DimSecurity a JOIN DimSecurity b ON a.Symbol = b.Symbol AND a.EndDate = b.EffectiveDate) +
    (SELECT count() FROM DimSecurity WHERE EndDate = toDate32('9999-12-31')),
    'OK', 'Dates not aligned'), 'EndDate of one record matches EffectiveDate of another, or the end of time'

UNION ALL SELECT 'DimSecurity Overlap', NULL, if(
    (SELECT count() FROM DimSecurity a JOIN DimSecurity b ON a.Symbol = b.Symbol
     WHERE a.SK_SecurityID <> b.SK_SecurityID AND a.EffectiveDate >= b.EffectiveDate AND a.EffectiveDate < b.EndDate) = 0,
    'OK', 'Dates overlap'), 'Date ranges do not overlap for a given company'

UNION ALL SELECT 'DimSecurity End of Time', NULL, if(
    (SELECT uniqExact(Symbol) FROM DimSecurity) = (SELECT count() FROM DimSecurity WHERE EndDate = toDate32('9999-12-31')),
    'OK', 'End of tome not reached'), 'Every company has one record with a date range reaching the end of time'

UNION ALL SELECT 'DimSecurity consolidation', NULL, if(
    (SELECT count() FROM DimSecurity WHERE EffectiveDate = EndDate) = 0,
    'OK', 'Not consolidated'), 'No records become effective and end on the same day'

UNION ALL SELECT 'DimSecurity batches', NULL, if(
    (SELECT uniqExact(BatchID) FROM DimSecurity) = 1 AND (SELECT max(BatchID) FROM DimSecurity) = 1,
    'OK', 'Mismatch'), 'BatchID values must match Audit table'

UNION ALL SELECT 'DimSecurity IsCurrent', NULL, if(
    (SELECT count() FROM DimSecurity) =
    (SELECT countIf(EndDate = toDate32('9999-12-31') AND IsCurrent) + countIf(EndDate < toDate32('9999-12-31') AND NOT IsCurrent) FROM DimSecurity),
    'OK', 'Not current'), 'IsCurrent is 1 if EndDate is the end of time, else Iscurrent is 0'

UNION ALL SELECT 'DimSecurity EffectiveDate', b.BatchID,
    if(coalesce(c.n, 0) = 0, 'OK', 'Data out of range'),
    'All records from a batch have an EffectiveDate in the batch time window'
FROM batches b
LEFT JOIN (SELECT t.BatchID AS BatchID, count() AS n FROM DimSecurity t JOIN audit_b a ON a.BatchID = t.BatchID
           WHERE t.EffectiveDate < a.FirstDay OR t.EffectiveDate > a.LastDay GROUP BY t.BatchID) c ON c.BatchID = b.BatchID

UNION ALL SELECT 'DimSecurity Status', NULL, if(
    (SELECT count() FROM DimSecurity WHERE Status NOT IN ('Active', 'Inactive')) = 0,
    'OK', 'Bad value'), 'All Status values are valid'

UNION ALL SELECT 'DimSecurity SK_CompanyID', NULL, if(
    (SELECT count() FROM DimSecurity) =
    (SELECT count() FROM DimSecurity a JOIN DimCompany c ON a.SK_CompanyID = c.SK_CompanyID
     WHERE c.EffectiveDate <= a.EffectiveDate AND a.EndDate <= c.EndDate),
    'OK', 'Bad join'), 'All SK_CompanyIDs match a DimCompany record with a valid date range'

UNION ALL SELECT 'DimSecurity ExchangeID', NULL, if(
    (SELECT count() FROM DimSecurity WHERE ExchangeID NOT IN ('NYSE', 'NASDAQ', 'AMEX', 'PCX')) = 0,
    'OK', 'Bad value - see ticket #65'), 'All ExchangeID values are valid'

UNION ALL SELECT 'DimSecurity Issue', NULL, if(
    (SELECT count() FROM DimSecurity WHERE Issue NOT IN ('COMMON', 'PREF_A', 'PREF_B', 'PREF_C', 'PREF_D')) = 0,
    'OK', 'Bad value - see ticket #65'), 'All Issue values are valid'

--
-- Checks against the DimCompany table.
--
UNION ALL SELECT 'DimCompany row count', b.BatchID,
    if(m.DimCompany_rows <= s.Value, 'OK', 'Too few rows'),   -- <= as in the original
    'Actual row count matches or exceeds Audit table minimum'
FROM batches b
LEFT JOIN msg_b m ON m.BatchID = b.BatchID
LEFT JOIN (SELECT BatchID, Value FROM audit_cum WHERE DataSet = 'DimCompany' AND Attribute = 'FW_CMP') s ON s.BatchID = b.BatchID

UNION ALL SELECT 'DimCompany distinct keys', NULL, if(
    (SELECT uniqExact(SK_CompanyID) FROM DimCompany) = (SELECT count() FROM DimCompany),
    'OK', 'Not unique'), 'All SKs are distinct'

UNION ALL SELECT 'DimCompany EndDate', NULL, if(
    (SELECT count() FROM DimCompany) =
    (SELECT count() FROM DimCompany a JOIN DimCompany b ON a.CompanyID = b.CompanyID AND a.EndDate = b.EffectiveDate) +
    (SELECT count() FROM DimCompany WHERE EndDate = toDate32('9999-12-31')),
    'OK', 'Dates not aligned'), 'EndDate of one record matches EffectiveDate of another, or the end of time'

UNION ALL SELECT 'DimCompany Overlap', NULL, if(
    (SELECT count() FROM DimCompany a JOIN DimCompany b ON a.CompanyID = b.CompanyID
     WHERE a.SK_CompanyID <> b.SK_CompanyID AND a.EffectiveDate >= b.EffectiveDate AND a.EffectiveDate < b.EndDate) = 0,
    'OK', 'Dates overlap'), 'Date ranges do not overlap for a given company'

UNION ALL SELECT 'DimCompany End of Time', NULL, if(
    (SELECT uniqExact(CompanyID) FROM DimCompany) = (SELECT count() FROM DimCompany WHERE EndDate = toDate32('9999-12-31')),
    'OK', 'End of tome not reached'), 'Every company has one record with a date range reaching the end of time'

UNION ALL SELECT 'DimCompany consolidation', NULL, if(
    (SELECT count() FROM DimCompany WHERE EffectiveDate = EndDate) = 0,
    'OK', 'Not consolidated'), 'No records become effective and end on the same day'

UNION ALL SELECT 'DimCompany batches', NULL, if(
    (SELECT uniqExact(BatchID) FROM DimCompany) = 1 AND (SELECT max(BatchID) FROM DimCompany) = 1,
    'OK', 'Mismatch'), 'BatchID values must match Audit table'

UNION ALL SELECT 'DimCompany EffectiveDate', b.BatchID,
    if(coalesce(c.n, 0) = 0, 'OK', 'Data out of range - see ticket #71'),
    'All records from a batch have an EffectiveDate in the batch time window'
FROM batches b
LEFT JOIN (SELECT t.BatchID AS BatchID, count() AS n FROM DimCompany t JOIN audit_b a ON a.BatchID = t.BatchID
           WHERE t.EffectiveDate < a.FirstDay OR t.EffectiveDate > a.LastDay GROUP BY t.BatchID) c ON c.BatchID = b.BatchID

UNION ALL SELECT 'DimCompany Status', NULL, if(
    (SELECT count() FROM DimCompany WHERE Status NOT IN ('Active', 'Inactive')) = 0,
    'OK', 'Bad value'), 'All Status values are valid'

UNION ALL SELECT 'DimCompany distinct names', NULL, if(
    (SELECT count() FROM DimCompany a JOIN DimCompany b ON a.Name = b.Name WHERE a.CompanyID <> b.CompanyID) = 0,
    'OK', 'Mismatch'), 'Every company has a unique name'

UNION ALL SELECT 'DimCompany Industry', NULL, if(
    (SELECT count() FROM DimCompany) = (SELECT count() FROM DimCompany WHERE Industry IN (SELECT DISTINCT IN_NAME FROM Industry)),
    'OK', 'Bad value'), 'Industry values are from the Industry table'

UNION ALL SELECT 'DimCompany SPrating', NULL, if(
    (SELECT count() FROM DimCompany WHERE SPrating NOT IN ('AAA', 'AA', 'A', 'BBB', 'BB', 'B', 'CCC', 'CC', 'C', 'D', 'AA+', 'A+', 'BBB+',
        'BB+', 'B+', 'CCC+', 'AA-', 'A-', 'BBB-', 'BB-', 'B-', 'CCC-') AND SPrating IS NOT NULL) = 0,
    'OK', 'Bad value'), 'All SPrating values are valid'

UNION ALL SELECT 'DimCompany Country', NULL, if(
    (SELECT count() FROM DimCompany WHERE Country NOT IN ('Canada', 'United States of America', '') AND Country IS NOT NULL) = 0,
    'OK', 'Bad value'), 'All Country values are valid'

--
-- Checks against the Prospect table.
--
UNION ALL SELECT 'Prospect SK_UpdateDateID', NULL, if(
    (SELECT count() FROM Prospect WHERE SK_RecordDateID < SK_UpdateDateID) = 0,
    'OK', 'Mismatch'), 'SK_RecordDateID must be newer or same as SK_UpdateDateID'

UNION ALL SELECT 'Prospect SK_RecordDateID', b.BatchID,
    if(coalesce(c.n, 0) = 0, 'OK', 'Mismatch'),
    'All records from batch have SK_RecordDateID in or after the batch time window'
FROM batches b
LEFT JOIN (SELECT p.BatchID AS BatchID, count() AS n FROM Prospect p
           JOIN audit_b a ON a.BatchID = p.BatchID
           JOIN DimDate d ON d.SK_DateID = p.SK_RecordDateID
           WHERE d.DateValue < a.FirstDay GROUP BY p.BatchID) c ON c.BatchID = b.BatchID

UNION ALL SELECT 'Prospect batches', NULL, if(
    (SELECT uniqExact(BatchID) FROM Prospect) = {upto:UInt32} AND (SELECT max(BatchID) FROM Prospect) = {upto:UInt32},
    'OK', 'Mismatch'), 'BatchID values must match Audit table'

UNION ALL SELECT 'Prospect Country', NULL, if(
    (SELECT count() FROM Prospect WHERE Country NOT IN ('Canada', 'United States of America') AND Country IS NOT NULL) = 0,
    'OK', 'Bad value'), 'All Country values are valid'

UNION ALL SELECT 'Prospect MarketingNameplate', NULL, if(
    (SELECT
        sum(if((coalesce(NetWorth, 0) > 1000000 OR coalesce(Income, 0) > 200000) AND MarketingNameplate NOT LIKE '%HighValue%', 1, 0)) +
        sum(if((coalesce(NumberChildren, 0) > 3 OR coalesce(NumberCreditCards, 0) > 5) AND MarketingNameplate NOT LIKE '%Expenses%', 1, 0)) +
        sum(if(coalesce(Age, 0) > 45 AND MarketingNameplate NOT LIKE '%Boomer%', 1, 0)) +
        sum(if((coalesce(Income, 50000) < 50000 OR coalesce(CreditRating, 600) < 600 OR coalesce(NetWorth, 100000) < 100000)
               AND MarketingNameplate NOT LIKE '%MoneyAlert%', 1, 0)) +
        sum(if((coalesce(NumberCars, 0) > 3 OR coalesce(NumberCreditCards, 0) > 7) AND MarketingNameplate NOT LIKE '%Spender%', 1, 0)) +
        sum(if(coalesce(Age, 25) < 25 AND coalesce(NetWorth, 0) > 1000000 AND MarketingNameplate NOT LIKE '%Inherited%', 1, 0)) +
        -- every '+' combination of the 6 tags in this order, or '' (same 64 values as the original list)
        sum(if(coalesce(MarketingNameplate, '') NOT IN (
            SELECT arrayStringConcat(arrayFilter((t, i) -> bitTest(number, i), ['HighValue', 'Expenses', 'Boomer', 'MoneyAlert', 'Spender', 'Inherited'], range(6)), '+')
            FROM numbers(64)), 1, 0))
     FROM Prospect) = 0,
    'OK', 'Bad value'), 'All MarketingNameplate values match the data'

--
-- Checks against the FactWatches table.
--
UNION ALL SELECT 'FactWatches row count', b.BatchID,
    if(m.FactWatches_rows - p.FactWatches_rows = a.WH_ACTIVE, 'OK', 'Mismatch'),
    'Actual row count matches Audit table'
FROM batches b
LEFT JOIN audit_b a ON a.BatchID = b.BatchID
LEFT JOIN msg_b m ON m.BatchID = b.BatchID
LEFT JOIN msg_b p ON p.BatchID = toUInt32(b.BatchID - 1)

UNION ALL SELECT 'FactWatches batches', NULL, if(
    (SELECT uniqExact(BatchID) FROM FactWatches) = {upto:UInt32} AND (SELECT max(BatchID) FROM FactWatches) = {upto:UInt32},
    'OK', 'Mismatch'), 'BatchID values must match Audit table'

UNION ALL SELECT 'FactWatches active watches', b.BatchID,
    if(m.FactWatches_rows + m.FactWatches_inactive = s.Value, 'OK', 'Mismatch'),
    'Actual total matches Audit table'
FROM batches b
LEFT JOIN msg_b m ON m.BatchID = b.BatchID
LEFT JOIN (SELECT BatchID, Value FROM audit_cum WHERE DataSet = 'FactWatches' AND Attribute = 'WH_RECORDS') s ON s.BatchID = b.BatchID

UNION ALL SELECT 'FactWatches SK_CustomerID', NULL, if(
    (SELECT count() FROM FactWatches) =
    (SELECT count() FROM FactWatches a
     JOIN DimDate d ON d.SK_DateID = a.SK_DateID_DatePlaced
     JOIN DimCustomer c ON a.SK_CustomerID = c.SK_CustomerID
     WHERE c.EffectiveDate <= d.DateValue AND d.DateValue <= c.EndDate),
    'OK', 'Bad join'), 'All SK_CustomerIDs match a DimCustomer record with a valid date range'

UNION ALL SELECT 'FactWatches SK_SecurityID', NULL, if(
    (SELECT count() FROM FactWatches) =
    (SELECT count() FROM FactWatches a
     JOIN DimDate d ON d.SK_DateID = a.SK_DateID_DatePlaced
     JOIN DimSecurity c ON a.SK_SecurityID = c.SK_SecurityID
     WHERE c.EffectiveDate <= d.DateValue AND d.DateValue <= c.EndDate),
    'OK', 'Bad join'), 'All SK_SecurityIDs match a DimSecurity record with a valid date range'

UNION ALL SELECT 'FactWatches date check', b.BatchID,
    if(coalesce(c.n, 0) = 0, 'OK', 'Mismatch'),
    'All SK_DateID_ values are in the correct batch time window'
FROM batches b
LEFT JOIN (SELECT w.BatchID AS BatchID, count() AS n FROM FactWatches w
           JOIN audit_b a ON a.BatchID = w.BatchID
           LEFT JOIN DimDate dp ON dp.SK_DateID = w.SK_DateID_DatePlaced
           LEFT JOIN DimDate dr ON dr.SK_DateID = w.SK_DateID_DateRemoved
           WHERE (w.SK_DateID_DateRemoved IS NULL AND (dp.DateValue > a.LastDay OR dp.DateValue < a.FirstDay))
              OR (w.SK_DateID_DateRemoved IS NOT NULL AND (dr.DateValue > a.LastDay OR dr.DateValue < a.FirstDay
                                                           OR w.SK_DateID_DatePlaced > w.SK_DateID_DateRemoved))
           GROUP BY w.BatchID) c ON c.BatchID = b.BatchID

--
-- Checks against the DimTrade table.
--
UNION ALL SELECT 'DimTrade row count', b.BatchID,
    if(m.DimTrade_rows = s.Value, 'OK', 'Mismatch'),
    'Actual total matches Audit table'
FROM batches b
LEFT JOIN msg_b m ON m.BatchID = b.BatchID
LEFT JOIN (SELECT BatchID, Value FROM audit_cum WHERE DataSet = 'DimTrade' AND Attribute = 'T_NEW') s ON s.BatchID = b.BatchID

UNION ALL SELECT 'DimTrade canceled trades', NULL, if(
    (SELECT count() FROM DimTrade WHERE Status = 'Canceled') =
    (SELECT sum(Value) FROM Audit WHERE DataSet = 'DimTrade' AND Attribute = 'T_CanceledTrades' AND BatchID <= {upto:UInt32}),
    'OK', 'Mismatch'), 'Actual row counts matches Audit table'

UNION ALL SELECT 'DimTrade commission alerts', NULL, if(
    (SELECT count() FROM DImessages WHERE MessageType = 'Alert' AND MessageText = 'Invalid trade commission') =
    (SELECT sum(Value) FROM Audit WHERE DataSet = 'DimTrade' AND Attribute = 'T_InvalidCommision' AND BatchID <= {upto:UInt32}),
    'OK', 'Mismatch'), 'Actual row counts matches Audit table'

UNION ALL SELECT 'DimTrade charge alerts', NULL, if(
    (SELECT count() FROM DImessages WHERE MessageType = 'Alert' AND MessageText = 'Invalid trade fee') =
    (SELECT sum(Value) FROM Audit WHERE DataSet = 'DimTrade' AND Attribute = 'T_InvalidCharge' AND BatchID <= {upto:UInt32}),
    'OK', 'Mismatch'), 'Actual row counts matches Audit table'

UNION ALL SELECT 'DimTrade batches', NULL, if(
    (SELECT uniqExact(BatchID) FROM DimTrade) = {upto:UInt32} AND (SELECT max(BatchID) FROM DimTrade) = {upto:UInt32},
    'OK', 'Mismatch'), 'BatchID values must match Audit table'

UNION ALL SELECT 'DimTrade distinct keys', NULL, if(
    (SELECT uniqExact(TradeID) FROM DimTrade) = (SELECT count() FROM DimTrade),
    'OK', 'Not unique'), 'All keys are distinct'

UNION ALL SELECT 'DimTrade SK_BrokerID', NULL, if(
    (SELECT count() FROM DimTrade) =
    (SELECT count() FROM DimTrade a
     JOIN DimDate d ON d.SK_DateID = a.SK_CreateDateID
     JOIN DimBroker c ON a.SK_BrokerID = c.SK_BrokerID
     WHERE c.EffectiveDate <= d.DateValue AND d.DateValue <= c.EndDate),
    'OK', 'Bad join'), 'All SK_BrokerIDs match a DimBroker record with a valid date range'

UNION ALL SELECT 'DimTrade SK_CompanyID', NULL, if(
    (SELECT count() FROM DimTrade) =
    (SELECT count() FROM DimTrade a
     JOIN DimDate d ON d.SK_DateID = a.SK_CreateDateID
     JOIN DimCompany c ON a.SK_CompanyID = c.SK_CompanyID
     WHERE c.EffectiveDate <= d.DateValue AND d.DateValue <= c.EndDate),
    'OK', 'Bad join'), 'All SK_CompanyIDs match a DimCompany record with a valid date range'

UNION ALL SELECT 'DimTrade SK_SecurityID', NULL, if(
    (SELECT count() FROM DimTrade) =
    (SELECT count() FROM DimTrade a
     JOIN DimDate d ON d.SK_DateID = a.SK_CreateDateID
     JOIN DimSecurity c ON a.SK_SecurityID = c.SK_SecurityID
     WHERE c.EffectiveDate <= d.DateValue AND d.DateValue <= c.EndDate),
    'OK', 'Bad join'), 'All SK_SecurityIDs match a DimSecurity record with a valid date range'

UNION ALL SELECT 'DimTrade SK_CustomerID', NULL, if(
    (SELECT count() FROM DimTrade) =
    (SELECT count() FROM DimTrade a
     JOIN DimDate d ON d.SK_DateID = a.SK_CreateDateID
     JOIN DimCustomer c ON a.SK_CustomerID = c.SK_CustomerID
     WHERE c.EffectiveDate <= d.DateValue AND d.DateValue <= c.EndDate),
    'OK', 'Bad join'), 'All SK_CustomerIDs match a DimCustomer record with a valid date range'

UNION ALL SELECT 'DimTrade SK_AccountID', NULL, if(
    (SELECT count() FROM DimTrade) =
    (SELECT count() FROM DimTrade a
     JOIN DimDate d ON d.SK_DateID = a.SK_CreateDateID
     JOIN DimAccount c ON a.SK_AccountID = c.SK_AccountID
     WHERE c.EffectiveDate <= d.DateValue AND d.DateValue <= c.EndDate),
    'OK', 'Bad join'), 'All SK_AccountIDs match a DimAccount record with a valid date range'

UNION ALL SELECT 'DimTrade date check', b.BatchID,
    if(coalesce(c.n, 0) = 0, 'OK', 'Mismatch'),
    'All SK_DateID values are in the correct batch time window'
FROM batches b
LEFT JOIN (SELECT w.BatchID AS BatchID, count() AS n FROM DimTrade w
           JOIN audit_b a ON a.BatchID = w.BatchID
           LEFT JOIN DimDate dc ON dc.SK_DateID = w.SK_CreateDateID
           LEFT JOIN DimDate dl ON dl.SK_DateID = w.SK_CloseDateID
           WHERE (w.SK_CloseDateID IS NULL AND (dc.DateValue > a.LastDay
                     -- Limit trades can have create dates earlier than the current batch, but not earlier than Batch1
                     OR dc.DateValue < if(w.Type LIKE 'Limit%', (SELECT FirstDay FROM batch1), a.FirstDay)))
              OR (w.SK_CloseDateID IS NOT NULL AND (dl.DateValue > a.LastDay OR dl.DateValue < a.FirstDay
                                                    OR w.SK_CloseDateID < w.SK_CreateDateID))
           GROUP BY w.BatchID) c ON c.BatchID = b.BatchID

UNION ALL SELECT 'DimTrade Status', NULL, if(
    (SELECT count() FROM DimTrade WHERE Status NOT IN ('Canceled', 'Pending', 'Submitted', 'Active', 'Completed')) = 0,
    'OK', 'Bad value'), 'All Trade Status values are valid'

UNION ALL SELECT 'DimTrade Type', NULL, if(
    (SELECT count() FROM DimTrade WHERE Type NOT IN ('Market Buy', 'Market Sell', 'Stop Loss', 'Limit Sell', 'Limit Buy')) = 0,
    'OK', 'Bad value'), 'All Trade Type values are valid'

--
-- Checks against the Financial table.
--
UNION ALL SELECT 'Financial row count', NULL, if(
    (SELECT toInt64OrNull(MessageData) FROM DImessages WHERE MessageSource = 'Financial' AND MessageType = 'Validation' AND MessageText = 'Row count' AND BatchID = 1) =
    (SELECT sum(Value) FROM Audit WHERE DataSet = 'Financial' AND Attribute = 'FW_FIN'),
    'OK', 'Mismatch'), 'Actual row count matches Audit table'

UNION ALL SELECT 'Financial SK_CompanyID', NULL, if(
    (SELECT count() FROM Financial) = (SELECT count() FROM Financial a JOIN DimCompany c ON a.SK_CompanyID = c.SK_CompanyID),
    'OK', 'Bad join'), 'All SK_CompanyIDs match a DimCompany record'

UNION ALL SELECT 'Financial FI_YEAR', NULL, if(
    (SELECT count() FROM Financial WHERE FI_YEAR < toYear((SELECT FirstDay FROM batch1))) +
    (SELECT count() FROM Financial WHERE FI_YEAR > toYear((SELECT LastDay FROM batch1))) = 0,
    'OK', 'Bad Year'), 'All Years are within Batch1 range'

UNION ALL SELECT 'Financial FI_QTR', NULL, if(
    (SELECT count() FROM Financial WHERE FI_QTR NOT IN (1, 2, 3, 4)) = 0,
    'OK', 'Bad Qtr'), 'All quarters are in ( 1, 2, 3, 4 )'

UNION ALL SELECT 'Financial FI_QTR_START_DATE', NULL, if(
    (SELECT count() FROM Financial WHERE FI_YEAR <> toYear(FI_QTR_START_DATE) OR toMonth(FI_QTR_START_DATE) <> (FI_QTR - 1) * 3 + 1
        OR toDayOfMonth(FI_QTR_START_DATE) <> 1) = 0,
    'OK', 'Bad date'), 'All quarters start on correct date'

UNION ALL SELECT 'Financial EPS', NULL, if(
    (SELECT count() FROM Financial
     WHERE round(FI_NET_EARN / FI_OUT_BASIC, 2) - FI_BASIC_EPS NOT BETWEEN -0.4 AND 0.4
        OR round(FI_NET_EARN / FI_OUT_DILUT, 2) - FI_DILUT_EPS NOT BETWEEN -0.4 AND 0.4
        OR round(FI_NET_EARN / FI_REVENUE, 2) - FI_MARGIN NOT BETWEEN -0.4 AND 0.4) = 0,
    'OK', 'Bad EPS'), 'Earnings calculations are valid'

--
-- Checks against the FactMarketHistory table.
--
UNION ALL SELECT 'FactMarketHistory row count', b.BatchID,
    if(m.FactMarketHistory_rows - p.FactMarketHistory_rows = a.DM_RECORDS, 'OK', 'Mismatch'),
    'Actual row count matches Audit table'
FROM batches b
LEFT JOIN audit_b a ON a.BatchID = b.BatchID
LEFT JOIN msg_b m ON m.BatchID = b.BatchID
LEFT JOIN msg_b p ON p.BatchID = toUInt32(b.BatchID - 1)

UNION ALL SELECT 'FactMarketHistory batches', NULL, if(
    (SELECT uniqExact(BatchID) FROM FactMarketHistory) = {upto:UInt32} AND (SELECT max(BatchID) FROM FactMarketHistory) = {upto:UInt32},
    'OK', 'Mismatch'), 'BatchID values must match Audit table'

UNION ALL SELECT 'FactMarketHistory SK_CompanyID', NULL, if(
    (SELECT count() FROM FactMarketHistory) =
    (SELECT count() FROM FactMarketHistory a
     JOIN DimDate d ON d.SK_DateID = a.SK_DateID
     JOIN DimCompany c ON a.SK_CompanyID = c.SK_CompanyID
     WHERE c.EffectiveDate <= d.DateValue AND d.DateValue <= c.EndDate),
    'OK', 'Bad join'), 'All SK_CompanyIDs match a DimCompany record with a valid date range'

UNION ALL SELECT 'FactMarketHistory SK_SecurityID', NULL, if(
    (SELECT count() FROM FactMarketHistory) =
    (SELECT count() FROM FactMarketHistory a
     JOIN DimDate d ON d.SK_DateID = a.SK_DateID
     JOIN DimSecurity c ON a.SK_SecurityID = c.SK_SecurityID
     WHERE c.EffectiveDate <= d.DateValue AND d.DateValue <= c.EndDate),
    'OK', 'Bad join'), 'All SK_SecurityIDs match a DimSecurity record with a valid date range'

UNION ALL SELECT 'FactMarketHistory SK_DateID', b.BatchID,
    if(coalesce(c.n, 0) = 0, 'OK', 'Bad Date'),
    'All dates are within batch date range'
FROM batches b
LEFT JOIN (SELECT m.BatchID AS BatchID, count() AS n FROM FactMarketHistory m
           JOIN audit_b a ON a.BatchID = m.BatchID
           JOIN DimDate d ON d.SK_DateID = m.SK_DateID
           WHERE d.DateValue < a.FirstDay - 1 OR d.DateValue >= a.LastDay
           GROUP BY m.BatchID) c ON c.BatchID = b.BatchID

UNION ALL SELECT 'FactMarketHistory relative dates', NULL, if(
    (SELECT count() FROM FactMarketHistory
     WHERE FiftyTwoWeekLow > DayLow OR DayLow > ClosePrice OR ClosePrice > DayHigh OR DayHigh > FiftyTwoWeekHigh) = 0,
    'OK', 'Bad Date'), '52-week-low <= day_low <= close_price <= day_high <= 52-week-high'

--
-- Checks against the FactHoldings table.
--
UNION ALL SELECT 'FactHoldings row count', b.BatchID,
    if(m.FactHoldings_rows - p.FactHoldings_rows = a.HH_RECORDS, 'OK', 'Mismatch'),
    'Actual row count matches Audit table'
FROM batches b
LEFT JOIN audit_b a ON a.BatchID = b.BatchID
LEFT JOIN msg_b m ON m.BatchID = b.BatchID
LEFT JOIN msg_b p ON p.BatchID = toUInt32(b.BatchID - 1)

UNION ALL SELECT 'FactHoldings batches', NULL, if(
    (SELECT uniqExact(BatchID) FROM FactHoldings) = {upto:UInt32} AND (SELECT max(BatchID) FROM FactHoldings) = {upto:UInt32},
    'OK', 'Mismatch'), 'BatchID values must match Audit table'

-- The dimension record may have changed between the origination and the completion of the trade, so only
-- EffectiveDate <= holding date is checked (the end date can be before or after it).
UNION ALL SELECT 'FactHoldings SK_CustomerID', NULL, if(
    (SELECT count() FROM FactHoldings) =
    (SELECT count() FROM FactHoldings a JOIN DimDate d ON d.SK_DateID = a.SK_DateID
     JOIN DimCustomer c ON a.SK_CustomerID = c.SK_CustomerID WHERE c.EffectiveDate <= d.DateValue),
    'OK', 'Bad join'), 'All SK_CustomerIDs match a DimCustomer record with a valid date range'

UNION ALL SELECT 'FactHoldings SK_AccountID', NULL, if(
    (SELECT count() FROM FactHoldings) =
    (SELECT count() FROM FactHoldings a JOIN DimDate d ON d.SK_DateID = a.SK_DateID
     JOIN DimAccount c ON a.SK_AccountID = c.SK_AccountID WHERE c.EffectiveDate <= d.DateValue),
    'OK', 'Bad join'), 'All SK_AccountIDs match a DimAccount record with a valid date range'

UNION ALL SELECT 'FactHoldings SK_CompanyID', NULL, if(
    (SELECT count() FROM FactHoldings) =
    (SELECT count() FROM FactHoldings a JOIN DimDate d ON d.SK_DateID = a.SK_DateID
     JOIN DimCompany c ON a.SK_CompanyID = c.SK_CompanyID WHERE c.EffectiveDate <= d.DateValue),
    'OK', 'Bad join'), 'All SK_CompanyIDs match a DimCompany record with a valid date range'

UNION ALL SELECT 'FactHoldings SK_SecurityID', NULL, if(
    (SELECT count() FROM FactHoldings) =
    (SELECT count() FROM FactHoldings a JOIN DimDate d ON d.SK_DateID = a.SK_DateID
     JOIN DimSecurity c ON a.SK_SecurityID = c.SK_SecurityID WHERE c.EffectiveDate <= d.DateValue),
    'OK', 'Bad join'), 'All SK_SecurityIDs match a DimSecurity record with a valid date range'

UNION ALL SELECT 'FactHoldings CurrentTradeID', NULL, if(
    (SELECT count() FROM FactHoldings) =
    (SELECT count() FROM FactHoldings a JOIN DimTrade t
        ON a.CurrentTradeID = t.TradeID AND a.SK_DateID = t.SK_CloseDateID AND a.SK_TimeID = t.SK_CloseTimeID),
    'OK', 'Failed'), 'CurrentTradeID matches a DimTrade record with and Close Date and Time are values are used as the holdings date and time'

UNION ALL SELECT 'FactHoldings SK_DateID', b.BatchID,
    if(coalesce(c.n, 0) = 0, 'OK', 'Bad Date'),
    'All dates are within batch date range'
FROM batches b
LEFT JOIN (SELECT m.BatchID AS BatchID, count() AS n FROM FactHoldings m
           JOIN audit_b a ON a.BatchID = m.BatchID
           JOIN DimDate d ON d.SK_DateID = m.SK_DateID
           WHERE d.DateValue < a.FirstDay OR d.DateValue > a.LastDay
           GROUP BY m.BatchID) c ON c.BatchID = b.BatchID

--
-- Checks against the FactCashBalances table.
--
UNION ALL SELECT 'FactCashBalances batches', NULL, if(
    (SELECT uniqExact(BatchID) FROM FactCashBalances) = {upto:UInt32} AND (SELECT max(BatchID) FROM FactCashBalances) = {upto:UInt32},
    'OK', 'Mismatch'), 'BatchID values must match Audit table'

UNION ALL SELECT 'FactCashBalances SK_CustomerID', NULL, if(
    (SELECT count() FROM FactCashBalances) =
    (SELECT count() FROM FactCashBalances a
     JOIN DimDate d ON d.SK_DateID = a.SK_DateID
     JOIN DimCustomer c ON a.SK_CustomerID = c.SK_CustomerID
     WHERE c.EffectiveDate <= d.DateValue AND d.DateValue <= c.EndDate),
    'OK', 'Bad join'), 'All SK_CustomerIDs match a DimCustomer record with a valid date range'

UNION ALL SELECT 'FactCashBalances SK_AccountID', NULL, if(
    (SELECT count() FROM FactCashBalances) =
    (SELECT count() FROM FactCashBalances a
     JOIN DimDate d ON d.SK_DateID = a.SK_DateID
     JOIN DimAccount c ON a.SK_AccountID = c.SK_AccountID
     WHERE c.EffectiveDate <= d.DateValue AND d.DateValue <= c.EndDate),
    'OK', 'Bad join'), 'All SK_AccountIDs match a DimAccount record with a valid date range'

UNION ALL SELECT 'FactCashBalances SK_DateID', b.BatchID,
    if(coalesce(c.n, 0) = 0, 'OK', 'Bad Date'),
    'All dates are within batch date range'
FROM batches b
LEFT JOIN (SELECT m.BatchID AS BatchID, count() AS n FROM FactCashBalances m
           JOIN audit_b a ON a.BatchID = m.BatchID
           JOIN DimDate d ON d.SK_DateID = m.SK_DateID
           WHERE d.DateValue < a.FirstDay OR d.DateValue > a.LastDay
           GROUP BY m.BatchID) c ON c.BatchID = b.BatchID

--
-- Checks against the Batch Validation Query row counts.
--
UNION ALL SELECT concat('Batch row count: ', m1.MessageSource), m1.BatchID,
    if(m2.Data > m1.Data, 'Row count decreased', 'OK'),
    'Row counts do not decrease between successive batches'
FROM (SELECT DISTINCT BatchID, MessageSource, toInt64OrNull(MessageData) AS Data FROM DImessages
      WHERE MessageType = 'Validation' AND MessageText = 'Row count') m1
JOIN (SELECT DISTINCT BatchID, MessageSource, toInt64OrNull(MessageData) AS Data FROM DImessages
      WHERE MessageType = 'Validation' AND MessageText = 'Row count') m2
  ON m2.MessageSource = m1.MessageSource AND toInt64(m2.BatchID) = toInt64(m1.BatchID) - 1
WHERE m1.BatchID IN (SELECT BatchID FROM batches)
  AND m1.MessageSource IN (SELECT MessageSource FROM DImessages WHERE BatchID = 0 AND MessageType = 'Validation' AND MessageText = 'Row count')

UNION ALL SELECT concat('Batch joined row count: ', m1.MessageSource), m1.BatchID,
    if(m2.Data = m1.Data, 'OK', 'No match'),
    'Row counts match when joined to dimensions'
FROM (SELECT DISTINCT BatchID, MessageSource, toInt64OrNull(MessageData) AS Data FROM DImessages
      WHERE MessageType = 'Validation' AND MessageText = 'Row count') m1
JOIN (SELECT DISTINCT BatchID, MessageSource, toInt64OrNull(MessageData) AS Data FROM DImessages
      WHERE MessageType = 'Validation' AND MessageText = 'Row count joined') m2
  ON m2.MessageSource = m1.MessageSource AND m2.BatchID = m1.BatchID
WHERE m1.BatchID IN (SELECT BatchID FROM batches)
  AND m1.MessageSource IN (SELECT MessageSource FROM DImessages WHERE BatchID = 0 AND MessageType = 'Validation' AND MessageText = 'Row count')

--
-- Checks against the Data Visibility Query row counts.
--
UNION ALL SELECT concat('Data visibility row counts: ', m1.MessageSource), NULL,
    if(sum(if(toInt64OrNull(m1.MessageData) > toInt64OrNull(m2.MessageData), 1, 0)) = 0, 'OK', 'Row count decreased'),
    'Row counts must be non-decreasing over time'
FROM DImessages m1
JOIN DImessages m2 ON m2.MessageSource = m1.MessageSource
WHERE m1.MessageType IN ('Visibility_1', 'Visibility_2') AND m1.MessageText = 'Row count'
  AND m2.MessageType IN ('Visibility_1', 'Visibility_2') AND m2.MessageText = 'Row count'
  AND m2.MessageDateAndTime > m1.MessageDateAndTime
GROUP BY m1.MessageSource

UNION ALL SELECT concat('Data visibility joined row counts: ', m1.MessageSource), NULL,
    if(sum(if(toInt64OrNull(m1.MessageData) > toInt64OrNull(m2.MessageData), 1, 0)) = 0, 'OK', 'No match'),
    'Row counts match when joined to dimensions'
FROM DImessages m1
JOIN DImessages m2 ON m2.MessageSource = m1.MessageSource AND m2.MessageDateAndTime = m1.MessageDateAndTime
WHERE m1.MessageType = 'Visibility_1' AND m1.MessageText = 'Row count'
  AND m2.MessageType = 'Visibility_1' AND m2.MessageText = 'Row count joined'
GROUP BY m1.MessageSource
)
ORDER BY Test, Batch
SETTINGS final = 1, join_use_nulls = 1;
