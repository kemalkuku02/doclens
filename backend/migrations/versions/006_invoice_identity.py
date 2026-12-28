"""Index active business identities without discarding competing invoices."""

from alembic import op

revision = "006_invoice_identity"
down_revision = "005_field_events"


def upgrade():
    op.execute("""
    ALTER TABLE order_lines DROP CONSTRAINT order_lines_workspace_id_order_version_id_sku_key;
    CREATE INDEX order_line_keys ON order_lines(workspace_id,order_version_id,sku);
    ALTER TABLE invoices
       ADD COLUMN closed_as text CHECK(closed_as IN ('duplicate','replaced')),
       ADD COLUMN canonical_id uuid,
       ADD COLUMN previous_invoice_id uuid,
       ADD COLUMN edition int NOT NULL DEFAULT 1 CHECK(edition>0),
       ADD CONSTRAINT resolved_to FOREIGN KEY(workspace_id,canonical_id) REFERENCES invoices(workspace_id,id),
       ADD CONSTRAINT version_of FOREIGN KEY(workspace_id,previous_invoice_id) REFERENCES invoices(workspace_id,id),
       ADD CONSTRAINT linked_status CHECK((closed_as IS NULL)=(canonical_id IS NULL) AND id<>canonical_id AND id<>previous_invoice_id);
    CREATE TABLE invoice_claims(
        workspace_id uuid NOT NULL, invoice_id uuid NOT NULL,
        purpose text NOT NULL CHECK(purpose IN ('supplier','inn','order')),
        key_hash text NOT NULL, priority bigserial NOT NULL,
        PRIMARY KEY(workspace_id,invoice_id,purpose),
        FOREIGN KEY(workspace_id,invoice_id) REFERENCES invoices(workspace_id,id)
    );
    CREATE INDEX identity_search ON invoice_claims(workspace_id,purpose,key_hash,priority);
    INSERT INTO invoice_claims(workspace_id,invoice_id,purpose,key_hash)
    SELECT i.workspace_id,i.id,k.purpose,encode(sha256(convert_to(k.value,'UTF8')),'hex')
    FROM invoices i JOIN checks c ON c.workspace_id=i.workspace_id AND c.id=i.current_check_id
    CROSS JOIN LATERAL (VALUES
        ('supplier',i.supplier_id::text||'/'||to_char(i.invoice_date,'YYYY-MM-DD')||'/'||normalize(btrim(i.number),NFC)),
        ('inn',(c.snapshot->'invoice'->>'supplier_inn')||'/'||to_char(i.invoice_date,'YYYY-MM-DD')||'/'||normalize(btrim(i.number),NFC)),
        ('order',CASE WHEN c.mode='two_way' THEN c.snapshot->'order'->>'order_id' END)
    ) AS k(purpose,value)
    WHERE k.value IS NOT NULL ORDER BY i.created_at,i.id
    """)


def downgrade():
    raise RuntimeError("Restore a verified backup into a separate instance.")
