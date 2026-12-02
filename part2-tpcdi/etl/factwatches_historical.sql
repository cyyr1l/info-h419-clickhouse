-- Historical load of FactWatches (spec 4.5.12). Run in the DW database (e.g. tpcdi_sf10).
-- Needs DimCustomer (cluster B), DimSecurity and DimDate (cluster A).
-- Parameter {batch_dir:String}: the Batch1 folder relative to ClickHouse's user_files,
-- e.g. data/tpcdi/sf10/Batch1.

-- 1. Staging: WatchHistory.txt is '|'-separated with CRLF line endings.
TRUNCATE TABLE stg_WatchHistory;
INSERT INTO stg_WatchHistory
SELECT * FROM file(concat({batch_dir:String}, '/WatchHistory.txt'), 'CSV',
                   'W_C_ID UInt64, W_S_SYMB String, W_DTS DateTime64(3), W_ACTION String')
SETTINGS format_csv_delimiter = '|';

-- 2. FactWatches: one row per watch (customer, symbol).
-- ACTV: SK_CustomerID and SK_SecurityID are the DimCustomer and DimSecurity versions current at W_DTS
-- (EffectiveDate <= date < EndDate), SK_DateID_DatePlaced from W_DTS, SK_DateID_DateRemoved NULL.
-- A watch can be placed before the first version of its security (before the first FINWIRE record of
-- the symbol: 11,648 watches at SF 100). The lookup date is then moved to that first version, so the
-- watch takes it. The same is done for the customer. Symbols that are not in FINWIRE at all have no
-- version and their watches are dropped (623 watches on 203 symbols at SF 100).
-- CNCL: the watch of the same customer and symbol gets SK_DateID_DateRemoved from W_DTS. The CNCL is
-- matched on W_C_ID and W_S_SYMB, so the watch keeps the keys of its ACTV even if the customer or the
-- security changed in between.
INSERT INTO FactWatches
WITH
    w AS (
        SELECT
            W_C_ID,
            W_S_SYMB,
            toDate32(minIf(W_DTS, W_ACTION = 'ACTV'))                                               AS placed,
            if(countIf(W_ACTION = 'CNCL') > 0, toDate32(maxIf(W_DTS, W_ACTION = 'CNCL')), NULL)     AS removed
        FROM stg_WatchHistory
        GROUP BY W_C_ID, W_S_SYMB
        HAVING countIf(W_ACTION = 'ACTV') > 0
    ),
    cust_first AS (SELECT CustomerID, min(EffectiveDate) AS FirstDate FROM DimCustomer GROUP BY CustomerID),
    sec_first  AS (SELECT Symbol,     min(EffectiveDate) AS FirstDate FROM DimSecurity GROUP BY Symbol),
    wk AS (
        SELECT w.*,
               greatest(w.placed, cf.FirstDate) AS cust_date,
               greatest(w.placed, sf.FirstDate) AS sec_date
        FROM w
        INNER JOIN cust_first AS cf ON cf.CustomerID = w.W_C_ID
        INNER JOIN sec_first  AS sf ON sf.Symbol     = w.W_S_SYMB
    )
SELECT
    c.SK_CustomerID,
    s.SK_SecurityID,
    dp.SK_DateID AS SK_DateID_DatePlaced,
    dr.SK_DateID AS SK_DateID_DateRemoved,
    1            AS BatchID
FROM wk
INNER JOIN DimCustomer AS c ON c.CustomerID = wk.W_C_ID   AND c.EffectiveDate <= wk.cust_date AND wk.cust_date < c.EndDate
INNER JOIN DimSecurity AS s ON s.Symbol     = wk.W_S_SYMB AND s.EffectiveDate <= wk.sec_date  AND wk.sec_date  < s.EndDate
INNER JOIN DimDate     AS dp ON dp.DateValue = wk.placed
LEFT JOIN  DimDate     AS dr ON dr.DateValue = wk.removed
SETTINGS join_use_nulls = 1;
