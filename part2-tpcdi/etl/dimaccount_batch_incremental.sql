-- Real account CDC plus customer-driven cascades. Params batch, batch_date.
DROP TABLE IF EXISTS _bi_account_changed SYNC;
CREATE TABLE _bi_account_changed ENGINE=MergeTree ORDER BY tuple() AS
SELECT s.CA_ID AS AccountID,b.SK_BrokerID,c.SK_CustomerID,
    if(c.Status='Inactive','Inactive',st.ST_NAME) AS Status,s.CA_NAME AS AccountDesc,
    accurateCast(nullIf(s.CA_TAX_ST,''),'Nullable(UInt8)') AS TaxStatus
FROM _bi_account_latest s
INNER JOIN (SELECT * FROM _bi_customer_next WHERE IsCurrent) c ON c.CustomerID=s.CA_C_ID
INNER JOIN (SELECT * FROM DimBroker WHERE IsCurrent) b ON b.BrokerID=s.CA_B_ID
INNER JOIN StatusType st ON st.ST_ID=s.CA_ST_ID
UNION ALL
SELECT a.AccountID,a.SK_BrokerID,n.SK_CustomerID,
    if(n.Status='Inactive','Inactive',a.Status),a.AccountDesc,a.TaxStatus
FROM DimAccount a
INNER JOIN DimCustomer o ON o.SK_CustomerID=a.SK_CustomerID
INNER JOIN (SELECT * FROM _bi_customer_next WHERE IsCurrent) n ON n.CustomerID=o.CustomerID
WHERE a.IsCurrent AND o.CustomerID IN (SELECT CustomerID FROM _bi_customer_changed)
    AND a.AccountID NOT IN (SELECT CA_ID FROM _bi_account_latest);

DROP TABLE IF EXISTS _bi_account_next SYNC;
CREATE TABLE _bi_account_next AS DimAccount;
INSERT INTO _bi_account_next
SELECT a.* REPLACE(
    if(a.IsCurrent AND a.AccountID IN (SELECT AccountID FROM _bi_account_changed),false,a.IsCurrent) AS IsCurrent,
    if(a.IsCurrent AND a.AccountID IN (SELECT AccountID FROM _bi_account_changed),toDate32({batch_date:String}),a.EndDate) AS EndDate)
FROM DimAccount a;
INSERT INTO _bi_account_next
SELECT (SELECT coalesce(max(SK_AccountID),toUInt64(0)) FROM DimAccount)
        +row_number() OVER (ORDER BY AccountID),
    AccountID,SK_BrokerID,SK_CustomerID,Status,AccountDesc,TaxStatus,
    true,{batch:UInt32},toDate32({batch_date:String}),toDate32('9999-12-31')
FROM _bi_account_changed;
