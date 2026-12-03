## 1. Key Security & Engineering Features

Because Streamlit in Snowflake runs with **Owner’s Rights** (executing SQL under the privileged app owner role, e.g., `ACCOUNTADMIN`), the app includes four core layers of protection to prevent accidental data loss or unauthorized actions:

* **Full Control for Developers (`OWNERSHIP`):** Developers get an isolated zero-copy clone of an approved source database (e.g., `DEV`) where their team role becomes the owner. They can freely create, modify, or drop tables and pipelines without affecting the source database
* **Immediate Read-Only Access for Consumers (`SELECT` / `USAGE`):** At the same time, the app automatically grants read-only access (including `FUTURE` grants) to a selected reader role (e.g., analysts in `ANALYST_DE` or `READ_ONLY_ROLE`) so they can immediately query and validate the tables modified by developers inside the clone
### 1. Admin-Controlled Allowlists (Sources & Roles)
Users cannot freely type in any source database or arbitrary role. Admins hardcode strict allowlists directly in `clone_logic.py`:
* **Allowed Source Databases (`ALLOWED_SOURCES`):** Only approved databases (e.g., `DEV`) can be cloned.
* **Allowed Owner Roles (`ALLOWED_DEV_ROLES`):** Only designated developer roles (e.g., `DEVELOPMENT`, `DEVELOPMENT_1`, `DEVELOPMENT_EU`) can own clones.
* **Allowed Read-Only Roles (`ALLOWED_RO_ROLES`):** Only pre-approved reader roles (e.g., `READ_ONLY_ROLE`, `ANALYST_DE`) can be granted read access to the clone.

### 2. Protected Database Names & Identifier Validation
* **Reserved/Protected Names (`PROTECTED`):** Critical databases (`DEV`, `PROD`, `SNOWFLAKE`, `SNOWFLAKE_SAMPLE_DATA`) are explicitly blocked from ever being used as a target name.
* **Strict Naming Rules (`IDENT` regex):** Target names must follow standard Snowflake identifier rules (`^[A-Za-z_][A-Za-z0-9_$]*$`), preventing invalid syntax or SQL injection.

### 3. Overwrite Protection (Protecting Real Databases & Other Teams' Clones)
Since the app executes `DROP DATABASE IF EXISTS` using a privileged role, it checks any existing target database before allowing an overwrite:
* **Provenance Tagging (`COMMENT = 'CREATED_BY_CLONE_TOOL'`):** Every clone created by the app is tagged with a special comment. If a database with the target name already exists **without** this tag (for example, a real database created manually), the app blocks the operation so real databases can never be dropped.
* **Team Ownership Isolation:** Even if an existing database *was* created by the tool, the app checks its current `OWNER`. You can only overwrite a clone owned by the same developer role you selected (or by the app's own role if a previous run failed halfway). A developer using `DEVELOPMENT_1` cannot drop or overwrite a clone owned by `DEVELOPMENT_EU`.
* **Double-Check Before Execution:** Ownership and tags are verified both when the page loads and again right after clicking **Execute SQL**, plus the user must check a confirmation box before dropping an existing clone.

### 4. Dynamic Role Filtering Based on the Logged-In User
* **Real Viewer Detection (`st.user.user_name`):** the app identifies the actual person viewing the page. If the user cannot be identified, access is blocked immediately (*fail-closed*).
* **Only Your Own Roles Appear in the UI:** The app checks the Snowflake role hierarchy (`SHOW GRANTS OF ROLE`) and filters the **Owner role** dropdown to show **only** the allowed roles that the logged-in user actually holds. Even if a role is in the admin's allowlist, a user cannot select it or create clones under it unless that role is granted to them.

---

## 2. Generated SQL & Rationale for Every Grant


### Step 1: Clone Creation & Provenance Tagging

| Statement | Rationale |
| :--- | :--- |
| `DROP DATABASE IF EXISTS <TARGET>;` | Clears a previously validated clone owned by the same team so it can be cleanly refreshed. |
| `CREATE DATABASE <TARGET> CLONE <SOURCE>;` | Performs an instant metadata-only zero-copy clone without duplicating storage. |
| `ALTER DATABASE <TARGET> SET COMMENT = 'CREATED_BY_CLONE_TOOL';` | Marks the database as tool-managed, enabling safe future refreshes while protecting non-tool databases from accidental deletion. |

### Step 2: Read-Only Access on Existing Objects (`ro_role`)

| Statement | Rationale |
| :--- | :--- |
| `GRANT USAGE ON DATABASE <TARGET> TO ROLE <RO_ROLE>;` | Required entry-level privilege allowing `<RO_ROLE>` to see and connect to the cloned database. |
| `GRANT USAGE ON ALL SCHEMAS IN DATABASE <TARGET> TO ROLE <RO_ROLE>;` | Allows `<RO_ROLE>` to traverse schemas inside the clone (without `USAGE` on a schema, object-level `SELECT` grants cannot be used). |
| `GRANT SELECT ON ALL TABLES IN DATABASE <TARGET> TO ROLE <RO_ROLE>;` | Grants read access to all existing standard and transient tables cloned from `<SOURCE>`. |
| `GRANT SELECT ON ALL VIEWS IN DATABASE <TARGET> TO ROLE <RO_ROLE>;` | Grants query access to all existing standard and secure views in the clone. |
| `GRANT SELECT ON ALL DYNAMIC TABLES IN DATABASE <TARGET> TO ROLE <RO_ROLE>;` | Enables read access to cloned dynamic tables. |
| `GRANT USAGE ON ALL FUNCTIONS IN DATABASE <TARGET> TO ROLE <RO_ROLE>;` | Allows `<RO_ROLE>` to execute cloned User-Defined Functions (UDFs) inside `SELECT` queries. |

### Step 3: Read-Only Future Grants (`ro_role`)
*Developers will create new objects inside the clone after it is provisioned. These database-level future grants ensure `<RO_ROLE>` automatically receives read access without manual intervention.*

| Statement | Rationale |
| :--- | :--- |
| `GRANT USAGE ON FUTURE SCHEMAS IN DATABASE <TARGET> TO ROLE <RO_ROLE>;` | Ensures any new schemas created by developers are accessible to `<RO_ROLE>`. |
| `GRANT SELECT ON FUTURE TABLES IN DATABASE <TARGET> TO ROLE <RO_ROLE>;` | Automatically grants `SELECT` on any new tables created in the clone. |
| `GRANT SELECT ON FUTURE VIEWS IN DATABASE <TARGET> TO ROLE <RO_ROLE>;` | Automatically grants `SELECT` on any new views created in the clone. |
| `GRANT SELECT ON FUTURE DYNAMIC TABLES IN DATABASE <TARGET> TO ROLE <RO_ROLE>;` | Automatically grants `SELECT` on any new dynamic tables created in the clone. |
| `GRANT USAGE ON FUTURE FUNCTIONS IN DATABASE <TARGET> TO ROLE <RO_ROLE>;` | Automatically grants execution privileges on newly created UDFs. |

### Step 4: Ownership Transfer (`dev_role`)
*In Snowflake, `OWNERSHIP` on a database does **not** cascade to nested objects. Each object type must have its ownership explicitly transferred from the app's execution role to `<DEV_ROLE>`.*

| Statement | Rationale |
| :--- | :--- |
| `GRANT OWNERSHIP ON ALL TABLES IN DATABASE <TARGET> TO ROLE <DEV_ROLE> COPY CURRENT GRANTS;` | Gives developers full DDL/DML control (`ALTER`, `DROP`, `TRUNCATE`, `INSERT`) over cloned tables while preserving `<RO_ROLE>` grants (`COPY CURRENT GRANTS`). |
| `GRANT OWNERSHIP ON ALL VIEWS IN DATABASE <TARGET> TO ROLE <DEV_ROLE> COPY CURRENT GRANTS;` | Allows developers to modify or replace cloned views while retaining existing `SELECT` grants. |
| `GRANT OWNERSHIP ON ALL DYNAMIC TABLES IN DATABASE <TARGET> TO ROLE <DEV_ROLE> COPY CURRENT GRANTS;` | Allows developers to manage, refresh, or alter cloned dynamic tables. |
| `GRANT OWNERSHIP ON ALL STAGES IN DATABASE <TARGET> TO ROLE <DEV_ROLE> COPY CURRENT GRANTS;` | Allows developers to upload, remove, or alter files and stage configurations. |
| `GRANT OWNERSHIP ON ALL FILE FORMATS IN DATABASE <TARGET> TO ROLE <DEV_ROLE> COPY CURRENT GRANTS;` | Allows developers to modify or drop cloned file formats. |
| `GRANT OWNERSHIP ON ALL SEQUENCES IN DATABASE <TARGET> TO ROLE <DEV_ROLE> COPY CURRENT GRANTS;` | Allows developers to alter or reset cloned sequences used for auto-incrementing columns. |
| `GRANT OWNERSHIP ON ALL FUNCTIONS IN DATABASE <TARGET> TO ROLE <DEV_ROLE> COPY CURRENT GRANTS;` | Allows developers to modify or drop cloned UDFs. |
| `GRANT OWNERSHIP ON ALL PROCEDURES IN DATABASE <TARGET> TO ROLE <DEV_ROLE> COPY CURRENT GRANTS;` | Allows developers to modify, execute, or drop cloned stored procedures. |
| `GRANT OWNERSHIP ON ALL SCHEMAS IN DATABASE <TARGET> TO ROLE <DEV_ROLE> COPY CURRENT GRANTS;` | Transfers schema ownership so developers can create, alter, or drop schemas and objects within them. |
| `GRANT OWNERSHIP ON DATABASE <TARGET> TO ROLE <DEV_ROLE> COPY CURRENT GRANTS;` | Executed **last**; transfers top-level ownership of the database container (and its database-level future grants) to `<DEV_ROLE>`. |
