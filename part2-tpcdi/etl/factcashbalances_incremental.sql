-- FactCashBalances, Incremental Update (4.6.8): one row per account with cash transactions in the
-- batch (a batch is one day).
-- Parameters {batch:UInt32} (2 or 3) and {batch_date:String} (BatchDate.txt of the batch, e.g.
-- 2017-07-08), as for cluster B's DimAccount update.
-- Needs, earlier in the same phase: the DimAccount update of the batch (cluster B).
-- Cash = the account's latest Cash + the sum of the batch's transactions (0 without a previous row).
-- The latest Cash is searched under every surrogate key of the AccountID, because the account may
-- have a new key since its last transaction (note of 4.6.8.2).
-- The batch date is CROSS JOINed: if DimDate has no such date, nothing is inserted and the row count
-- check fails, instead of a silent 0 key.

INSERT INTO FactCashBalances (SK_CustomerID, SK_AccountID, SK_DateID, Cash, BatchID)
WITH batch AS
(
    SELECT CT_CA_ID AS AccountID, sum(CT_AMT) AS Amount
    FROM stg_CashTransaction
    GROUP BY CT_CA_ID
),
previous AS
(
    -- Only the rows of the accounts in this batch; the IN on SK_AccountID uses the sorting key.
    SELECT a.AccountID AS AccountID, argMax(f.Cash, d.DateValue) AS Cash
    FROM FactCashBalances AS f
    INNER JOIN DimAccount AS a ON a.SK_AccountID = f.SK_AccountID
    INNER JOIN DimDate AS d ON d.SK_DateID = f.SK_DateID
    WHERE f.SK_AccountID IN (SELECT SK_AccountID FROM DimAccount WHERE AccountID IN (SELECT AccountID FROM batch))
    GROUP BY a.AccountID
)
SELECT a.SK_CustomerID, a.SK_AccountID, d.SK_DateID,
    CAST(coalesce(p.Cash, toDecimal128(0, 2)) + b.Amount AS Decimal(15, 2)),
    {batch:UInt32}
FROM batch AS b
INNER JOIN (SELECT AccountID, SK_AccountID, SK_CustomerID FROM DimAccount WHERE IsCurrent) AS a
    ON a.AccountID = b.AccountID
LEFT JOIN previous AS p ON p.AccountID = b.AccountID
CROSS JOIN (SELECT SK_DateID FROM DimDate WHERE DateValue = toDate32({batch_date:String})) AS d
SETTINGS join_use_nulls = 1;
