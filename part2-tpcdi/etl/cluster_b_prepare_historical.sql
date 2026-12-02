-- Batch 1 auxiliaries only. Never change raw source files or source staging.
-- The runner owns these reserved _b_* tables and serializes execution.
DROP TABLE IF EXISTS _b_prospect SYNC;
CREATE TABLE _b_prospect ENGINE = MergeTree ORDER BY tuple() AS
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

-- Reconstruct every customer patch BEFORE consolidating the day. A tuple wraps
-- each Nullable value so explicit empty strings clear it instead of being skipped.
DROP TABLE IF EXISTS _b_customer_events SYNC;
CREATE TABLE _b_customer_events ENGINE = MergeTree ORDER BY (CustomerID, EventTS, ActionSeq) AS
SELECT assumeNotNull(toUInt64(C_ID)) AS CustomerID, ActionSeq, ActionType,
    toDateTime64(replaceOne(ActionTS, 'T', ' '), 3) AS EventTS,
    tupleElement(argMaxIf(tuple(nullIf(C_TAX_ID, '')), tuple(EventTS, ActionSeq), isNotNull(C_TAX_ID)) OVER w, 1) AS C_TAX_ID,
    tupleElement(argMaxIf(tuple(nullIf(C_GNDR, '')), tuple(EventTS, ActionSeq), isNotNull(C_GNDR)) OVER w, 1) AS C_GNDR,
    tupleElement(argMaxIf(tuple(nullIf(C_TIER, '')), tuple(EventTS, ActionSeq), isNotNull(C_TIER)) OVER w, 1) AS C_TIER,
    tupleElement(argMaxIf(tuple(nullIf(C_DOB, '')), tuple(EventTS, ActionSeq), isNotNull(C_DOB)) OVER w, 1) AS C_DOB,
    tupleElement(argMaxIf(tuple(nullIf(C_L_NAME, '')), tuple(EventTS, ActionSeq), isNotNull(C_L_NAME)) OVER w, 1) AS C_L_NAME,
    tupleElement(argMaxIf(tuple(nullIf(C_F_NAME, '')), tuple(EventTS, ActionSeq), isNotNull(C_F_NAME)) OVER w, 1) AS C_F_NAME,
    tupleElement(argMaxIf(tuple(nullIf(C_M_NAME, '')), tuple(EventTS, ActionSeq), isNotNull(C_M_NAME)) OVER w, 1) AS C_M_NAME,
    tupleElement(argMaxIf(tuple(nullIf(C_ADLINE1, '')), tuple(EventTS, ActionSeq), isNotNull(C_ADLINE1)) OVER w, 1) AS C_ADLINE1,
    tupleElement(argMaxIf(tuple(nullIf(C_ADLINE2, '')), tuple(EventTS, ActionSeq), isNotNull(C_ADLINE2)) OVER w, 1) AS C_ADLINE2,
    tupleElement(argMaxIf(tuple(nullIf(C_ZIPCODE, '')), tuple(EventTS, ActionSeq), isNotNull(C_ZIPCODE)) OVER w, 1) AS C_ZIPCODE,
    tupleElement(argMaxIf(tuple(nullIf(C_CITY, '')), tuple(EventTS, ActionSeq), isNotNull(C_CITY)) OVER w, 1) AS C_CITY,
    tupleElement(argMaxIf(tuple(nullIf(C_STATE_PROV, '')), tuple(EventTS, ActionSeq), isNotNull(C_STATE_PROV)) OVER w, 1) AS C_STATE_PROV,
    tupleElement(argMaxIf(tuple(nullIf(C_CTRY, '')), tuple(EventTS, ActionSeq), isNotNull(C_CTRY)) OVER w, 1) AS C_CTRY,
    tupleElement(argMaxIf(tuple(nullIf(C_PRIM_EMAIL, '')), tuple(EventTS, ActionSeq), isNotNull(C_PRIM_EMAIL)) OVER w, 1) AS C_PRIM_EMAIL,
    tupleElement(argMaxIf(tuple(nullIf(C_ALT_EMAIL, '')), tuple(EventTS, ActionSeq), isNotNull(C_ALT_EMAIL)) OVER w, 1) AS C_ALT_EMAIL,
    tupleElement(argMaxIf(tuple(nullIf(C_PHONE_1_C_CTRY_CODE, '')), tuple(EventTS, ActionSeq), isNotNull(C_PHONE_1_C_CTRY_CODE)) OVER w, 1) AS C_PHONE_1_C_CTRY_CODE,
    tupleElement(argMaxIf(tuple(nullIf(C_PHONE_1_C_AREA_CODE, '')), tuple(EventTS, ActionSeq), isNotNull(C_PHONE_1_C_AREA_CODE)) OVER w, 1) AS C_PHONE_1_C_AREA_CODE,
    tupleElement(argMaxIf(tuple(nullIf(C_PHONE_1_C_LOCAL, '')), tuple(EventTS, ActionSeq), isNotNull(C_PHONE_1_C_LOCAL)) OVER w, 1) AS C_PHONE_1_C_LOCAL,
    tupleElement(argMaxIf(tuple(nullIf(C_PHONE_1_C_EXT, '')), tuple(EventTS, ActionSeq), isNotNull(C_PHONE_1_C_EXT)) OVER w, 1) AS C_PHONE_1_C_EXT,
    tupleElement(argMaxIf(tuple(nullIf(C_PHONE_2_C_CTRY_CODE, '')), tuple(EventTS, ActionSeq), isNotNull(C_PHONE_2_C_CTRY_CODE)) OVER w, 1) AS C_PHONE_2_C_CTRY_CODE,
    tupleElement(argMaxIf(tuple(nullIf(C_PHONE_2_C_AREA_CODE, '')), tuple(EventTS, ActionSeq), isNotNull(C_PHONE_2_C_AREA_CODE)) OVER w, 1) AS C_PHONE_2_C_AREA_CODE,
    tupleElement(argMaxIf(tuple(nullIf(C_PHONE_2_C_LOCAL, '')), tuple(EventTS, ActionSeq), isNotNull(C_PHONE_2_C_LOCAL)) OVER w, 1) AS C_PHONE_2_C_LOCAL,
    tupleElement(argMaxIf(tuple(nullIf(C_PHONE_2_C_EXT, '')), tuple(EventTS, ActionSeq), isNotNull(C_PHONE_2_C_EXT)) OVER w, 1) AS C_PHONE_2_C_EXT,
    tupleElement(argMaxIf(tuple(nullIf(C_PHONE_3_C_CTRY_CODE, '')), tuple(EventTS, ActionSeq), isNotNull(C_PHONE_3_C_CTRY_CODE)) OVER w, 1) AS C_PHONE_3_C_CTRY_CODE,
    tupleElement(argMaxIf(tuple(nullIf(C_PHONE_3_C_AREA_CODE, '')), tuple(EventTS, ActionSeq), isNotNull(C_PHONE_3_C_AREA_CODE)) OVER w, 1) AS C_PHONE_3_C_AREA_CODE,
    tupleElement(argMaxIf(tuple(nullIf(C_PHONE_3_C_LOCAL, '')), tuple(EventTS, ActionSeq), isNotNull(C_PHONE_3_C_LOCAL)) OVER w, 1) AS C_PHONE_3_C_LOCAL,
    tupleElement(argMaxIf(tuple(nullIf(C_PHONE_3_C_EXT, '')), tuple(EventTS, ActionSeq), isNotNull(C_PHONE_3_C_EXT)) OVER w, 1) AS C_PHONE_3_C_EXT,
    tupleElement(argMaxIf(tuple(nullIf(C_LCL_TX_ID, '')), tuple(EventTS, ActionSeq), isNotNull(C_LCL_TX_ID)) OVER w, 1) AS C_LCL_TX_ID,
    tupleElement(argMaxIf(tuple(nullIf(C_NAT_TX_ID, '')), tuple(EventTS, ActionSeq), isNotNull(C_NAT_TX_ID)) OVER w, 1) AS C_NAT_TX_ID,
    if(max(ActionType = 'INACT') OVER w, 'Inactive', 'Active') AS Status
FROM stg_CustomerMgmt
WHERE ActionType IN ('NEW', 'UPDCUST', 'INACT')
WINDOW w AS (PARTITION BY C_ID ORDER BY EventTS, ActionSeq
    ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW);

DROP TABLE IF EXISTS _b_customer_daily SYNC;
CREATE TABLE _b_customer_daily ENGINE = MergeTree ORDER BY (CustomerID, EffectiveDate) AS
SELECT *, toDate32(EventTS) AS EffectiveDate
FROM _b_customer_events
QUALIFY row_number() OVER (PARTITION BY CustomerID, toDate32(EventTS)
    ORDER BY EventTS DESC, ActionSeq DESC) = 1;

DROP TABLE IF EXISTS _b_customer_periods SYNC;
CREATE TABLE _b_customer_periods ENGINE = MergeTree ORDER BY (CustomerID, EffectiveDate) AS
SELECT *, leadInFrame(EffectiveDate, 1, toDate32('9999-12-31')) OVER
    (PARTITION BY CustomerID ORDER BY EffectiveDate
     ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) AS EndDate
FROM _b_customer_daily;

DROP TABLE IF EXISTS _b_account_events SYNC;
CREATE TABLE _b_account_events ENGINE = MergeTree ORDER BY (AccountID, EventTS, ActionSeq) AS
SELECT assumeNotNull(toUInt64(CA_ID)) AS AccountID, ActionSeq, ActionType,
    toDateTime64(replaceOne(ActionTS, 'T', ' '), 3) AS EventTS,
    tupleElement(argMaxIf(tuple(nullIf(C_ID, '')), tuple(EventTS, ActionSeq), isNotNull(C_ID)) OVER w, 1) AS CustomerIDRaw,
    tupleElement(argMaxIf(tuple(nullIf(CA_B_ID, '')), tuple(EventTS, ActionSeq), isNotNull(CA_B_ID)) OVER w, 1) AS BrokerIDRaw,
    tupleElement(argMaxIf(tuple(nullIf(CA_NAME, '')), tuple(EventTS, ActionSeq), isNotNull(CA_NAME)) OVER w, 1) AS AccountDesc,
    tupleElement(argMaxIf(tuple(nullIf(CA_TAX_ST, '')), tuple(EventTS, ActionSeq), isNotNull(CA_TAX_ST)) OVER w, 1) AS TaxStatusRaw,
    if(max(ActionType = 'CLOSEACCT') OVER w, 'Inactive', 'Active') AS Status
FROM stg_CustomerMgmt
WHERE ActionType IN ('NEW', 'ADDACCT', 'UPDACCT', 'CLOSEACCT')
WINDOW w AS (PARTITION BY CA_ID ORDER BY EventTS, ActionSeq
    ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW);

DROP TABLE IF EXISTS _b_account_daily SYNC;
CREATE TABLE _b_account_daily ENGINE = MergeTree ORDER BY (AccountID, EffectiveDate) AS
SELECT *, toDate32(EventTS) AS EffectiveDate
FROM _b_account_events
QUALIFY row_number() OVER (PARTITION BY AccountID, toDate32(EventTS)
    ORDER BY EventTS DESC, ActionSeq DESC) = 1;

DROP TABLE IF EXISTS _b_account_periods SYNC;
CREATE TABLE _b_account_periods ENGINE = MergeTree ORDER BY (AccountID, EffectiveDate) AS
SELECT *, leadInFrame(EffectiveDate, 1, toDate32('9999-12-31')) OVER
    (PARTITION BY AccountID ORDER BY EffectiveDate
     ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) AS EndDate
FROM _b_account_daily;
