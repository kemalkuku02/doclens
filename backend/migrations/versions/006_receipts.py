"""Append-only stock events, document lines, returns and reviewed mode changes."""

from alembic import op

revision = "008_receipts"
down_revision = "007_decisions"


def upgrade():
    op.execute("""
    CREATE TABLE stock_events(
        workspace_id uuid NOT NULL, order_id uuid NOT NULL, revision bigint NOT NULL CHECK(revision>0),
        order_version_id uuid NOT NULL, kind text NOT NULL CHECK(kind IN ('order','receipt','return')),
        event_id uuid NOT NULL, posted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(workspace_id,order_id,revision),
        UNIQUE(workspace_id,order_id,revision,event_id),
        UNIQUE(workspace_id,kind,event_id),
        FOREIGN KEY(workspace_id,order_id,order_version_id)
          REFERENCES order_versions(workspace_id,order_id,id)
    );
    INSERT INTO stock_events(workspace_id,order_id,revision,order_version_id,kind,event_id,posted_at)
       SELECT workspace_id,order_id,(data->>'ledger_revision')::bigint,id,'order',id,created_at
       FROM order_versions;
    CREATE INDEX stock_at ON stock_events(workspace_id,order_id,posted_at,revision);

    CREATE TABLE receipts(
        id uuid PRIMARY KEY, workspace_id uuid NOT NULL, order_id uuid NOT NULL,
        order_version_id uuid NOT NULL, ledger_revision bigint NOT NULL,
        receipt_number text NOT NULL CHECK(btrim(receipt_number)<>''),
        receipt_date date NOT NULL, received_at timestamptz NOT NULL,
        source_timezone text NOT NULL, time_precision text NOT NULL CHECK(time_precision IN ('day','instant')),
        source_version_id uuid NOT NULL, actor uuid NOT NULL,
        UNIQUE(workspace_id,id), UNIQUE(workspace_id,source_version_id),
        UNIQUE(workspace_id,order_id,order_version_id,id),
        UNIQUE(workspace_id,order_id,receipt_number),
        FOREIGN KEY(workspace_id,order_id,ledger_revision,id)
            REFERENCES stock_events(workspace_id,order_id,revision,event_id),
        FOREIGN KEY(workspace_id,order_id,order_version_id) REFERENCES order_versions(workspace_id,order_id,id),
        FOREIGN KEY(workspace_id,source_version_id) REFERENCES document_versions(workspace_id,id),
        FOREIGN KEY(workspace_id,actor) REFERENCES users(workspace_id,id)
    );
    CREATE TABLE receipt_lines(
        id uuid PRIMARY KEY, workspace_id uuid NOT NULL, order_id uuid NOT NULL,
        order_version_id uuid NOT NULL, receipt_id uuid NOT NULL, order_line_id uuid NOT NULL,
        source_row int NOT NULL CHECK(source_row>=2), qty int NOT NULL CHECK(qty BETWEEN 1 AND 1000000000),
        UNIQUE(workspace_id,id), UNIQUE(workspace_id,order_id,id),
        UNIQUE(workspace_id,order_id,order_line_id,id),
        UNIQUE(workspace_id,receipt_id,source_row), UNIQUE(workspace_id,receipt_id,order_line_id),
        FOREIGN KEY(workspace_id,order_id,order_version_id,receipt_id)
           REFERENCES receipts(workspace_id,order_id,order_version_id,id),
        FOREIGN KEY(workspace_id,order_version_id,order_line_id)
           REFERENCES order_lines(workspace_id,order_version_id,stable_line_id)
    );
    CREATE TABLE returns(
        id uuid PRIMARY KEY, workspace_id uuid NOT NULL, order_id uuid NOT NULL, ledger_revision bigint NOT NULL,
        receipt_line_id uuid NOT NULL, return_number text NOT NULL CHECK(btrim(return_number)<>''),
        returned_at timestamptz NOT NULL, qty int NOT NULL CHECK(qty BETWEEN 1 AND 1000000000),
        reason text NOT NULL CHECK(btrim(reason)<>''), actor uuid NOT NULL,
        UNIQUE(workspace_id,id), UNIQUE(workspace_id,order_id,return_number),
        FOREIGN KEY(workspace_id,order_id,ledger_revision,id)
           REFERENCES stock_events(workspace_id,order_id,revision,event_id),
        FOREIGN KEY(workspace_id,order_id,receipt_line_id) REFERENCES receipt_lines(workspace_id,order_id,id),
        FOREIGN KEY(workspace_id,actor) REFERENCES users(workspace_id,id)
    );
    CREATE INDEX returns_by_lot ON returns(workspace_id,receipt_line_id,ledger_revision);
    CREATE TABLE mode_reviews(
        workspace_id uuid NOT NULL, order_id uuid NOT NULL, previous_version_id uuid NOT NULL,
        order_version_id uuid NOT NULL, actor uuid NOT NULL, reason text NOT NULL CHECK(btrim(reason)<>''),
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(workspace_id,order_version_id),
        FOREIGN KEY(workspace_id,order_id,previous_version_id) REFERENCES order_versions(workspace_id,order_id,id),
        FOREIGN KEY(workspace_id,order_id,order_version_id) REFERENCES order_versions(workspace_id,order_id,id),
        FOREIGN KEY(workspace_id,actor) REFERENCES users(workspace_id,id)
    );
    """)
    for name in (
        "stock_events",
        "receipts",
        "receipt_lines",
        "returns",
        "mode_reviews",
    ):
        op.execute(
            f"CREATE TRIGGER protect_{name} BEFORE UPDATE OR DELETE ON {name}"
            " FOR EACH ROW EXECUTE FUNCTION reject_edit()"
        )


def downgrade():
    raise RuntimeError("Preserve the warehouse journal. Restore into a new profile.")
