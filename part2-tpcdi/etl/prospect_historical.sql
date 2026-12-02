-- Batch 1 Prospect snapshot. Enrichment uses _b_prospect before DimCustomer,
-- but IsCustomer is computed only AFTER customer history has been completed.
INSERT INTO Prospect
SELECT p.AgencyID, d.SK_DateID, d.SK_DateID, toUInt32(1),
    isNotNull(c.Matched) AS IsCustomer,
    p.LastName, p.FirstName, p.MiddleInitial, p.Gender, p.AddressLine1, p.AddressLine2, p.PostalCode, p.City, p.State, p.Country, p.Phone, p.Income, p.NumberCars, p.NumberChildren, p.MaritalStatus, p.Age, p.CreditRating, p.OwnOrRentFlag, p.Employer, p.NumberCreditCards, p.NetWorth, p.MarketingNameplate
FROM _b_prospect AS p
CROSS JOIN (SELECT SK_DateID FROM DimDate WHERE DateValue = toDate32({batch_date:String})) AS d
LEFT JOIN
(
    SELECT tuple(ifNull(upper(LastName), ''), ifNull(upper(FirstName), ''), ifNull(upper(AddressLine1), ''), ifNull(upper(AddressLine2), ''), ifNull(upper(PostalCode), '')) AS MatchKey, toUInt8(1) AS Matched
    FROM DimCustomer WHERE IsCurrent AND Status = 'Active'
    GROUP BY MatchKey
) AS c ON c.MatchKey = p.MatchKey
SETTINGS join_use_nulls = 1, query_plan_join_swap_table = false;

INSERT INTO DImessages
    (MessageDateAndTime, BatchID, MessageSource, MessageText, MessageType, MessageData)
SELECT now64(3), toUInt32(1), 'Prospect', 'Inserted rows', 'Status', toString(count())
FROM Prospect;
