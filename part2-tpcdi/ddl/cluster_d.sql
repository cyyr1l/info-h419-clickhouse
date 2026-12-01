-- Cluster D tables (role 4): staging for DailyMarket and WatchHistory, FactMarketHistory and FactWatches.
-- Types follow the group rule: SK_T -> UInt64, BatchID -> UInt32, DATE -> Date32, NUM(m,n) -> Decimal(m,n).

-- Staging for Batch1/DailyMarket.txt (historical format, no CDC columns).
CREATE TABLE IF NOT EXISTS stg_DailyMarket
(
    DM_DATE   Date32,
    DM_S_SYMB String,
    DM_CLOSE  Decimal(8, 2),
    DM_HIGH   Decimal(8, 2),
    DM_LOW    Decimal(8, 2),
    DM_VOL    Int64           -- NUM(12), Int64 like SharesOutstanding in DimSecurity
)
ENGINE = MergeTree
ORDER BY (DM_S_SYMB, DM_DATE);

-- Staging for Batch1/WatchHistory.txt (historical format, no CDC columns).
CREATE TABLE IF NOT EXISTS stg_WatchHistory
(
    W_C_ID   UInt64,
    W_S_SYMB String,
    W_DTS    DateTime64(3),  -- DateTime starts in 1970, DateTime64 goes back to 1900
    W_ACTION String          -- 'ACTV' or 'CNCL'
)
ENGINE = MergeTree
ORDER BY (W_C_ID, W_S_SYMB, W_DTS);

-- FactMarketHistory.
CREATE TABLE IF NOT EXISTS FactMarketHistory
(
    SK_SecurityID           UInt64,
    SK_CompanyID            UInt64,
    SK_DateID               UInt64,
    PERatio                 Nullable(Decimal(10, 2)),  -- NULL when the company has no earnings
    Yield                   Decimal(5, 2),
    FiftyTwoWeekHigh        Decimal(8, 2),
    SK_FiftyTwoWeekHighDate UInt64,
    FiftyTwoWeekLow         Decimal(8, 2),
    SK_FiftyTwoWeekLowDate  UInt64,
    ClosePrice              Decimal(8, 2),
    DayHigh                 Decimal(8, 2),
    DayLow                  Decimal(8, 2),
    Volume                  Int64,
    BatchID                 UInt32
)
ENGINE = MergeTree
ORDER BY (SK_SecurityID, SK_DateID);

-- FactWatches (transformation: spec 4.5.12). A cancel (CNCL) in an incremental batch writes the watch again with
-- SK_DateID_DateRemoved and the new BatchID: ReplacingMergeTree keeps the last version, read with FINAL.
CREATE TABLE IF NOT EXISTS FactWatches
(
    SK_CustomerID         UInt64,
    SK_SecurityID         UInt64,
    SK_DateID_DatePlaced  UInt64,
    SK_DateID_DateRemoved Nullable(UInt64),  -- NULL while the watch is active
    BatchID               UInt32
)
ENGINE = ReplacingMergeTree
ORDER BY (SK_CustomerID, SK_SecurityID);
