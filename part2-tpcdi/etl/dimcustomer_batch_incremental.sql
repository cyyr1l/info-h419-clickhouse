-- Params: batch UInt32, batch_date String. Build before publication.
DROP TABLE IF EXISTS _bi_customer_next SYNC;
CREATE TABLE _bi_customer_next AS DimCustomer;
INSERT INTO _bi_customer_next
SELECT c.* REPLACE(
    if(c.IsCurrent AND c.CustomerID IN (SELECT CustomerID FROM _bi_customer_changed),false,c.IsCurrent) AS IsCurrent,
    if(c.IsCurrent AND c.CustomerID IN (SELECT CustomerID FROM _bi_customer_changed),toDate32({batch_date:String}),c.EndDate) AS EndDate)
FROM DimCustomer c;
INSERT INTO _bi_customer_next
SELECT (SELECT coalesce(max(SK_CustomerID),toUInt64(0)) FROM DimCustomer)
        +row_number() OVER (ORDER BY CustomerID),
    CustomerID, TaxID, Status, LastName, FirstName, MiddleInitial, Gender, Tier, DOB, AddressLine1, AddressLine2, PostalCode, City, StateProv, Country, Phone1, Phone2, Phone3, Email1, Email2, NationalTaxRateDesc, NationalTaxRate, LocalTaxRateDesc, LocalTaxRate, AgencyID, CreditRating, NetWorth, MarketingNameplate,true,{batch:UInt32},toDate32({batch_date:String}),toDate32('9999-12-31')
FROM _bi_customer_changed;
