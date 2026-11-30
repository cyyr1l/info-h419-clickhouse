-- Staging tables of cluster B, named stg_<File> like the other clusters.
-- Created in the Initialization phase. Each phase truncates them and loads its own batch
-- (scripts/load_staging_cluster_b.py).
--
-- Every source field is kept as a raw Nullable(String): the casts and the spec rules
-- (3.2.4, 3.2.15, 4.4.2) are applied by the cluster B SQL, not by the loader.

-- CustomerMgmt.xml (Batch1 only): one row per <TPCDI:Action>, in file order.
-- NULL = the element or attribute is absent (keep the previous value),
-- ''   = present but empty. Values are never trimmed.
-- The 4 phone sub-fields are prefixed with their phone number: C_PHONE_1_C_LOCAL, ...
CREATE TABLE stg_CustomerMgmt
(
    ActionSeq UInt64,              -- position of the Action in the file, 1, 2, ...
    ActionType String,             -- NEW, ADDACCT, UPDACCT, UPDCUST, CLOSEACCT, INACT
    ActionTS String,               -- e.g. 2007-07-07T02:56:25
    C_ID Nullable(String),
    C_TAX_ID Nullable(String),
    C_GNDR Nullable(String),
    C_TIER Nullable(String),
    C_DOB Nullable(String),
    C_L_NAME Nullable(String),
    C_F_NAME Nullable(String),
    C_M_NAME Nullable(String),
    C_ADLINE1 Nullable(String),
    C_ADLINE2 Nullable(String),
    C_ZIPCODE Nullable(String),
    C_CITY Nullable(String),
    C_STATE_PROV Nullable(String),
    C_CTRY Nullable(String),
    C_PRIM_EMAIL Nullable(String),
    C_ALT_EMAIL Nullable(String),
    C_PHONE_1_C_CTRY_CODE Nullable(String),
    C_PHONE_1_C_AREA_CODE Nullable(String),
    C_PHONE_1_C_LOCAL Nullable(String),
    C_PHONE_1_C_EXT Nullable(String),
    C_PHONE_2_C_CTRY_CODE Nullable(String),
    C_PHONE_2_C_AREA_CODE Nullable(String),
    C_PHONE_2_C_LOCAL Nullable(String),
    C_PHONE_2_C_EXT Nullable(String),
    C_PHONE_3_C_CTRY_CODE Nullable(String),
    C_PHONE_3_C_AREA_CODE Nullable(String),
    C_PHONE_3_C_LOCAL Nullable(String),
    C_PHONE_3_C_EXT Nullable(String),
    C_LCL_TX_ID Nullable(String),
    C_NAT_TX_ID Nullable(String),
    CA_ID Nullable(String),
    CA_TAX_ST Nullable(String),
    CA_B_ID Nullable(String),
    CA_NAME Nullable(String)
)
ENGINE = MergeTree ORDER BY ActionSeq;

-- Prospect.csv (every batch, full snapshot): the 22 fields of 2.2.2.11, in file order.
-- An empty field is NULL.
CREATE TABLE stg_Prospect
(
    AgencyID Nullable(String),
    LastName Nullable(String),
    FirstName Nullable(String),
    MiddleInitial Nullable(String),
    Gender Nullable(String),
    AddressLine1 Nullable(String),
    AddressLine2 Nullable(String),
    PostalCode Nullable(String),
    City Nullable(String),
    State Nullable(String),
    Country Nullable(String),
    Phone Nullable(String),
    Income Nullable(String),
    NumberCars Nullable(String),
    NumberChildren Nullable(String),
    MaritalStatus Nullable(String),
    Age Nullable(String),
    CreditRating Nullable(String),
    OwnOrRentFlag Nullable(String),
    Employer Nullable(String),
    NumberCreditCards Nullable(String),
    NetWorth Nullable(String)
)
ENGINE = MergeTree ORDER BY tuple();

-- Customer.txt and Account.txt (Batch2 and Batch3 only, they replace CustomerMgmt.xml): the CDC
-- rows of the batch, in file order. CDC_FLAG is 'I' (insert) or 'U' (update), CDC_DSN orders the
-- changes. The other fields are raw like stg_CustomerMgmt: an empty field is NULL, no trimming.
-- Customer.txt has the 33 fields of 2.2.2.4; the phone fields are C_CTRY_1, C_AREA_1, ...
CREATE TABLE stg_Customer
(
    CDC_FLAG String,
    CDC_DSN UInt64,
    C_ID Nullable(String),
    C_TAX_ID Nullable(String),
    C_ST_ID Nullable(String),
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
)
ENGINE = MergeTree ORDER BY CDC_DSN;

-- Account.txt: the 8 fields of 2.2.2.1.
CREATE TABLE stg_Account
(
    CDC_FLAG String,
    CDC_DSN UInt64,
    CA_ID Nullable(String),
    CA_B_ID Nullable(String),
    CA_C_ID Nullable(String),
    CA_NAME Nullable(String),
    CA_TAX_ST Nullable(String),
    CA_ST_ID Nullable(String)
)
ENGINE = MergeTree ORDER BY CDC_DSN;
