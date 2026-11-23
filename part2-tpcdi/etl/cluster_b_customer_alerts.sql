-- Alerts refer to consolidated daily customer versions, including inherited values.
-- Required text/case and MessageData layout are from TPC-DI 4.5.4.4-5.
INSERT INTO DImessages
    (MessageDateAndTime, BatchID, MessageSource, MessageText, MessageType, MessageData)
SELECT now64(3), toUInt32(1), 'DimCustomer', 'Invalid customer tier', 'Alert',
    concat('C_ID = ', toString(CustomerID), ', C_TIER = ', ifNull(toString(Tier), 'NULL'))
FROM DimCustomer WHERE isNull(Tier) OR Tier NOT IN (1,2,3);

INSERT INTO DImessages
    (MessageDateAndTime, BatchID, MessageSource, MessageText, MessageType, MessageData)
SELECT now64(3), toUInt32(1), 'DimCustomer', 'DOB out of range', 'Alert',
    concat('C_ID = ', toString(CustomerID), ', C_DOB = ', toString(DOB))
FROM DimCustomer
WHERE DOB < subtractYears(toDate32({batch_date:String}), 100)
   OR DOB > toDate32({batch_date:String});
