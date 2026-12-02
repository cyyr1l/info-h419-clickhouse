-- Incremental alerts are per source CDC record, including both I and U.
-- Count before daily consolidation, not per generated customer/account version.
INSERT INTO DImessages
SELECT now64(3),{batch:UInt32},'DimCustomer','Invalid customer tier','Alert',
    concat('C_ID = ',toString(C_ID),', C_TIER = ',ifNull(C_TIER,'NULL'))
FROM stg_Customer WHERE CDC_FLAG IN ('I','U')
    AND ifNull(accurateCastOrNull(nullIf(C_TIER,''),'UInt8'),0) NOT IN (1,2,3);
INSERT INTO DImessages
WITH toDate32OrNull(C_DOB) AS DOB
SELECT now64(3),{batch:UInt32},'DimCustomer','DOB out of range','Alert',
    concat('C_ID = ',toString(C_ID),', C_DOB = ',C_DOB)
FROM stg_Customer WHERE CDC_FLAG IN ('I','U')
    AND (DOB<subtractYears(toDate32({batch_date:String}),100) OR DOB>toDate32({batch_date:String}));
INSERT INTO DImessages
SELECT now64(3),{batch:UInt32},'Prospect','Source rows','Status',toString(count()) FROM stg_Prospect
UNION ALL
SELECT now64(3),{batch:UInt32},'Prospect','Inserted rows','Status',toString(countIf(SourceInserted)) FROM _bi_prospect_seed
UNION ALL
SELECT now64(3),{batch:UInt32},'Prospect','Updated rows','Status',toString(countIf(SourceChanged)) FROM _bi_prospect_seed;
