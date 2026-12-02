-- Incremental update of FactWatches (spec 4.6.11). Run in the DW database after DimCustomer and DimSecurity
-- of the batch are loaded.
-- Parameters {batch_dir:String} (the batch folder relative to ClickHouse's user_files, e.g.
-- data/tpcdi/sf10/Batch2) and {batch:UInt32} (2 or 3).

-- 1. Staging: Batch2/3 WatchHistory.txt has two CDC columns in front (CDC_FLAG is always 'I').
TRUNCATE TABLE stg_WatchHistory;
INSERT INTO stg_WatchHistory
SELECT W_C_ID, W_S_SYMB, W_DTS, W_ACTION
FROM file(concat({batch_dir:String}, '/WatchHistory.txt'), 'CSV',
          'CDC_FLAG String, CDC_DSN UInt64, W_C_ID UInt64, W_S_SYMB String, W_DTS DateTime64(3), W_ACTION String')
SETTINGS format_csv_delimiter = '|';

-- 2. New watches: the (customer, symbol) pairs with an ACTV in this batch. Same rules as the Historical
-- Load, including a CNCL of the same pair later in the batch.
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
    dp.SK_DateID       AS SK_DateID_DatePlaced,
    dr.SK_DateID       AS SK_DateID_DateRemoved,
    {batch:UInt32}     AS BatchID
FROM wk
INNER JOIN DimCustomer AS c ON c.CustomerID = wk.W_C_ID   AND c.EffectiveDate <= wk.cust_date AND wk.cust_date < c.EndDate
INNER JOIN DimSecurity AS s ON s.Symbol     = wk.W_S_SYMB AND s.EffectiveDate <= wk.sec_date  AND wk.sec_date  < s.EndDate
INNER JOIN DimDate     AS dp ON dp.DateValue = wk.placed
LEFT JOIN  DimDate     AS dr ON dr.DateValue = wk.removed
SETTINGS join_use_nulls = 1;

-- 3. Cancels of watches placed in an earlier batch (pairs with a CNCL and no ACTV in this batch).
-- The existing row is found through the natural keys (all DimCustomer versions -> CustomerID,
-- DimSecurity -> Symbol), not through the current surrogate keys: the customer may have a new
-- SK_CustomerID since the ACTV. The row is written again with the same (SK_CustomerID, SK_SecurityID),
-- the ReplacingMergeTree key, so it replaces the old one. BatchID is the new batch (spec 4.6.11.4).
INSERT INTO FactWatches
WITH
    cncl AS (
        SELECT W_C_ID, W_S_SYMB, toDate32(max(W_DTS)) AS removed
        FROM stg_WatchHistory
        GROUP BY W_C_ID, W_S_SYMB
        HAVING countIf(W_ACTION = 'ACTV') = 0
    ),
    cust_keys AS (SELECT DISTINCT SK_CustomerID, CustomerID FROM DimCustomer),
    sec_keys  AS (SELECT DISTINCT SK_SecurityID, Symbol     FROM DimSecurity),
    open_watches AS (
        SELECT fw.SK_CustomerID AS SK_CustomerID, fw.SK_SecurityID AS SK_SecurityID,
               fw.SK_DateID_DatePlaced AS SK_DateID_DatePlaced, ck.CustomerID AS CustomerID, sk.Symbol AS Symbol
        FROM FactWatches AS fw FINAL
        INNER JOIN cust_keys AS ck ON ck.SK_CustomerID = fw.SK_CustomerID
        INNER JOIN sec_keys  AS sk ON sk.SK_SecurityID = fw.SK_SecurityID
        WHERE fw.SK_DateID_DateRemoved IS NULL
    )
SELECT
    o.SK_CustomerID,
    o.SK_SecurityID,
    o.SK_DateID_DatePlaced,
    d.SK_DateID        AS SK_DateID_DateRemoved,
    {batch:UInt32}     AS BatchID
FROM cncl
INNER JOIN open_watches AS o ON o.CustomerID = cncl.W_C_ID AND o.Symbol = cncl.W_S_SYMB
INNER JOIN DimDate      AS d ON d.DateValue  = cncl.removed;
