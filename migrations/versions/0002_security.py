"""Runtime roles, grants, tenant row-level security and append-only triggers.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TENANT_TABLES = [
    "memberships", "sources", "import_jobs", "journeys", "transactions", "attempts", "events", "business_objects",
    "links", "evaluation_runs", "decisions", "postings", "ledger_heads", "policy_releases", "rate_cards", "fx_rates",
    "cost_pools", "allocation_runs", "reviews", "review_decisions", "adjudications", "snapshots", "scenarios",
    "experiments", "experiment_assignments", "alert_rules", "alerts", "investigations", "reconciliations", "exports",
    "model_runs", "usage_meter", "audit_log", "jobs", "effective_policies",
]
GLOBAL_TABLES = ["tenants", "users", "auth_sessions", "api_keys"]
APPEND_ONLY = ["postings", "audit_log", "decisions", "review_decisions"]
ROLES = ["troi_app", "troi_worker"]


def upgrade() -> None:
    for role in ROLES:
        op.execute(
            f"do $$ begin if not exists (select from pg_roles where rolname = '{role}') then "
            f"create role {role} login nosuperuser nocreatedb nocreaterole noinherit nobypassrls; end if; end $$;"
        )
        op.execute(f"grant usage on schema public to {role}")
        op.execute(f"grant select, insert, update, delete on {', '.join(TENANT_TABLES + GLOBAL_TABLES)} to {role}")
        op.execute(f"revoke update, delete on {', '.join(APPEND_ONLY)} from {role}")
        op.execute(f"revoke all on alembic_version from {role}")

    for table in TENANT_TABLES:
        op.execute(f"alter table {table} enable row level security")
        op.execute(f"alter table {table} force row level security")
        op.execute(
            f"create policy tenant_isolation on {table} "
            f"using (tenant_id = current_setting('app.tenant_id', true)) "
            f"with check (tenant_id = current_setting('app.tenant_id', true))"
        )
    # A signed-in user may read their own memberships across workspaces (workspace switcher).
    op.execute("create policy member_self on memberships for select "
               "using (user_id = current_setting('app.user_id', true))")
    # Workers claim jobs across tenants; they then process each job inside that job's tenant context.
    op.execute("create policy worker_claim on jobs for all to troi_worker using (true) with check (true)")

    op.execute("""
        create or replace function troi_append_only() returns trigger language plpgsql as $$
        begin
          raise exception 'table % is append-only', tg_table_name using errcode = 'P0001';
        end $$;
    """)
    for table in APPEND_ONLY:
        op.execute(f"create trigger {table}_append_only before update or delete on {table} "
                   f"for each row execute function troi_append_only()")


def downgrade() -> None:
    for table in APPEND_ONLY:
        op.execute(f"drop trigger if exists {table}_append_only on {table}")
    op.execute("drop function if exists troi_append_only()")
    op.execute("drop policy if exists worker_claim on jobs")
    op.execute("drop policy if exists member_self on memberships")
    for table in TENANT_TABLES:
        op.execute(f"drop policy if exists tenant_isolation on {table}")
        op.execute(f"alter table {table} no force row level security")
        op.execute(f"alter table {table} disable row level security")
    for role in ROLES:
        op.execute(f"revoke all on {', '.join(TENANT_TABLES + GLOBAL_TABLES)} from {role}")
