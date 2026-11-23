-- Batch 1 customer states, SCD2 dates and latest-version-only demographics.
-- PRECONDITION: the runner has rejected missing required fields and lookup misses.
INSERT INTO DimCustomer (SK_CustomerID, CustomerID, TaxID, Status, LastName, FirstName, MiddleInitial, Gender, Tier, DOB, AddressLine1, AddressLine2, PostalCode, City, StateProv, Country, Phone1, Phone2, Phone3, Email1, Email2, NationalTaxRateDesc, NationalTaxRate, LocalTaxRateDesc, LocalTaxRate, AgencyID, CreditRating, NetWorth, MarketingNameplate, IsCurrent, BatchID, EffectiveDate, EndDate)
SELECT row_number() OVER (ORDER BY c.CustomerID, c.EffectiveDate), c.CustomerID,
    c.C_TAX_ID, c.Status, c.C_L_NAME AS LastName, c.C_F_NAME AS FirstName, c.C_M_NAME,
    if(isNull(c.C_GNDR), NULL, if(upper(c.C_GNDR) IN ('M','F'), upper(c.C_GNDR), 'U')),
    accurateCast(c.C_TIER, 'Nullable(UInt8)'), toDate32(c.C_DOB),
    c.C_ADLINE1 AS AddressLine1, c.C_ADLINE2 AS AddressLine2, c.C_ZIPCODE AS PostalCode,
    c.C_CITY, c.C_STATE_PROV, c.C_CTRY,
    if(isNull(c.C_PHONE_1_C_LOCAL), NULL,
        concat(multiIf(isNotNull(c.C_PHONE_1_C_AREA_CODE) AND isNotNull(c.C_PHONE_1_C_CTRY_CODE), concat('+', c.C_PHONE_1_C_CTRY_CODE, ' (', c.C_PHONE_1_C_AREA_CODE, ') '),
                       isNotNull(c.C_PHONE_1_C_AREA_CODE), concat('(', c.C_PHONE_1_C_AREA_CODE, ') '), ''),
               c.C_PHONE_1_C_LOCAL, ifNull(c.C_PHONE_1_C_EXT, ''))) AS Phone1,
    if(isNull(c.C_PHONE_2_C_LOCAL), NULL,
        concat(multiIf(isNotNull(c.C_PHONE_2_C_AREA_CODE) AND isNotNull(c.C_PHONE_2_C_CTRY_CODE), concat('+', c.C_PHONE_2_C_CTRY_CODE, ' (', c.C_PHONE_2_C_AREA_CODE, ') '),
                       isNotNull(c.C_PHONE_2_C_AREA_CODE), concat('(', c.C_PHONE_2_C_AREA_CODE, ') '), ''),
               c.C_PHONE_2_C_LOCAL, ifNull(c.C_PHONE_2_C_EXT, ''))) AS Phone2,
    if(isNull(c.C_PHONE_3_C_LOCAL), NULL,
        concat(multiIf(isNotNull(c.C_PHONE_3_C_AREA_CODE) AND isNotNull(c.C_PHONE_3_C_CTRY_CODE), concat('+', c.C_PHONE_3_C_CTRY_CODE, ' (', c.C_PHONE_3_C_AREA_CODE, ') '),
                       isNotNull(c.C_PHONE_3_C_AREA_CODE), concat('(', c.C_PHONE_3_C_AREA_CODE, ') '), ''),
               c.C_PHONE_3_C_LOCAL, ifNull(c.C_PHONE_3_C_EXT, ''))) AS Phone3,
    c.C_PRIM_EMAIL, c.C_ALT_EMAIL,
    nt.TX_NAME, nt.TX_RATE, lt.TX_NAME, lt.TX_RATE,
    if(c.EndDate = toDate32('9999-12-31'), p.AgencyID, NULL),
    if(c.EndDate = toDate32('9999-12-31'), accurateCast(p.CreditRating, 'Nullable(UInt32)'), NULL),
    if(c.EndDate = toDate32('9999-12-31'), accurateCast(p.NetWorth, 'Nullable(Int64)'), NULL),
    if(c.EndDate = toDate32('9999-12-31'), p.MarketingNameplate, NULL),
    c.EndDate = toDate32('9999-12-31'), toUInt32(1), c.EffectiveDate, c.EndDate
FROM _b_customer_periods AS c
LEFT JOIN TaxRate AS nt ON nt.TX_ID = c.C_NAT_TX_ID
LEFT JOIN TaxRate AS lt ON lt.TX_ID = c.C_LCL_TX_ID
LEFT JOIN _b_prospect AS p ON p.MatchKey = tuple(ifNull(upper(c.C_L_NAME), ''), ifNull(upper(c.C_F_NAME), ''), ifNull(upper(c.C_ADLINE1), ''), ifNull(upper(c.C_ADLINE2), ''), ifNull(upper(c.C_ZIPCODE), ''))
SETTINGS join_use_nulls = 1, query_plan_join_swap_table = false;
