-- FactHoldings, Incremental Update (4.6.9): append one row per HoldingHistory row of the batch.
-- Parameter {batch:UInt32}: 2 or 3.
-- Same rules as the Historical Load: the keys, the price and the date and time come from the
-- current trade (HH_T_ID) in DimTrade, read with FINAL. 4.6.9.2 says SK_DateID and SK_TimeID come
-- "from DimTrade". As in 4.5.10.2, they are its close date and time, which the audit test
-- 'FactHoldings CurrentTradeID' checks.
-- Needs DimTrade of the same batch: every HH_T_ID completes in this batch's Trade.txt (SF 10).
-- The CAST to UInt64 fails loudly if a current trade has no close date.

INSERT INTO FactHoldings (TradeID, CurrentTradeID, SK_CustomerID, SK_AccountID, SK_SecurityID,
    SK_CompanyID, SK_DateID, SK_TimeID, CurrentPrice, CurrentHolding, BatchID)
SELECT hh.HH_H_T_ID, hh.HH_T_ID, t.SK_CustomerID, t.SK_AccountID, t.SK_SecurityID, t.SK_CompanyID,
    CAST(t.SK_CloseDateID AS UInt64), CAST(t.SK_CloseTimeID AS UInt64),
    t.TradePrice, hh.HH_AFTER_QTY, {batch:UInt32}
FROM stg_HoldingHistory AS hh
INNER JOIN
(
    -- Only the current trades of this batch; the IN on TradeID uses the sorting key.
    SELECT TradeID, SK_CustomerID, SK_AccountID, SK_SecurityID, SK_CompanyID,
        SK_CloseDateID, SK_CloseTimeID, TradePrice
    FROM DimTrade FINAL
    WHERE TradeID IN (SELECT HH_T_ID FROM stg_HoldingHistory)
) AS t ON t.TradeID = hh.HH_T_ID;
