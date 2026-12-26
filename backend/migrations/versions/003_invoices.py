"""Intake, current job pointers and attempt history."""

from alembic import op

revision = "003_invoices"
down_revision = "002_orders"


def upgrade():
    op.execute("""
    CREATE TABLE invoices(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), workspace_id uuid NOT NULL REFERENCES workspaces,
        document_version_id uuid NOT NULL, job_id uuid NOT NULL, revision bigint NOT NULL DEFAULT 1,
        supplier_id uuid, number text, invoice_date date, currency text, vat_included boolean,
        vat_total numeric(20,2), total numeric(20,2), order_version_id uuid, current_check_id uuid,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(workspace_id,id), UNIQUE(workspace_id,document_version_id),
        FOREIGN KEY(workspace_id,document_version_id) REFERENCES document_versions(workspace_id,id),
        FOREIGN KEY(workspace_id,job_id) REFERENCES jobs(workspace_id,id),
        FOREIGN KEY(workspace_id,supplier_id) REFERENCES suppliers(workspace_id,id),
        FOREIGN KEY(workspace_id,order_version_id) REFERENCES order_versions(workspace_id,id)
    );
    CREATE INDEX invoice_feed ON invoices(workspace_id,created_at DESC,id DESC);
    CREATE INDEX invoice_keys ON invoices(workspace_id,supplier_id,number,invoice_date);
    CREATE TABLE job_attempts(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), workspace_id uuid NOT NULL REFERENCES workspaces,
        job_id uuid NOT NULL, attempt int NOT NULL, owner text NOT NULL, outcome text NOT NULL,
        error_code text, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        FOREIGN KEY(workspace_id,job_id) REFERENCES jobs(workspace_id,id)
    );
    CREATE INDEX attempt_history ON job_attempts(workspace_id,job_id,created_at)
    """)


def downgrade():
    raise RuntimeError("Restore a verified backup into a separate instance.")
