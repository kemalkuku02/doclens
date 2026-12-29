"""Atomic, append-only relationships between approved invoices and receipt lots."""

from alembic import op

revision = "010_allocations"
down_revision = "009_historical"


def upgrade():
    op.execute("""
    ALTER TABLE stock_events DROP CONSTRAINT stock_events_kind_check;
    ALTER TABLE stock_events ADD CHECK(kind IN ('order','receipt','return','allocation','reversal'));
    ALTER TABLE check_lines ADD UNIQUE(workspace_id,check_id,invoice_line_id,order_line_id);
    ALTER TABLE decisions ADD UNIQUE(workspace_id,id,previous_decision_id);

    CREATE TABLE allocations (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), workspace_id uuid NOT NULL, check_id uuid NOT NULL,
      decision_id uuid NOT NULL, order_id uuid NOT NULL, ledger_revision bigint NOT NULL,
      invoice_line_id uuid NOT NULL, order_line_id uuid NOT NULL, receipt_line_id uuid NOT NULL,
      qty int NOT NULL CHECK(qty BETWEEN 1 AND 1000000000),
      UNIQUE(workspace_id,id), UNIQUE(workspace_id,order_id,decision_id,id),
      UNIQUE(workspace_id,decision_id,invoice_line_id,receipt_line_id),
      FOREIGN KEY(workspace_id,check_id,decision_id) REFERENCES decisions(workspace_id,check_id,id),
      FOREIGN KEY(workspace_id,check_id,invoice_line_id,order_line_id)
        REFERENCES check_lines(workspace_id,check_id,invoice_line_id,order_line_id),
      FOREIGN KEY(workspace_id,order_id,order_line_id,receipt_line_id)
        REFERENCES receipt_lines(workspace_id,order_id,order_line_id,id),
      FOREIGN KEY(workspace_id,order_id,ledger_revision,decision_id)
        REFERENCES stock_events(workspace_id,order_id,revision,event_id)
    );
    CREATE INDEX allocations_by_lot ON allocations(workspace_id,receipt_line_id);
    CREATE INDEX allocations_by_revision ON allocations(workspace_id,order_id,ledger_revision);
    CREATE TABLE reversals (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(),workspace_id uuid NOT NULL,
      order_id uuid NOT NULL, ledger_revision bigint NOT NULL, decision_id uuid NOT NULL,
      previous_decision_id uuid NOT NULL, reversed_id uuid NOT NULL,
      UNIQUE(workspace_id,id),UNIQUE(workspace_id,reversed_id),
      FOREIGN KEY(workspace_id,decision_id,previous_decision_id)
        REFERENCES decisions(workspace_id,id,previous_decision_id),
      FOREIGN KEY(workspace_id,order_id,previous_decision_id,reversed_id)
        REFERENCES allocations(workspace_id,order_id,decision_id,id),
      FOREIGN KEY(workspace_id,order_id,ledger_revision,decision_id)
        REFERENCES stock_events(workspace_id,order_id,revision,event_id)
    );
    CREATE INDEX reversals_by_decision ON reversals(workspace_id,decision_id);
    CREATE INDEX reversals_by_revision ON reversals(workspace_id,order_id,ledger_revision);

    CREATE TABLE allocation_reviews (
      workspace_id uuid NOT NULL,return_id uuid NOT NULL,allocation_id uuid NOT NULL,
      PRIMARY KEY(workspace_id,return_id,allocation_id),
      FOREIGN KEY(workspace_id,return_id) REFERENCES returns(workspace_id,id),
      FOREIGN KEY(workspace_id,allocation_id) REFERENCES allocations(workspace_id,id)
    );
    CREATE INDEX reviews_by_allocation ON allocation_reviews(workspace_id,allocation_id);
    """)
    for table in ("allocations", "reversals", "allocation_reviews"):
        op.execute(
            f"CREATE TRIGGER protect_{table} BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION reject_edit()"
        )


def downgrade():
    raise RuntimeError(
        "Preserve allocations and reversals. Restore into a new profile."
    )
