import re
import streamlit as st

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
TOOL_COMMENT = "CREATED_BY_CLONE_TOOL"
LOG_TABLE = "CLONE_TOOL_DB.APPS.CLONE_LOG"

# Databases names that can never be used as a target (additional protection, they would not be destroyed as they don't have tag created by clone tool)
PROTECTED = {"DEV", "PROD", "SNOWFLAKE", "SNOWFLAKE_SAMPLE_DATA"}

# Admin-defined allowlists for now
ALLOWED_SOURCES = ["DEV"]
ALLOWED_DEV_ROLES = ["DEVELOPMENT", "DEVELOPMENT_1", "DEVELOPMENT_EU"]
ALLOWED_RO_ROLES = ["READ_ONLY_ROLE", "ANALYST_DE"]


def get_session():
    try:
        from snowflake.snowpark.context import get_active_session

        return get_active_session()
    except Exception:
        return st.connection("snowflake").session()


def current_role(session):
    return session.sql("SELECT CURRENT_ROLE()").collect()[0][0].upper()


def get_viewer_user():
    """
    Return the username of the person viewing the app, or None if it cannot be
    determined. There is NO fallback to CURRENT_USER(): under owner's rights it
    returns the app owner (admin), which would pass every role check.
    """
    user = getattr(getattr(st, "user", None), "user_name", None)
    return user.strip() if user else None


@st.cache_data(ttl=120)
def get_held_roles(_session, username, candidate_roles):
    """
    Return the subset of `candidate_roles` the user holds, directly or
    through the role hierarchy. Fails closed: on an error the role counts as NOT held.
    """
    held = set()
    if not username:
        return held
    me = username.upper()

    for role in candidate_roles:
        users, seen, queue = set(), set(), [role]
        while queue:
            r = queue.pop()
            if r.upper() in seen:
                continue
            seen.add(r.upper())
            safe = r.replace('"', '""')
            try:
                rows = _session.sql(f'SHOW GRANTS OF ROLE "{safe}"').collect()
            except Exception:
                continue
            for row in rows:
                kind = (row["granted_to"] or "").upper()
                name = row["grantee_name"]
                if kind == "USER":
                    users.add(name.upper())
                elif kind == "ROLE":
                    queue.append(name)
        if me in users:
            held.add(role)
    return held

def db_info(session, name):
    """Return (owner, comment) of database `name`, or None if it does not exist."""
    for r in session.sql(f"SHOW DATABASES LIKE '{name}'").collect():
        if r["name"].upper() == name.upper():
            return r["owner"].upper(), (r["comment"] or "")
    return None


def check_overwrite(session, target, dev_role):
    """
    Decide whether an existing database `target` may be dropped and recreated.
    Returns (error_or_None, info_or_None). Called at render time AND right before
    execution, because the database can change in between.
    """
    info = db_info(session, target)
    if not info:
        return None, None
    owner, comment = info

    if comment != TOOL_COMMENT:
        return (
            f"Database **{target}** already exists (owner: `{owner}`) and was NOT created "
            "by this clone tool. Dropping it is blocked.",
            info,
        )

    # The tool role itself may own the clone if an earlier run stopped halfway
    # (clone created, ownership not yet transferred).
    if owner not in (dev_role, current_role(session)):
        return (
            f"Clone **{target}** already exists and is owned by `{owner}`. "
            f"You selected `{dev_role}`, so overwriting another team's clone is blocked.",
            info,
        )
    return None, info


def validate_inputs(target, source, dev_role, ro_role, allowed_user_dev_roles):
    """Validate identifiers, protected list, admin allowlists, and viewer's actual roles."""
    errors = []
    for label, value in (
        ("Target DB", target),
        ("Source DB", source),
        ("Owner role", dev_role),
        ("Read-only role", ro_role),
    ):
        if not value or not IDENT.match(value):
            errors.append(f"{label} has an invalid name: '{value}'")

    if target in PROTECTED:
        errors.append(f"'{target}' is a protected database and cannot be used as a target.")
    if source not in ALLOWED_SOURCES:
        errors.append(f"Source DB '{source}' is not allowed. Allowed: {ALLOWED_SOURCES}")
    if dev_role not in allowed_user_dev_roles:
        errors.append(f"You do not hold the owner role '{dev_role}'.")
    if ro_role not in ALLOWED_RO_ROLES:
        errors.append(f"Read-only role '{ro_role}' is not allowed. Allowed: {ALLOWED_RO_ROLES}")
    if target == source:
        errors.append("Target and source database must be different.")
    if dev_role == ro_role:
        errors.append("Owner role and Read-only role must be different.")
    return errors


def build_sql(target, source, dev_role, ro_role):
    """Generate ordered SQL statements for zero-copy clone and RBAC setup."""
    s = [
        f"DROP DATABASE IF EXISTS {target};",
        f"CREATE DATABASE {target} CLONE {source};",
        f"ALTER DATABASE {target} SET COMMENT = '{TOOL_COMMENT}';",
        # 1. Read-only grants on existing objects (applied BEFORE ownership transfer)
        f"GRANT USAGE ON DATABASE {target} TO ROLE {ro_role};",
        f"GRANT USAGE ON ALL SCHEMAS IN DATABASE {target} TO ROLE {ro_role};",
        f"GRANT SELECT ON ALL TABLES IN DATABASE {target} TO ROLE {ro_role};",
        f"GRANT SELECT ON ALL VIEWS IN DATABASE {target} TO ROLE {ro_role};",
        f"GRANT SELECT ON ALL DYNAMIC TABLES IN DATABASE {target} TO ROLE {ro_role};",
        f"GRANT USAGE, READ ON ALL STAGES IN DATABASE {target} TO ROLE {ro_role};",
        f"GRANT USAGE ON ALL FILE FORMATS IN DATABASE {target} TO ROLE {ro_role};",
        f"GRANT USAGE ON ALL FUNCTIONS IN DATABASE {target} TO ROLE {ro_role};",
        # 2. Read-only future grants (for objects created later by developers)
        f"GRANT USAGE ON FUTURE SCHEMAS IN DATABASE {target} TO ROLE {ro_role};",
        f"GRANT SELECT ON FUTURE TABLES IN DATABASE {target} TO ROLE {ro_role};",
        f"GRANT SELECT ON FUTURE VIEWS IN DATABASE {target} TO ROLE {ro_role};",
        f"GRANT SELECT ON FUTURE DYNAMIC TABLES IN DATABASE {target} TO ROLE {ro_role};",
        f"GRANT USAGE, READ ON FUTURE STAGES IN DATABASE {target} TO ROLE {ro_role};",
        f"GRANT USAGE ON FUTURE FILE FORMATS IN DATABASE {target} TO ROLE {ro_role};",
        f"GRANT USAGE ON FUTURE FUNCTIONS IN DATABASE {target} TO ROLE {ro_role};",
    ]

    # 3. Development role ownership (nested objects first, schemas next, database last)
    owned_objects = (
        "TABLES",
        "VIEWS",
        "DYNAMIC TABLES",
        "STAGES",
        "FILE FORMATS",
        "SEQUENCES",
        "FUNCTIONS",
        "PROCEDURES",
        "SCHEMAS",
    )
    for obj in owned_objects:
        s.append(
            f"GRANT OWNERSHIP ON ALL {obj} IN DATABASE {target} "
            f"TO ROLE {dev_role} COPY CURRENT GRANTS;"
        )
    s.append(
        f"GRANT OWNERSHIP ON DATABASE {target} TO ROLE {dev_role} COPY CURRENT GRANTS;"
    )

    return s


def log_clone(session, viewer, source, target, dev_role, ro_role):
    """Best-effort audit record. Returns an error string, or None on success."""
    esc = lambda v: str(v).replace("'", "''")
    try:
        session.sql(
            f"INSERT INTO {LOG_TABLE} (run_by, source_db, target_db, owner_role, ro_role) "
            f"VALUES ('{esc(viewer)}', '{esc(source)}', '{esc(target)}', "
            f"'{esc(dev_role)}', '{esc(ro_role)}')"
        ).collect()
        return None
    except Exception as exc:
        return str(exc)