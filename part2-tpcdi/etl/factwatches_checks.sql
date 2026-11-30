-- Checks after factwatches_historical.sql (Batch1). Every line should say OK.
SELECT check, if(ok, 'OK', 'FAIL') AS result, detail FROM (
    SELECT 'rows = Audit WH_ACTIVE' AS check,
           (SELECT count() FROM FactWatches FINAL) = (SELECT sum(Value) FROM Audit WHERE DataSet = 'FactWatches' AND Attribute = 'WH_ACTIVE' AND BatchID = 1) AS ok,
           concat(toString((SELECT count() FROM FactWatches FINAL)), ' vs ',
                  toString((SELECT sum(Value) FROM Audit WHERE DataSet = 'FactWatches' AND Attribute = 'WH_ACTIVE' AND BatchID = 1))) AS detail
    UNION ALL SELECT 'rows + removed = Audit WH_RECORDS',
           (SELECT count() + countIf(SK_DateID_DateRemoved IS NOT NULL) FROM FactWatches FINAL) = (SELECT sum(Value) FROM Audit WHERE DataSet = 'FactWatches' AND Attribute = 'WH_RECORDS' AND BatchID = 1),
           concat(toString((SELECT count() + countIf(SK_DateID_DateRemoved IS NOT NULL) FROM FactWatches FINAL)), ' vs ',
                  toString((SELECT sum(Value) FROM Audit WHERE DataSet = 'FactWatches' AND Attribute = 'WH_RECORDS' AND BatchID = 1)))
    UNION ALL SELECT 'staging rows = Audit WH_RECORDS',
           (SELECT count() FROM stg_WatchHistory) = (SELECT sum(Value) FROM Audit WHERE DataSet = 'FactWatches' AND Attribute = 'WH_RECORDS' AND BatchID = 1),
           toString((SELECT count() FROM stg_WatchHistory))
    UNION ALL SELECT 'every watch found its keys',
           (SELECT uniqExact(W_C_ID, W_S_SYMB) FROM stg_WatchHistory WHERE W_ACTION = 'ACTV') = (SELECT count() FROM FactWatches FINAL),
           concat(toString((SELECT uniqExact(W_C_ID, W_S_SYMB) FROM stg_WatchHistory WHERE W_ACTION = 'ACTV')), ' watches in the file')
    UNION ALL SELECT 'one ACTV and at most one CNCL per watch, CNCL after ACTV',
           (SELECT count() FROM (SELECT W_C_ID, W_S_SYMB FROM stg_WatchHistory GROUP BY W_C_ID, W_S_SYMB
                                 HAVING countIf(W_ACTION = 'ACTV') <> 1 OR countIf(W_ACTION = 'CNCL') > 1
                                     OR maxIf(W_DTS, W_ACTION = 'CNCL') < minIf(W_DTS, W_ACTION = 'ACTV') AND countIf(W_ACTION = 'CNCL') = 1)) = 0,
           'if FAIL, a watch is re-activated or cancelled twice: the load keeps the first ACTV and the last CNCL'
    UNION ALL SELECT 'only ACTV and CNCL', (SELECT countIf(W_ACTION NOT IN ('ACTV', 'CNCL')) FROM stg_WatchHistory) = 0, ''
)
SETTINGS join_use_nulls = 1;
