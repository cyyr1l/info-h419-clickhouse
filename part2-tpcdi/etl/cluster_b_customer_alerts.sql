-- Batch 1 audit counts are per NEW source action, not per SCD2 version.
-- UPDCUST/INACT must not repeat an inherited error or add to C_TIER_INV.
-- Required text/case and MessageData layout are from TPC-DI 4.5.4.4-5.
INSERT INTO DImessages
    (MessageDateAndTime, BatchID, MessageSource, MessageText, MessageType, MessageData)
SELECT now64(3), toUInt32(1), 'DimCustomer', 'Invalid customer tier', 'Alert',
    concat('C_ID = ', C_ID, ', C_TIER = ', ifNull(C_TIER, 'NULL'))
FROM stg_CustomerMgmt
WHERE ActionType = 'NEW'
  AND ifNull(accurateCastOrNull(nullIf(C_TIER, ''), 'UInt8'), 0) NOT IN (1,2,3);

INSERT INTO DImessages
    (MessageDateAndTime, BatchID, MessageSource, MessageText, MessageType, MessageData)
WITH toDate32OrNull(nullIf(C_DOB, '')) AS DOB
SELECT now64(3), toUInt32(1), 'DimCustomer', 'DOB out of range', 'Alert',
    concat('C_ID = ', C_ID, ', C_DOB = ', C_DOB)
FROM stg_CustomerMgmt
WHERE ActionType = 'NEW'
  AND (DOB < subtractYears(toDate32({batch_date:String}), 100)
       OR DOB > toDate32({batch_date:String}));
