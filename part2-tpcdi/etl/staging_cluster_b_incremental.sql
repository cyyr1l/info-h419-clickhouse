-- Full CDC snapshots. Empty values are NULL, never XML-style absent patches.
TRUNCATE TABLE stg_Customer;
INSERT INTO stg_Customer
SELECT * FROM file(concat({batch_dir:String}, '/Customer.txt'), 'CSV',
    'CDC_FLAG String, CDC_DSN UInt64, C_ID UInt64, C_TAX_ID Nullable(String), C_ST_ID String, C_L_NAME Nullable(String), C_F_NAME Nullable(String), C_M_NAME Nullable(String), C_GNDR Nullable(String), C_TIER Nullable(String), C_DOB Nullable(String), C_ADLINE1 Nullable(String), C_ADLINE2 Nullable(String), C_ZIPCODE Nullable(String), C_CITY Nullable(String), C_STATE_PROV Nullable(String), C_CTRY Nullable(String), C_CTRY_1 Nullable(String), C_AREA_1 Nullable(String), C_LOCAL_1 Nullable(String), C_EXT_1 Nullable(String), C_CTRY_2 Nullable(String), C_AREA_2 Nullable(String), C_LOCAL_2 Nullable(String), C_EXT_2 Nullable(String), C_CTRY_3 Nullable(String), C_AREA_3 Nullable(String), C_LOCAL_3 Nullable(String), C_EXT_3 Nullable(String), C_EMAIL_1 Nullable(String), C_EMAIL_2 Nullable(String), C_LCL_TX_ID Nullable(String), C_NAT_TX_ID Nullable(String)')
SETTINGS format_csv_delimiter='|', format_csv_allow_double_quotes=0, format_csv_allow_single_quotes=0,
    input_format_csv_empty_as_default=1, input_format_csv_trim_whitespaces=0,
    input_format_csv_detect_header=0, input_format_allow_errors_num=0, input_format_allow_errors_ratio=0;

TRUNCATE TABLE stg_Account;
INSERT INTO stg_Account
SELECT * FROM file(concat({batch_dir:String}, '/Account.txt'), 'CSV',
    'CDC_FLAG String, CDC_DSN UInt64, CA_ID UInt64, CA_B_ID UInt64, CA_C_ID UInt64, CA_NAME Nullable(String), CA_TAX_ST Nullable(String), CA_ST_ID String')
SETTINGS format_csv_delimiter='|', format_csv_allow_double_quotes=0, format_csv_allow_single_quotes=0,
    input_format_csv_empty_as_default=1, input_format_csv_trim_whitespaces=0,
    input_format_csv_detect_header=0, input_format_allow_errors_num=0, input_format_allow_errors_ratio=0;
