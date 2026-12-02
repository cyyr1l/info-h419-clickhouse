-- Preserve records missing from the current Prospect input and both date-key meanings.
DROP TABLE IF EXISTS _bi_prospect_next SYNC;
CREATE TABLE _bi_prospect_next AS Prospect;
INSERT INTO _bi_prospect_next
SELECT p.AgencyID AS AgencyID, p.SK_RecordDateID AS SK_RecordDateID, p.SK_UpdateDateID AS SK_UpdateDateID, if(p.SourcePresent OR isNotNull(c.Matched)!=o.IsCustomer,{batch:UInt32},p.BatchID) AS BatchID, isNotNull(c.Matched) AS IsCustomer, p.LastName AS LastName, p.FirstName AS FirstName, p.MiddleInitial AS MiddleInitial, p.Gender AS Gender, p.AddressLine1 AS AddressLine1, p.AddressLine2 AS AddressLine2, p.PostalCode AS PostalCode, p.City AS City, p.State AS State, p.Country AS Country, p.Phone AS Phone, p.Income AS Income, p.NumberCars AS NumberCars, p.NumberChildren AS NumberChildren, p.MaritalStatus AS MaritalStatus, p.Age AS Age, p.CreditRating AS CreditRating, p.OwnOrRentFlag AS OwnOrRentFlag, p.Employer AS Employer, p.NumberCreditCards AS NumberCreditCards, p.NetWorth AS NetWorth, p.MarketingNameplate AS MarketingNameplate
FROM _bi_prospect_seed p
LEFT JOIN (SELECT tuple(ifNull(upper(LastName), ''), ifNull(upper(FirstName), ''), ifNull(upper(AddressLine1), ''), ifNull(upper(AddressLine2), ''), ifNull(upper(PostalCode), '')) AS MatchKey,toUInt8(1) AS Matched FROM _bi_customer_next
    WHERE IsCurrent AND Status='Active' GROUP BY MatchKey) c ON c.MatchKey=p.MatchKey
LEFT JOIN Prospect o ON o.AgencyID=p.AgencyID
SETTINGS join_use_nulls=1;
