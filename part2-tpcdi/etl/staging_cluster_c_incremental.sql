-- Incremental Update (Batch2, Batch3): load the cluster C files of the batch into staging.
-- This step reads the Staging Area, so it is part of the timed phase (7.2.3.4).
-- Parameter {batch_dir:String}: the batch folder relative to ClickHouse's user_files,
-- e.g. data/tpcdi/sf10/Batch2.
-- The rows start with CDC_FLAG and CDC_DSN (2.2.2). TradeHistory.txt only exists in Batch1.
-- Same CSV settings as the Historical Load: |-delimited, unquoted, CRLF, empty field = NULL.

TRUNCATE TABLE stg_Trade;
INSERT INTO stg_Trade (CDC_FLAG, CDC_DSN, T_ID, T_DTS, T_ST_ID, T_TT_ID, T_IS_CASH, T_S_SYMB,
    T_QTY, T_BID_PRICE, T_CA_ID, T_EXEC_NAME, T_TRADE_PRICE, T_CHRG, T_COMM, T_TAX)
SELECT CDC_FLAG, CDC_DSN, T_ID, toDateTime64(T_DTS, 3, 'UTC'), T_ST_ID, T_TT_ID, T_IS_CASH,
    T_S_SYMB, T_QTY, T_BID_PRICE, T_CA_ID, T_EXEC_NAME, T_TRADE_PRICE, T_CHRG, T_COMM, T_TAX
FROM file(concat({batch_dir:String}, '/Trade.txt'), 'CSV',
    'CDC_FLAG String, CDC_DSN UInt64, T_ID UInt64, T_DTS String, T_ST_ID String, T_TT_ID String, T_IS_CASH Bool, T_S_SYMB String, T_QTY UInt32, T_BID_PRICE Decimal(8, 2), T_CA_ID UInt64, T_EXEC_NAME String, T_TRADE_PRICE Nullable(Decimal(8, 2)), T_CHRG Nullable(Decimal(10, 2)), T_COMM Nullable(Decimal(10, 2)), T_TAX Nullable(Decimal(10, 2))')
SETTINGS format_csv_delimiter = '|', format_csv_allow_single_quotes = 0,
    format_csv_allow_double_quotes = 0, input_format_csv_empty_as_default = 1,
    input_format_csv_trim_whitespaces = 0, input_format_csv_detect_header = 0,
    input_format_allow_errors_num = 0, input_format_allow_errors_ratio = 0;

TRUNCATE TABLE stg_CashTransaction;
INSERT INTO stg_CashTransaction (CDC_FLAG, CDC_DSN, CT_CA_ID, CT_DTS, CT_AMT, CT_NAME)
SELECT CDC_FLAG, CDC_DSN, CT_CA_ID, toDateTime64(CT_DTS, 3, 'UTC'), CT_AMT, CT_NAME
FROM file(concat({batch_dir:String}, '/CashTransaction.txt'), 'CSV',
    'CDC_FLAG String, CDC_DSN UInt64, CT_CA_ID UInt64, CT_DTS String, CT_AMT Decimal(10, 2), CT_NAME String')
SETTINGS format_csv_delimiter = '|', format_csv_allow_single_quotes = 0,
    format_csv_allow_double_quotes = 0, input_format_csv_empty_as_default = 1,
    input_format_csv_trim_whitespaces = 0, input_format_csv_detect_header = 0,
    input_format_allow_errors_num = 0, input_format_allow_errors_ratio = 0;

TRUNCATE TABLE stg_HoldingHistory;
INSERT INTO stg_HoldingHistory (CDC_FLAG, CDC_DSN, HH_H_T_ID, HH_T_ID, HH_BEFORE_QTY, HH_AFTER_QTY)
SELECT CDC_FLAG, CDC_DSN, HH_H_T_ID, HH_T_ID, HH_BEFORE_QTY, HH_AFTER_QTY
FROM file(concat({batch_dir:String}, '/HoldingHistory.txt'), 'CSV',
    'CDC_FLAG String, CDC_DSN UInt64, HH_H_T_ID UInt64, HH_T_ID UInt64, HH_BEFORE_QTY Int32, HH_AFTER_QTY Int32')
SETTINGS format_csv_delimiter = '|', format_csv_allow_single_quotes = 0,
    format_csv_allow_double_quotes = 0, input_format_csv_empty_as_default = 1,
    input_format_csv_trim_whitespaces = 0, input_format_csv_detect_header = 0,
    input_format_allow_errors_num = 0, input_format_allow_errors_ratio = 0;
