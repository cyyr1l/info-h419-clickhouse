-- DimTrade, Incremental Update (4.6.7): one new row per trade of stg_Trade.
-- Parameter {batch:UInt32}: 2 or 3.
-- Needs, earlier in the same phase: the DimAccount update of the batch (cluster B). DimSecurity
-- does not change in the incremental batches (4.6.6.1).
-- DimTrade is a ReplacingMergeTree without a version column: inserting the complete new row of a
-- TradeID replaces the old one, and every reader uses FINAL.
-- A trade often has several rows in one batch (I, then U), in CDC_DSN order, so the rows of each
-- trade are first collapsed into its latest state.
-- - A new trade (it has an 'I' row): the create date and time come from the T_DTS of that row,
--   the dimension keys from the current DimSecurity and DimAccount rows (IsCurrent).
-- - An update of an older trade: the create date and time and the dimension keys are kept from
--   its current DimTrade row (4.6.7.2: they reference the dimension rows current when the trade
--   was first seen, and are not updated when the trade closes).
-- - The close date and time come from T_DTS when the latest status is CMPT or CNCL.
-- - BatchID is the batch of the latest change. Clause 4.6.7.2 says "at the time the record is
--   initially created", but the audit test 'DimTrade date check' requires the close date of a
--   BatchID 1 row to lie in Batch1. 429 trades of Batch1 close in Batch2 at SF 10, so they must
--   carry BatchID 2 (the test also lets a 'Limit' trade with BatchID 2 or 3 keep an older create
--   date, which only happens when the BatchID follows the update).
-- Mandatory lookups are INNER joins, as in the Historical Load: a failed lookup drops the trade
-- and the row count no longer matches T_NEW.

INSERT INTO DimTrade (TradeID, SK_BrokerID, SK_CreateDateID, SK_CreateTimeID, SK_CloseDateID,
    SK_CloseTimeID, Status, Type, CashFlag, SK_SecurityID, SK_CompanyID, Quantity, BidPrice,
    SK_CustomerID, SK_AccountID, ExecutedBy, TradePrice, Fee, Commission, Tax, BatchID)
WITH latest AS
(
    -- argMax over a tuple: a tuple is never NULL, so rows with NULL prices are not skipped.
    SELECT T_ID,
        argMax(tuple(T_DTS, T_ST_ID, T_TT_ID, T_IS_CASH, T_S_SYMB, T_QTY, T_BID_PRICE, T_CA_ID,
                     T_EXEC_NAME, T_TRADE_PRICE, T_CHRG, T_COMM, T_TAX), CDC_DSN) AS r,
        minIfOrNull(T_DTS, CDC_FLAG = 'I') AS create_ts
    FROM stg_Trade
    GROUP BY T_ID
),
trades AS
(
    SELECT T_ID, create_ts,
        if(r.2 IN ('CMPT', 'CNCL'), r.1, NULL) AS close_ts,
        r.2 AS T_ST_ID, r.3 AS T_TT_ID, r.4 AS T_IS_CASH, r.5 AS T_S_SYMB, r.6 AS T_QTY,
        r.7 AS T_BID_PRICE, r.8 AS T_CA_ID, r.9 AS T_EXEC_NAME, r.10 AS T_TRADE_PRICE,
        r.11 AS T_CHRG, r.12 AS T_COMM, r.13 AS T_TAX
    FROM latest
),
created AS
(
    -- The kept columns: from the dimensions for a new trade, from DimTrade for an older one.
    SELECT t.T_ID AS TradeID, toNullable(a.SK_BrokerID) AS SK_BrokerID,
        cd.SK_DateID AS SK_CreateDateID, ct.SK_TimeID AS SK_CreateTimeID,
        s.SK_SecurityID AS SK_SecurityID, s.SK_CompanyID AS SK_CompanyID,
        a.SK_CustomerID AS SK_CustomerID, a.SK_AccountID AS SK_AccountID
    FROM trades AS t
    INNER JOIN DimDate AS cd ON cd.DateValue = toDate32(t.create_ts)
    INNER JOIN DimTime AS ct ON ct.TimeValue = toTime64(toStartOfSecond(t.create_ts), 3)
    INNER JOIN (SELECT Symbol, SK_SecurityID, SK_CompanyID FROM DimSecurity WHERE IsCurrent) AS s
        ON s.Symbol = t.T_S_SYMB
    INNER JOIN (SELECT AccountID, SK_AccountID, SK_CustomerID, SK_BrokerID FROM DimAccount WHERE IsCurrent) AS a
        ON a.AccountID = t.T_CA_ID
    WHERE t.create_ts IS NOT NULL
    UNION ALL
    SELECT TradeID, SK_BrokerID, SK_CreateDateID, SK_CreateTimeID, SK_SecurityID, SK_CompanyID,
        SK_CustomerID, SK_AccountID
    FROM DimTrade FINAL
    WHERE TradeID IN (SELECT T_ID FROM trades WHERE create_ts IS NULL)
)
SELECT t.T_ID, k.SK_BrokerID, k.SK_CreateDateID, k.SK_CreateTimeID,
    xd.SK_DateID, xt.SK_TimeID,
    st.ST_NAME, tt.TT_NAME, t.T_IS_CASH,
    k.SK_SecurityID, k.SK_CompanyID,
    t.T_QTY, t.T_BID_PRICE,
    k.SK_CustomerID, k.SK_AccountID,
    t.T_EXEC_NAME, t.T_TRADE_PRICE, t.T_CHRG, t.T_COMM, t.T_TAX,
    {batch:UInt32}
FROM trades AS t
INNER JOIN created AS k ON k.TradeID = t.T_ID
INNER JOIN StatusType AS st ON st.ST_ID = t.T_ST_ID
INNER JOIN TradeType AS tt ON tt.TT_ID = t.T_TT_ID
LEFT JOIN DimDate AS xd ON xd.DateValue = toDate32(t.close_ts)
LEFT JOIN DimTime AS xt ON xt.TimeValue = toTime64(toStartOfSecond(t.close_ts), 3)
SETTINGS join_use_nulls = 1;

-- Alerts (4.6.7.3, 4.6.7.4). Only the CMPT row of a trade has a commission and a fee, so testing
-- every staged row gives at most one alert of each kind per trade, as in the Historical Load.
INSERT INTO DImessages (MessageDateAndTime, BatchID, MessageSource, MessageText, MessageType, MessageData)
SELECT now64(3), {batch:UInt32}, 'DimTrade', 'Invalid trade commission', 'Alert',
    concat('T_ID = ', toString(T_ID), ', T_COMM = ', toString(T_COMM))
FROM stg_Trade
WHERE T_COMM IS NOT NULL AND T_COMM > T_TRADE_PRICE * T_QTY
UNION ALL
SELECT now64(3), {batch:UInt32}, 'DimTrade', 'Invalid trade fee', 'Alert',
    concat('T_ID = ', toString(T_ID), ', T_CHRG = ', toString(T_CHRG))
FROM stg_Trade
WHERE T_CHRG IS NOT NULL AND T_CHRG > T_TRADE_PRICE * T_QTY;
