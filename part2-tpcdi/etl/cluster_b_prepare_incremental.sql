-- Incremental auxiliaries. Never change raw source files or source staging.
-- The single-writer runner reserves all _bi_* tables.
DROP TABLE IF EXISTS _bi_prospect_input SYNC;
CREATE TABLE _bi_prospect_input ENGINE = MergeTree ORDER BY tuple() AS
WITH typed AS
(
    SELECT nullIf(AgencyID, '') AS AgencyID,
        nullIf(LastName, '') AS LastName,
        nullIf(FirstName, '') AS FirstName,
        nullIf(MiddleInitial, '') AS MiddleInitial,
        nullIf(Gender, '') AS Gender,
        nullIf(AddressLine1, '') AS AddressLine1,
        nullIf(AddressLine2, '') AS AddressLine2,
        nullIf(PostalCode, '') AS PostalCode,
        nullIf(City, '') AS City,
        nullIf(State, '') AS State,
        nullIf(Country, '') AS Country,
        nullIf(Phone, '') AS Phone,
        accurateCast(nullIf(Income, ''), 'Nullable(UInt32)') AS Income,
        accurateCast(nullIf(NumberCars, ''), 'Nullable(UInt8)') AS NumberCars,
        accurateCast(nullIf(NumberChildren, ''), 'Nullable(UInt8)') AS NumberChildren,
        nullIf(MaritalStatus, '') AS MaritalStatus,
        accurateCast(nullIf(Age, ''), 'Nullable(UInt16)') AS Age,
        accurateCast(nullIf(CreditRating, ''), 'Nullable(UInt16)') AS CreditRating,
        nullIf(OwnOrRentFlag, '') AS OwnOrRentFlag,
        nullIf(Employer, '') AS Employer,
        accurateCast(nullIf(NumberCreditCards, ''), 'Nullable(UInt8)') AS NumberCreditCards,
        accurateCast(nullIf(NetWorth, ''), 'Nullable(UInt64)') AS NetWorth
    FROM stg_Prospect
)
SELECT *, tuple(ifNull(upper(LastName), ''), ifNull(upper(FirstName), ''), ifNull(upper(AddressLine1), ''), ifNull(upper(AddressLine2), ''), ifNull(upper(PostalCode), '')) AS MatchKey,
    nullIf(arrayStringConcat(arrayFilter(x -> x != '', [
        if(ifNull(NetWorth > 1000000 OR Income > 200000, false), 'HighValue', ''),
        if(ifNull(NumberChildren > 3 OR NumberCreditCards > 5, false), 'Expenses', ''),
        if(ifNull(Age > 45, false), 'Boomer', ''),
        if(ifNull(Income < 50000 OR CreditRating < 600 OR NetWorth < 100000, false), 'MoneyAlert', ''),
        if(ifNull(NumberCars > 3 OR NumberCreditCards > 7, false), 'Spender', ''),
        if(ifNull(Age < 25 AND NetWorth > 1000000, false), 'Inherited', '')
    ]), '+'), '') AS MarketingNameplate
FROM typed;

DROP TABLE IF EXISTS _bi_customer_latest SYNC;
CREATE TABLE _bi_customer_latest ENGINE=MergeTree ORDER BY tuple() AS
WITH grouped AS
(
    SELECT argMax(tuple(CDC_FLAG, CDC_DSN, C_ID, C_TAX_ID, C_ST_ID, C_L_NAME, C_F_NAME, C_M_NAME, C_GNDR, C_TIER, C_DOB, C_ADLINE1, C_ADLINE2, C_ZIPCODE, C_CITY, C_STATE_PROV, C_CTRY, C_CTRY_1, C_AREA_1, C_LOCAL_1, C_EXT_1, C_CTRY_2, C_AREA_2, C_LOCAL_2, C_EXT_2, C_CTRY_3, C_AREA_3, C_LOCAL_3, C_EXT_3, C_EMAIL_1, C_EMAIL_2, C_LCL_TX_ID, C_NAT_TX_ID), CDC_DSN) AS r,
        countIf(CDC_FLAG='I') AS Inserts
    FROM stg_Customer GROUP BY C_ID
)
SELECT r.1 AS CDC_FLAG, r.2 AS CDC_DSN, r.3 AS C_ID, r.4 AS C_TAX_ID, r.5 AS C_ST_ID, r.6 AS C_L_NAME, r.7 AS C_F_NAME, r.8 AS C_M_NAME, r.9 AS C_GNDR, r.10 AS C_TIER, r.11 AS C_DOB, r.12 AS C_ADLINE1, r.13 AS C_ADLINE2, r.14 AS C_ZIPCODE, r.15 AS C_CITY, r.16 AS C_STATE_PROV, r.17 AS C_CTRY, r.18 AS C_CTRY_1, r.19 AS C_AREA_1, r.20 AS C_LOCAL_1, r.21 AS C_EXT_1, r.22 AS C_CTRY_2, r.23 AS C_AREA_2, r.24 AS C_LOCAL_2, r.25 AS C_EXT_2, r.26 AS C_CTRY_3, r.27 AS C_AREA_3, r.28 AS C_LOCAL_3, r.29 AS C_EXT_3, r.30 AS C_EMAIL_1, r.31 AS C_EMAIL_2, r.32 AS C_LCL_TX_ID, r.33 AS C_NAT_TX_ID, Inserts FROM grouped;
DROP TABLE IF EXISTS _bi_account_latest SYNC;
CREATE TABLE _bi_account_latest ENGINE=MergeTree ORDER BY tuple() AS
WITH grouped AS
(
    SELECT argMax(tuple(CDC_FLAG, CDC_DSN, CA_ID, CA_B_ID, CA_C_ID, CA_NAME, CA_TAX_ST, CA_ST_ID), CDC_DSN) AS r,
        countIf(CDC_FLAG='I') AS Inserts
    FROM stg_Account GROUP BY CA_ID
)
SELECT r.1 AS CDC_FLAG, r.2 AS CDC_DSN, r.3 AS CA_ID, r.4 AS CA_B_ID, r.5 AS CA_C_ID, r.6 AS CA_NAME, r.7 AS CA_TAX_ST, r.8 AS CA_ST_ID, Inserts FROM grouped;
DROP TABLE IF EXISTS _bi_prospect_seed SYNC;
CREATE TABLE _bi_prospect_seed ENGINE=MergeTree ORDER BY tuple() AS
SELECT p.AgencyID AS AgencyID,
    d.SK_DateID AS SK_RecordDateID, if(isNull(o.AgencyID) OR tuple(tuple(isNull(p.LastName), ifNull(toString(p.LastName), '')),
        tuple(isNull(p.FirstName), ifNull(toString(p.FirstName), '')),
        tuple(isNull(p.MiddleInitial), ifNull(toString(p.MiddleInitial), '')),
        tuple(isNull(p.Gender), ifNull(toString(p.Gender), '')),
        tuple(isNull(p.AddressLine1), ifNull(toString(p.AddressLine1), '')),
        tuple(isNull(p.AddressLine2), ifNull(toString(p.AddressLine2), '')),
        tuple(isNull(p.PostalCode), ifNull(toString(p.PostalCode), '')),
        tuple(isNull(p.City), ifNull(toString(p.City), '')),
        tuple(isNull(p.State), ifNull(toString(p.State), '')),
        tuple(isNull(p.Country), ifNull(toString(p.Country), '')),
        tuple(isNull(p.Phone), ifNull(toString(p.Phone), '')),
        tuple(isNull(p.Income), ifNull(toString(p.Income), '')),
        tuple(isNull(p.NumberCars), ifNull(toString(p.NumberCars), '')),
        tuple(isNull(p.NumberChildren), ifNull(toString(p.NumberChildren), '')),
        tuple(isNull(p.MaritalStatus), ifNull(toString(p.MaritalStatus), '')),
        tuple(isNull(p.Age), ifNull(toString(p.Age), '')),
        tuple(isNull(p.CreditRating), ifNull(toString(p.CreditRating), '')),
        tuple(isNull(p.OwnOrRentFlag), ifNull(toString(p.OwnOrRentFlag), '')),
        tuple(isNull(p.Employer), ifNull(toString(p.Employer), '')),
        tuple(isNull(p.NumberCreditCards), ifNull(toString(p.NumberCreditCards), '')),
        tuple(isNull(p.NetWorth), ifNull(toString(p.NetWorth), ''))) != tuple(tuple(isNull(o.LastName), ifNull(toString(o.LastName), '')),
        tuple(isNull(o.FirstName), ifNull(toString(o.FirstName), '')),
        tuple(isNull(o.MiddleInitial), ifNull(toString(o.MiddleInitial), '')),
        tuple(isNull(o.Gender), ifNull(toString(o.Gender), '')),
        tuple(isNull(o.AddressLine1), ifNull(toString(o.AddressLine1), '')),
        tuple(isNull(o.AddressLine2), ifNull(toString(o.AddressLine2), '')),
        tuple(isNull(o.PostalCode), ifNull(toString(o.PostalCode), '')),
        tuple(isNull(o.City), ifNull(toString(o.City), '')),
        tuple(isNull(o.State), ifNull(toString(o.State), '')),
        tuple(isNull(o.Country), ifNull(toString(o.Country), '')),
        tuple(isNull(o.Phone), ifNull(toString(o.Phone), '')),
        tuple(isNull(o.Income), ifNull(toString(o.Income), '')),
        tuple(isNull(o.NumberCars), ifNull(toString(o.NumberCars), '')),
        tuple(isNull(o.NumberChildren), ifNull(toString(o.NumberChildren), '')),
        tuple(isNull(o.MaritalStatus), ifNull(toString(o.MaritalStatus), '')),
        tuple(isNull(o.Age), ifNull(toString(o.Age), '')),
        tuple(isNull(o.CreditRating), ifNull(toString(o.CreditRating), '')),
        tuple(isNull(o.OwnOrRentFlag), ifNull(toString(o.OwnOrRentFlag), '')),
        tuple(isNull(o.Employer), ifNull(toString(o.Employer), '')),
        tuple(isNull(o.NumberCreditCards), ifNull(toString(o.NumberCreditCards), '')),
        tuple(isNull(o.NetWorth), ifNull(toString(o.NetWorth), ''))), d.SK_DateID, o.SK_UpdateDateID) AS SK_UpdateDateID,
    {batch:UInt32} AS BatchID,
    false AS IsCustomer, p.LastName AS LastName, p.FirstName AS FirstName, p.MiddleInitial AS MiddleInitial, p.Gender AS Gender, p.AddressLine1 AS AddressLine1, p.AddressLine2 AS AddressLine2, p.PostalCode AS PostalCode, p.City AS City, p.State AS State, p.Country AS Country, p.Phone AS Phone, p.Income AS Income, p.NumberCars AS NumberCars, p.NumberChildren AS NumberChildren, p.MaritalStatus AS MaritalStatus, p.Age AS Age, p.CreditRating AS CreditRating, p.OwnOrRentFlag AS OwnOrRentFlag, p.Employer AS Employer, p.NumberCreditCards AS NumberCreditCards, p.NetWorth AS NetWorth, p.MarketingNameplate AS MarketingNameplate,
    p.MatchKey AS MatchKey, toUInt8(1) AS SourcePresent,
    toUInt8(isNull(o.AgencyID)) AS SourceInserted,
    toUInt8(isNotNull(o.AgencyID) AND tuple(tuple(isNull(p.LastName), ifNull(toString(p.LastName), '')),
        tuple(isNull(p.FirstName), ifNull(toString(p.FirstName), '')),
        tuple(isNull(p.MiddleInitial), ifNull(toString(p.MiddleInitial), '')),
        tuple(isNull(p.Gender), ifNull(toString(p.Gender), '')),
        tuple(isNull(p.AddressLine1), ifNull(toString(p.AddressLine1), '')),
        tuple(isNull(p.AddressLine2), ifNull(toString(p.AddressLine2), '')),
        tuple(isNull(p.PostalCode), ifNull(toString(p.PostalCode), '')),
        tuple(isNull(p.City), ifNull(toString(p.City), '')),
        tuple(isNull(p.State), ifNull(toString(p.State), '')),
        tuple(isNull(p.Country), ifNull(toString(p.Country), '')),
        tuple(isNull(p.Phone), ifNull(toString(p.Phone), '')),
        tuple(isNull(p.Income), ifNull(toString(p.Income), '')),
        tuple(isNull(p.NumberCars), ifNull(toString(p.NumberCars), '')),
        tuple(isNull(p.NumberChildren), ifNull(toString(p.NumberChildren), '')),
        tuple(isNull(p.MaritalStatus), ifNull(toString(p.MaritalStatus), '')),
        tuple(isNull(p.Age), ifNull(toString(p.Age), '')),
        tuple(isNull(p.CreditRating), ifNull(toString(p.CreditRating), '')),
        tuple(isNull(p.OwnOrRentFlag), ifNull(toString(p.OwnOrRentFlag), '')),
        tuple(isNull(p.Employer), ifNull(toString(p.Employer), '')),
        tuple(isNull(p.NumberCreditCards), ifNull(toString(p.NumberCreditCards), '')),
        tuple(isNull(p.NetWorth), ifNull(toString(p.NetWorth), ''))) != tuple(tuple(isNull(o.LastName), ifNull(toString(o.LastName), '')),
        tuple(isNull(o.FirstName), ifNull(toString(o.FirstName), '')),
        tuple(isNull(o.MiddleInitial), ifNull(toString(o.MiddleInitial), '')),
        tuple(isNull(o.Gender), ifNull(toString(o.Gender), '')),
        tuple(isNull(o.AddressLine1), ifNull(toString(o.AddressLine1), '')),
        tuple(isNull(o.AddressLine2), ifNull(toString(o.AddressLine2), '')),
        tuple(isNull(o.PostalCode), ifNull(toString(o.PostalCode), '')),
        tuple(isNull(o.City), ifNull(toString(o.City), '')),
        tuple(isNull(o.State), ifNull(toString(o.State), '')),
        tuple(isNull(o.Country), ifNull(toString(o.Country), '')),
        tuple(isNull(o.Phone), ifNull(toString(o.Phone), '')),
        tuple(isNull(o.Income), ifNull(toString(o.Income), '')),
        tuple(isNull(o.NumberCars), ifNull(toString(o.NumberCars), '')),
        tuple(isNull(o.NumberChildren), ifNull(toString(o.NumberChildren), '')),
        tuple(isNull(o.MaritalStatus), ifNull(toString(o.MaritalStatus), '')),
        tuple(isNull(o.Age), ifNull(toString(o.Age), '')),
        tuple(isNull(o.CreditRating), ifNull(toString(o.CreditRating), '')),
        tuple(isNull(o.OwnOrRentFlag), ifNull(toString(o.OwnOrRentFlag), '')),
        tuple(isNull(o.Employer), ifNull(toString(o.Employer), '')),
        tuple(isNull(o.NumberCreditCards), ifNull(toString(o.NumberCreditCards), '')),
        tuple(isNull(o.NetWorth), ifNull(toString(o.NetWorth), '')))) AS SourceChanged
FROM _bi_prospect_input p
CROSS JOIN (SELECT SK_DateID FROM DimDate WHERE DateValue=toDate32({batch_date:String})) d
LEFT JOIN Prospect o ON o.AgencyID=p.AgencyID
UNION ALL
SELECT o.AgencyID, o.SK_RecordDateID, o.SK_UpdateDateID, o.BatchID, o.IsCustomer, o.LastName, o.FirstName, o.MiddleInitial, o.Gender, o.AddressLine1, o.AddressLine2, o.PostalCode, o.City, o.State, o.Country, o.Phone, o.Income, o.NumberCars, o.NumberChildren, o.MaritalStatus, o.Age, o.CreditRating, o.OwnOrRentFlag, o.Employer, o.NumberCreditCards, o.NetWorth, o.MarketingNameplate, tuple(ifNull(upper(o.LastName), ''), ifNull(upper(o.FirstName), ''), ifNull(upper(o.AddressLine1), ''), ifNull(upper(o.AddressLine2), ''), ifNull(upper(o.PostalCode), '')), toUInt8(0),toUInt8(0),toUInt8(0)
FROM Prospect o WHERE o.AgencyID NOT IN (SELECT AgencyID FROM _bi_prospect_input)
SETTINGS join_use_nulls=1;
DROP TABLE IF EXISTS _bi_customer_base SYNC;
CREATE TABLE _bi_customer_base ENGINE=MergeTree ORDER BY tuple() AS
SELECT s.C_ID AS CustomerID, s.C_TAX_ID AS TaxID, st.ST_NAME AS Status, s.C_L_NAME AS LastName, s.C_F_NAME AS FirstName, s.C_M_NAME AS MiddleInitial, if(upper(ifNull(s.C_GNDR,'')) IN ('M','F'),upper(ifNull(s.C_GNDR,'')),'U') AS Gender, accurateCast(nullIf(s.C_TIER,''),'Nullable(UInt8)') AS Tier, toDate32(s.C_DOB) AS DOB, s.C_ADLINE1 AS AddressLine1, s.C_ADLINE2 AS AddressLine2, s.C_ZIPCODE AS PostalCode, s.C_CITY AS City, s.C_STATE_PROV AS StateProv, s.C_CTRY AS Country, if(isNull(s.C_LOCAL_1),NULL,concat(multiIf(isNotNull(s.C_CTRY_1) AND isNotNull(s.C_AREA_1),concat('+',s.C_CTRY_1,' (',s.C_AREA_1,') '),isNotNull(s.C_AREA_1),concat('(',s.C_AREA_1,') '),''),s.C_LOCAL_1,ifNull(s.C_EXT_1,''))) AS Phone1, if(isNull(s.C_LOCAL_2),NULL,concat(multiIf(isNotNull(s.C_CTRY_2) AND isNotNull(s.C_AREA_2),concat('+',s.C_CTRY_2,' (',s.C_AREA_2,') '),isNotNull(s.C_AREA_2),concat('(',s.C_AREA_2,') '),''),s.C_LOCAL_2,ifNull(s.C_EXT_2,''))) AS Phone2, if(isNull(s.C_LOCAL_3),NULL,concat(multiIf(isNotNull(s.C_CTRY_3) AND isNotNull(s.C_AREA_3),concat('+',s.C_CTRY_3,' (',s.C_AREA_3,') '),isNotNull(s.C_AREA_3),concat('(',s.C_AREA_3,') '),''),s.C_LOCAL_3,ifNull(s.C_EXT_3,''))) AS Phone3, s.C_EMAIL_1 AS Email1, s.C_EMAIL_2 AS Email2, nt.TX_NAME AS NationalTaxRateDesc, nt.TX_RATE AS NationalTaxRate, lt.TX_NAME AS LocalTaxRateDesc, lt.TX_RATE AS LocalTaxRate,toUInt8(1) AS HadCDC
FROM _bi_customer_latest s
LEFT JOIN StatusType st ON st.ST_ID=s.C_ST_ID
LEFT JOIN TaxRate nt ON nt.TX_ID=s.C_NAT_TX_ID
LEFT JOIN TaxRate lt ON lt.TX_ID=s.C_LCL_TX_ID
UNION ALL
SELECT c.CustomerID, c.TaxID, c.Status, c.LastName, c.FirstName, c.MiddleInitial, c.Gender, c.Tier, c.DOB, c.AddressLine1, c.AddressLine2, c.PostalCode, c.City, c.StateProv, c.Country, c.Phone1, c.Phone2, c.Phone3, c.Email1, c.Email2, c.NationalTaxRateDesc, c.NationalTaxRate, c.LocalTaxRateDesc, c.LocalTaxRate,toUInt8(0)
FROM DimCustomer c WHERE c.IsCurrent AND c.CustomerID NOT IN (SELECT C_ID FROM _bi_customer_latest)
SETTINGS join_use_nulls=1;
DROP TABLE IF EXISTS _bi_customer_enriched SYNC;
CREATE TABLE _bi_customer_enriched ENGINE=MergeTree ORDER BY tuple() AS
SELECT c.CustomerID, c.TaxID, c.Status, c.LastName, c.FirstName, c.MiddleInitial, c.Gender, c.Tier, c.DOB, c.AddressLine1, c.AddressLine2, c.PostalCode, c.City, c.StateProv, c.Country, c.Phone1, c.Phone2, c.Phone3, c.Email1, c.Email2, c.NationalTaxRateDesc, c.NationalTaxRate, c.LocalTaxRateDesc, c.LocalTaxRate,
    p.AgencyID AS AgencyID,accurateCast(p.CreditRating,'Nullable(UInt32)') AS CreditRating,
    accurateCast(p.NetWorth,'Nullable(Int64)') AS NetWorth,p.MarketingNameplate AS MarketingNameplate,c.HadCDC
FROM _bi_customer_base c LEFT JOIN _bi_prospect_seed p ON p.MatchKey=tuple(ifNull(upper(c.LastName), ''), ifNull(upper(c.FirstName), ''), ifNull(upper(c.AddressLine1), ''), ifNull(upper(c.AddressLine2), ''), ifNull(upper(c.PostalCode), ''))
SETTINGS join_use_nulls=1;
DROP TABLE IF EXISTS _bi_customer_changed SYNC;
CREATE TABLE _bi_customer_changed ENGINE=MergeTree ORDER BY tuple() AS
SELECT n.CustomerID, n.TaxID, n.Status, n.LastName, n.FirstName, n.MiddleInitial, n.Gender, n.Tier, n.DOB, n.AddressLine1, n.AddressLine2, n.PostalCode, n.City, n.StateProv, n.Country, n.Phone1, n.Phone2, n.Phone3, n.Email1, n.Email2, n.NationalTaxRateDesc, n.NationalTaxRate, n.LocalTaxRateDesc, n.LocalTaxRate, n.AgencyID, n.CreditRating, n.NetWorth, n.MarketingNameplate
FROM _bi_customer_enriched n LEFT JOIN (SELECT * FROM DimCustomer WHERE IsCurrent) o ON n.CustomerID=o.CustomerID
WHERE n.HadCDC=1 OR tuple(tuple(isNull(n.AgencyID), ifNull(toString(n.AgencyID), '')),
        tuple(isNull(n.CreditRating), ifNull(toString(n.CreditRating), '')),
        tuple(isNull(n.NetWorth), ifNull(toString(n.NetWorth), '')),
        tuple(isNull(n.MarketingNameplate), ifNull(toString(n.MarketingNameplate), ''))) != tuple(tuple(isNull(o.AgencyID), ifNull(toString(o.AgencyID), '')),
        tuple(isNull(o.CreditRating), ifNull(toString(o.CreditRating), '')),
        tuple(isNull(o.NetWorth), ifNull(toString(o.NetWorth), '')),
        tuple(isNull(o.MarketingNameplate), ifNull(toString(o.MarketingNameplate), '')))
SETTINGS join_use_nulls=1;
