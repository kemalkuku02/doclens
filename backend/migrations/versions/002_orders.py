"""Staged imports and versioned orders."""

from alembic import op

revision = "002_orders"
down_revision = "001b_access"


def upgrade():
    op.execute("""
    CREATE TABLE import_previews(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), workspace_id uuid NOT NULL REFERENCES workspaces,
        actor uuid NOT NULL, kind text NOT NULL CHECK(kind IN ('orders','receipts')),
        blob_id uuid NOT NULL, filename text NOT NULL, sha256 text NOT NULL, data jsonb NOT NULL,
        base_revision bigint NOT NULL, expires_at timestamptz NOT NULL,
        committed_id uuid, created_at timestamptz NOT NULL DEFAULT now(),
        FOREIGN KEY(workspace_id,actor) REFERENCES users(workspace_id,id),
        FOREIGN KEY(workspace_id,blob_id) REFERENCES blobs(workspace_id,id)
    );
    CREATE TABLE orders(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), workspace_id uuid NOT NULL REFERENCES workspaces,
        supplier_id uuid NOT NULL, number text NOT NULL, revision bigint NOT NULL DEFAULT 0,
        ledger_revision bigint NOT NULL DEFAULT 0, current_version_id uuid,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(workspace_id,id), UNIQUE(workspace_id,supplier_id,number),
        FOREIGN KEY(workspace_id,supplier_id) REFERENCES suppliers(workspace_id,id)
    );
    CREATE TABLE order_versions(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), workspace_id uuid NOT NULL REFERENCES workspaces,
        order_id uuid NOT NULL, version_no int NOT NULL CHECK(version_no>0),
        order_date date NOT NULL, total numeric(20,2) NOT NULL CHECK(total>0),
        mode text NOT NULL CHECK(mode IN ('two_way','three_way')),
        payment_basis text NOT NULL CHECK(payment_basis IN ('on_receipt','prepaid','unknown')),
        source_version_id uuid NOT NULL, data jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(workspace_id,id), UNIQUE(workspace_id,order_id,id), UNIQUE(workspace_id,order_id,version_no),
        FOREIGN KEY(workspace_id,order_id) REFERENCES orders(workspace_id,id),
        FOREIGN KEY(workspace_id,source_version_id) REFERENCES document_versions(workspace_id,id)
    );
    ALTER TABLE orders ADD FOREIGN KEY(workspace_id,id,current_version_id)
        REFERENCES order_versions(workspace_id,order_id,id);
    CREATE TABLE order_lines(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), workspace_id uuid NOT NULL REFERENCES workspaces,
        order_version_id uuid NOT NULL, stable_line_id uuid NOT NULL, source_row int NOT NULL,
        sku text NOT NULL, name text NOT NULL, qty int NOT NULL CHECK(qty BETWEEN 1 AND 1000000000),
        unit text NOT NULL CHECK(unit='шт'), price numeric(20,2) NOT NULL CHECK(price>0),
        line_total numeric(20,2) NOT NULL CHECK(line_total>0 AND line_total=qty*price),
        vat_rate numeric(5,2) CHECK(vat_rate>=0), created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(workspace_id,id), UNIQUE(workspace_id,order_version_id,sku),
        UNIQUE(workspace_id,order_version_id,stable_line_id),
        FOREIGN KEY(workspace_id,order_version_id) REFERENCES order_versions(workspace_id,id)
    );
    CREATE TRIGGER protect_order_lines BEFORE UPDATE OR DELETE ON order_lines
        FOR EACH ROW EXECUTE FUNCTION reject_edit();
    CREATE TRIGGER protect_order_versions BEFORE UPDATE OR DELETE ON order_versions
        FOR EACH ROW EXECUTE FUNCTION reject_edit();
    """)


def downgrade():
    raise RuntimeError("Restore a verified backup into a separate instance.")
