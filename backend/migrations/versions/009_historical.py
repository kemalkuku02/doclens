"""Support read-only comparisons without moving the invoice revision."""

from alembic import op

revision = "009_historical"
down_revision = "008_receipts"


def upgrade():
    op.execute("""
    ALTER TABLE checks ADD COLUMN historical boolean NOT NULL DEFAULT false;
    ALTER TABLE checks DROP CONSTRAINT checks_workspace_id_invoice_id_input_revision_key;
    CREATE UNIQUE INDEX current_revision_check ON checks(workspace_id,invoice_id,input_revision)
        WHERE NOT historical;
    CREATE UNIQUE INDEX historical_digest_check ON checks(workspace_id,invoice_id,input_digest)
        WHERE historical;
    """)


def downgrade():
    raise RuntimeError("Preserve historical checks. Restore into a new profile.")
