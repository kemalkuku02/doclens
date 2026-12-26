"""One time, expiring credential. No reusable cleartext stored."""

from alembic import op

revision = "001b_access"
down_revision = "001_core"


def upgrade():
    op.execute("""CREATE TABLE login_codes(
        workspace_id uuid PRIMARY KEY REFERENCES workspaces,
        fingerprint text NOT NULL, expires_at timestamptz NOT NULL
    )""")


def downgrade():
    raise RuntimeError("Restore a verified backup into a separate instance.")
