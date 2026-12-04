-- ============================================================================
-- DEMO for the Snowflake DB Clone Tool
-- Goal: show that cloning works, that developers get OWNERSHIP, that the read-only
-- role gets SELECT only, and that inherited grants from DEV do NOT leak into the clone.
--
-- Everything below runs as ACCOUNTADMIN (the role the app runs as), so the objects it
-- creates are owned by ACCOUNTADMIN. Run PART A once, then use the app, then PART C step by step.
-- Not run by the author: if one statement fails (for example the dynamic table),
-- comment that object out; the rest of the demo does not depend on it.
-- ============================================================================

-- ---------- PART A1: roles ----------
USE ROLE ACCOUNTADMIN;

USE ROLE ACCOUNTADMIN;
SHOW GRANTS TO USER NIBBLERIN;

REVOKE ROLE DEVELOPMENT_1  FROM USER NIBBLERIN;
REVOKE ROLE DEVELOPMENT_EU FROM USER NIBBLERIN;
REVOKE ROLE NO_DEV_ROLE    FROM USER NIBBLERIN;
REVOKE ROLE ANALYST_DE     FROM USER NIBBLERIN;

CREATE ROLE IF NOT EXISTS DEVELOPMENT;      -- example developer role (owns the clone)
CREATE ROLE IF NOT EXISTS READ_ONLY_ROLE;   -- example reader role (SELECT only)
CREATE ROLE IF NOT EXISTS ANALYST_DE;       -- second reader role (the app lets you choose)
CREATE ROLE IF NOT EXISTS OUTSIDER_ROLE;    -- has access to DEV, must NOT get access to the clone

-- Developer role under SYSADMIN (ACCOUNTADMIN inherits SYSADMIN): the app, which runs as
-- ACCOUNTADMIN, can then DROP/refresh the clones owned by DEVELOPMENT
GRANT ROLE DEVELOPMENT TO ROLE SYSADMIN;

-- Give YOUR user these roles directly, so you can switch to each one with USE ROLE
-- and demonstrate what each of them can and cannot do.
GRANT ROLE DEVELOPMENT    TO USER NIBBLERIN;   -- replace with your own username if it differs
GRANT ROLE READ_ONLY_ROLE TO USER NIBBLERIN;   -- replace with your own username if it differs
GRANT ROLE OUTSIDER_ROLE  TO USER NIBBLERIN;   -- replace with your own username if it differs

-- ---------- PART A2: source database DEV with demo objects ----------
-- Everything lives in schema DEV.DEMO, so cleanup is one DROP SCHEMA.
USE ROLE ACCOUNTADMIN;

CREATE WAREHOUSE IF NOT EXISTS CLONE_TOOL_WH
    WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 60 AUTO_RESUME = TRUE INITIALLY_SUSPENDED = TRUE;

CREATE DATABASE IF NOT EXISTS DEV;
CREATE SCHEMA   IF NOT EXISTS DEV.DEMO;

CREATE TABLE IF NOT EXISTS DEV.DEMO.CUSTOMERS (id INT, name VARCHAR, country VARCHAR);
INSERT INTO DEV.DEMO.CUSTOMERS
    SELECT * FROM VALUES (1,'Anna','PL'), (2,'Boris','DE'), (3,'Chiara','IT'), (4,'Dmitri','PL'), (5,'Eva','DE')
    WHERE NOT EXISTS (SELECT 1 FROM DEV.DEMO.CUSTOMERS);

CREATE TABLE IF NOT EXISTS DEV.DEMO.ORDERS (order_id INT, customer_id INT, amount NUMBER(10,2));
INSERT INTO DEV.DEMO.ORDERS
    SELECT * FROM VALUES (100,1,25.50), (101,1,10.00), (102,2,99.99), (103,3,5.25), (104,5,42.00)
    WHERE NOT EXISTS (SELECT 1 FROM DEV.DEMO.ORDERS);

CREATE VIEW IF NOT EXISTS DEV.DEMO.CUSTOMER_ORDERS AS
    SELECT c.id, c.name, c.country, o.order_id, o.amount
    FROM DEV.DEMO.CUSTOMERS c JOIN DEV.DEMO.ORDERS o ON o.customer_id = c.id;

-- Other object types covered by the app's grants (optional; comment out any that fail)
CREATE SEQUENCE    IF NOT EXISTS DEV.DEMO.DEMO_SEQ;
CREATE FILE FORMAT IF NOT EXISTS DEV.DEMO.DEMO_FF TYPE = CSV;
CREATE STAGE       IF NOT EXISTS DEV.DEMO.DEMO_STAGE;
CREATE FUNCTION    IF NOT EXISTS DEV.DEMO.DEMO_FN() RETURNS INT AS '1';
CREATE PROCEDURE   IF NOT EXISTS DEV.DEMO.DEMO_PROC() RETURNS STRING LANGUAGE SQL AS
$$
BEGIN
    RETURN 'ok';
END;
$$;
CREATE DYNAMIC TABLE IF NOT EXISTS DEV.DEMO.ORDERS_BY_COUNTRY
    TARGET_LAG = '1 hour' WAREHOUSE = CLONE_TOOL_WH
    AS SELECT c.country, SUM(o.amount) AS total
       FROM DEV.DEMO.CUSTOMERS c JOIN DEV.DEMO.ORDERS o ON o.customer_id = c.id
       GROUP BY c.country;

-- OUTSIDER_ROLE can read DEV. After cloning, it must have NO access to the clone
-- (the app strips grants inherited from DEV).
GRANT USAGE  ON DATABASE DEV                   TO ROLE OUTSIDER_ROLE;
GRANT USAGE  ON SCHEMA   DEV.DEMO              TO ROLE OUTSIDER_ROLE;
GRANT SELECT ON TABLE    DEV.DEMO.CUSTOMERS    TO ROLE OUTSIDER_ROLE;

-- Warehouse access so each role can run the checks below in a worksheet
GRANT USAGE ON WAREHOUSE CLONE_TOOL_WH TO ROLE DEVELOPMENT;
GRANT USAGE ON WAREHOUSE CLONE_TOOL_WH TO ROLE READ_ONLY_ROLE;
GRANT USAGE ON WAREHOUSE CLONE_TOOL_WH TO ROLE OUTSIDER_ROLE;

-- ---------- PART B: use the app ----------
-- Open the app and enter:
--   Target DB name : DEV_CLONE
--   Clone from DB  : DEV
--   Owner role     : DEVELOPMENT
--   Read-only role : READ_ONLY_ROLE
-- Review the generated SQL, press "Execute SQL". Expected: "Done: DEV_CLONE cloned from DEV!"

-- ---------- PART C: verify (run step by step) ----------

USE ROLE ACCOUNTADMIN;
SHOW DATABASES LIKE 'DEV_CLONE_2';          

SELECT table_name, table_type, row_count FROM DEV.INFORMATION_SCHEMA.TABLES
 WHERE table_schema = 'DEMO' ORDER BY table_name;
SELECT table_name, table_type, row_count FROM DEV_CLONE.INFORMATION_SCHEMA.TABLES
 WHERE table_schema = 'DEMO' ORDER BY table_name;

SELECT * FROM CLONE_TOOL_DB.APPS.CLONE_LOG ORDER BY run_at DESC LIMIT 5;

-- C4. Grants on the clone: OWNERSHIP for DEVELOPMENT, SELECT for READ_ONLY_ROLE,
--     and nothing for OUTSIDER_ROLE
SHOW GRANTS ON TABLE DEV_CLONE_2.DEMO.CUSTOMERS;
SHOW GRANTS ON SCHEMA DEV_CLONE.DEMO;

USE ROLE DEVELOPMENT;
USE WAREHOUSE CLONE_TOOL_WH;
INSERT INTO DEV_CLONE.DEMO.CUSTOMERS VALUES (6, 'Filip', 'PL');       
CREATE TABLE DEV_CLONE.DEMO.WRITE_TEST (x INT);                        

USE ROLE ACCOUNTADMIN;
SELECT COUNT(*) FROM DEV.DEMO.CUSTOMERS;                             
SELECT COUNT(*) FROM DEV_CLONE.DEMO.CUSTOMERS;                         

-- C7. The read-only role can read, including the new table (future grant), but not write
USE ROLE READ_ONLY_ROLE;
USE WAREHOUSE CLONE_TOOL_WH;
SELECT * FROM DEV_CLONE.DEMO.CUSTOMERS;                                -- expected: 6 rows
SELECT * FROM DEV_CLONE.DEMO.CUSTOMER_ORDERS;                          -- expected: rows
SELECT * FROM DEV_CLONE.DEMO.WRITE_TEST;                               -- expected: succeeds (empty)
INSERT INTO DEV_CLONE.DEMO.CUSTOMERS VALUES (7, 'Gina', 'IT');         -- expected: FAILS (insufficient privileges)
DROP TABLE DEV_CLONE.DEMO.CUSTOMERS;                                   -- expected: FAILS

USE ROLE OUTSIDER_ROLE;
USE SECONDARY ROLES NONE;
SELECT CURRENT_ROLE(), CURRENT_SECONDARY_ROLES();   
USE WAREHOUSE CLONE_TOOL_WH;
SELECT * FROM DEV.DEMO.CUSTOMERS;        
SELECT * FROM DEV_CLONE.DEMO.CUSTOMERS;                              

-- C9. Refresh: run the app again with the same name. It must show the "will be dropped"
--     warning, ask for confirmation, and recreate the clone (WRITE_TEST and customer 6 disappear).

-- ---------- PART D: cleanup ----------
-- USE ROLE ACCOUNTADMIN;
-- DROP DATABASE IF EXISTS DEV_CLONE;
-- USE ROLE ACCOUNTADMIN;
-- DROP SCHEMA IF EXISTS DEV.DEMO;            -- removes all demo objects from DEV
-- USE ROLE ACCOUNTADMIN;
-- DROP ROLE IF EXISTS OUTSIDER_ROLE;
-- DROP ROLE IF EXISTS ANALYST_DE;