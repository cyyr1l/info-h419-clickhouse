-- Real Batch 1 account history. Kept separate from the sample-state prototype.
-- Intersect own-account periods with ALL customer periods, including inactive ones.
-- Each referenced customer version fully contains the resulting account version.
INSERT INTO DimAccount
    (SK_AccountID, AccountID, SK_BrokerID, SK_CustomerID, Status, AccountDesc,
     TaxStatus, IsCurrent, BatchID, EffectiveDate, EndDate)
WITH intersections AS
(
    SELECT a.AccountID, b.SK_BrokerID, c.SK_CustomerID,
        if(a.Status = 'Inactive' OR c.Status = 'Inactive', 'Inactive', 'Active') AS Status,
        a.AccountDesc, accurateCast(a.TaxStatusRaw, 'Nullable(UInt8)') AS TaxStatus,
        greatest(a.EffectiveDate, c.EffectiveDate) AS EffectiveDate,
        least(a.EndDate, c.EndDate) AS EndDate
    FROM _b_account_periods AS a
    INNER JOIN DimCustomer AS c ON c.CustomerID = toUInt64(a.CustomerIDRaw)
    INNER JOIN DimBroker AS b ON b.BrokerID = toUInt64(a.BrokerIDRaw)
    WHERE a.EffectiveDate < c.EndDate AND c.EffectiveDate < a.EndDate
      AND b.EffectiveDate <= greatest(a.EffectiveDate, c.EffectiveDate)
      AND least(a.EndDate, c.EndDate) <= b.EndDate
)
SELECT row_number() OVER (ORDER BY AccountID, EffectiveDate), AccountID, SK_BrokerID,
    SK_CustomerID, Status, AccountDesc, TaxStatus, EndDate = toDate32('9999-12-31'),
    toUInt32(1), EffectiveDate, EndDate
FROM intersections
SETTINGS query_plan_join_swap_table = false;
