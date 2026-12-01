-- Call ONLY after checking all three replacements. Each swap is atomic separately.
-- Stop downstream work until all three have completed. This is not a three-table transaction.
-- Retain the former tables under _bi_*_next until the next successful preparation.
EXCHANGE TABLES DimCustomer AND _bi_customer_next;
EXCHANGE TABLES DimAccount AND _bi_account_next;
EXCHANGE TABLES Prospect AND _bi_prospect_next;
