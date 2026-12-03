import streamlit as st
from clone_logic import (
    ALLOWED_DEV_ROLES,
    ALLOWED_RO_ROLES,
    ALLOWED_SOURCES,
    build_sql,
    check_overwrite,
    current_role,
    get_session,
    get_held_roles,
    get_viewer_user,
    log_clone,
    validate_inputs,
)

st.title("🧩 Snowflake DB Clone Tool")

session = get_session()

viewer = get_viewer_user()
if not viewer:
    st.error("Cannot identify the current user. Access blocked.")
    st.stop()
st.caption(f"Viewer: **{viewer}** | App runs as role: **{current_role(session)}**")

held_roles = get_held_roles(session, viewer, tuple(ALLOWED_DEV_ROLES))
my_dev_roles = [r for r in ALLOWED_DEV_ROLES if r in held_roles]
if not my_dev_roles:
    st.error("You do not hold any of the allowed owner roles. Ask an admin for access.")
    st.stop()

target = st.text_input("Target DB name", value="DEV_CLONE").strip().upper()
source = st.selectbox("Clone from DB", ALLOWED_SOURCES)
dev_role = st.selectbox("Owner role", my_dev_roles)
ro_role = st.selectbox("Read-only role", ALLOWED_RO_ROLES)

errors = validate_inputs(target, source, dev_role, ro_role, held_roles)
if errors:
    for e in errors:
        st.error(e)
    st.stop()

# --- Existing database checks ---
overwrite_error, info = check_overwrite(session, target, dev_role)
if overwrite_error:
    st.error(overwrite_error)
    st.stop()
if info:
    st.warning(
        f"{target} already exists (owner: {info[0]}). "
        "It will be dropped and recreated if you proceed."
    )

st.button("🔄 Refresh SQL")

statements = build_sql(target, source, dev_role, ro_role)

st.subheader("Generated SQL")
st.subheader("Please, always check db names you set up!")
st.code("\n".join(statements), language="sql")

confirmed = True
if info:
    confirmed = st.checkbox(f"I understand that {target} will be dropped")

if st.button("🚀 Execute SQL", disabled=not confirmed):
    # The database may have changed since the page was rendered: check again.
    overwrite_error, _ = check_overwrite(session, target, dev_role)
    if overwrite_error:
        st.error(overwrite_error)
        st.stop()

    progress = st.progress(0.0)
    for i, stmt in enumerate(statements, 1):
        try:
            session.sql(stmt.rstrip(";")).collect()
        except Exception as exc:
            st.error(
                f"Failed on:\n`{stmt}`\n\n**Error:** {exc}\n\n"
                "Earlier statements were already applied. Fix the cause and run again."
            )
            st.stop()
        progress.progress(i / len(statements))

    log_error = log_clone(session, viewer, source, target, dev_role, ro_role)
    if log_error:
        st.warning(f"Clone created, but the audit log entry failed: {log_error}")
    st.success(f"Done: **{target}** cloned from **{source}**!")