-- Additional CDC staging for Batch2/3. Initialize before a measured run.
CREATE TABLE IF NOT EXISTS stg_Customer
(
    CDC_FLAG String,
    CDC_DSN UInt64,
    C_ID UInt64,
    C_TAX_ID Nullable(String),
    C_ST_ID String,
    C_L_NAME Nullable(String),
    C_F_NAME Nullable(String),
    C_M_NAME Nullable(String),
    C_GNDR Nullable(String),
    C_TIER Nullable(String),
    C_DOB Nullable(String),
    C_ADLINE1 Nullable(String),
    C_ADLINE2 Nullable(String),
    C_ZIPCODE Nullable(String),
    C_CITY Nullable(String),
    C_STATE_PROV Nullable(String),
    C_CTRY Nullable(String),
    C_CTRY_1 Nullable(String),
    C_AREA_1 Nullable(String),
    C_LOCAL_1 Nullable(String),
    C_EXT_1 Nullable(String),
    C_CTRY_2 Nullable(String),
    C_AREA_2 Nullable(String),
    C_LOCAL_2 Nullable(String),
    C_EXT_2 Nullable(String),
    C_CTRY_3 Nullable(String),
    C_AREA_3 Nullable(String),
    C_LOCAL_3 Nullable(String),
    C_EXT_3 Nullable(String),
    C_EMAIL_1 Nullable(String),
    C_EMAIL_2 Nullable(String),
    C_LCL_TX_ID Nullable(String),
    C_NAT_TX_ID Nullable(String)
) ENGINE=MergeTree ORDER BY (C_ID, CDC_DSN);

CREATE TABLE IF NOT EXISTS stg_Account
(
    CDC_FLAG String,
    CDC_DSN UInt64,
    CA_ID UInt64,
    CA_B_ID UInt64,
    CA_C_ID UInt64,
    CA_NAME Nullable(String),
    CA_TAX_ST Nullable(String),
    CA_ST_ID String
) ENGINE=MergeTree ORDER BY (CA_ID, CDC_DSN);
