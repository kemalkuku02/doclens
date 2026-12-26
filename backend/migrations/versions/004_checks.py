"""Keep raw extraction data, projections and immutable business snapshots distinct."""

from alembic import op

revision = "004_checks"
down_revision = "003_invoices"


def upgrade():
    op.execute("""
    CREATE TABLE extraction_runs (
      id uuid PRIMARY KEY, workspace_id uuid NOT NULL REFERENCES workspaces, invoice_id uuid NOT NULL,
      document_version_id uuid NOT NULL, job_id uuid NOT NULL, pipeline_version text NOT NULL,
      extractor_version text NOT NULL, source_hash text NOT NULL, diagnostics jsonb NOT NULL,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE(workspace_id,id), UNIQUE(workspace_id,invoice_id,id), UNIQUE(workspace_id,job_id),
      FOREIGN KEY(workspace_id,invoice_id) REFERENCES invoices(workspace_id,id),
      FOREIGN KEY(workspace_id,document_version_id) REFERENCES document_versions(workspace_id,id),
      FOREIGN KEY(workspace_id,job_id) REFERENCES jobs(workspace_id,id)
    );
    CREATE TABLE pages (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), workspace_id uuid NOT NULL, run_id uuid NOT NULL,
      page_no int NOT NULL CHECK(page_no BETWEEN 1 AND 20), width int NOT NULL CHECK(width>0),
      height int NOT NULL CHECK(height>0), transforms jsonb NOT NULL, engine text NOT NULL,
      preview_blob_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
      UNIQUE(workspace_id,run_id,id), UNIQUE(workspace_id,run_id,page_no),
      FOREIGN KEY(workspace_id,run_id) REFERENCES extraction_runs(workspace_id,id),
      FOREIGN KEY(workspace_id,preview_blob_id) REFERENCES blobs(workspace_id,id)
    );
    CREATE TABLE invoice_lines (
      id uuid PRIMARY KEY, workspace_id uuid NOT NULL, run_id uuid NOT NULL, position int NOT NULL,
      sku text, name text, qty int CHECK(qty BETWEEN 1 AND 1000000000), unit text,
      price numeric(20,2), line_total numeric(20,2), vat_rate numeric(5,2),
      created_at timestamptz NOT NULL DEFAULT now(),
      UNIQUE(workspace_id,id), UNIQUE(workspace_id,run_id,id), UNIQUE(workspace_id,run_id,position),
      FOREIGN KEY(workspace_id,run_id) REFERENCES extraction_runs(workspace_id,id)
    );
    CREATE TABLE field_values (
      id uuid PRIMARY KEY, workspace_id uuid NOT NULL, run_id uuid NOT NULL, line_id uuid,
      path text NOT NULL, field_type text NOT NULL, raw_text text, normalized_value jsonb, effective_value jsonb,
      confidence double precision CHECK(confidence BETWEEN 0 AND 1), engine text NOT NULL,
      status text NOT NULL CHECK(status IN ('parsed','uncertain','missing')), reasons jsonb NOT NULL, alternatives jsonb NOT NULL,
      verification text NOT NULL DEFAULT 'unreviewed' CHECK(verification IN ('unreviewed','confirmed','corrected')),
      created_at timestamptz NOT NULL DEFAULT now(),
      UNIQUE(workspace_id,id), UNIQUE(workspace_id,run_id,id), UNIQUE(workspace_id,run_id,path),
      FOREIGN KEY(workspace_id,run_id) REFERENCES extraction_runs(workspace_id,id),
      FOREIGN KEY(workspace_id,run_id,line_id) REFERENCES invoice_lines(workspace_id,run_id,id)
    );
    CREATE TABLE field_evidence (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), workspace_id uuid NOT NULL, run_id uuid NOT NULL,
      field_id uuid NOT NULL, page_id uuid NOT NULL, bbox double precision[] NOT NULL,
      polygon jsonb NOT NULL, engine text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
      CHECK(cardinality(bbox)=4 AND bbox[1]>=0 AND bbox[2]>=0 AND bbox[3]<=1 AND bbox[4]<=1
          AND bbox[1]<bbox[3] AND bbox[2]<bbox[4]),
      FOREIGN KEY(workspace_id,run_id,field_id) REFERENCES field_values(workspace_id,run_id,id),
      FOREIGN KEY(workspace_id,run_id,page_id) REFERENCES pages(workspace_id,run_id,id)
    );
    CREATE INDEX evidence_by_field ON field_evidence(workspace_id,field_id);
    CREATE TABLE policies (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), workspace_id uuid NOT NULL REFERENCES workspaces,
      version text NOT NULL, rules jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
      UNIQUE(workspace_id,id), UNIQUE(workspace_id,version)
    );
    CREATE TABLE checks (
      id uuid PRIMARY KEY, workspace_id uuid NOT NULL, invoice_id uuid NOT NULL, run_id uuid NOT NULL,
      order_version_id uuid, policy_id uuid NOT NULL, input_revision bigint NOT NULL, input_digest text NOT NULL,
      mode text NOT NULL CHECK(mode IN ('two_way','three_way')), as_of timestamptz NOT NULL,
      status text NOT NULL CHECK(status IN ('not_run','blocked','differences','matched')),
      snapshot jsonb NOT NULL, monetary_breakdown jsonb, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE(workspace_id,id), UNIQUE(workspace_id,invoice_id,id), UNIQUE(workspace_id,invoice_id,input_revision),
      FOREIGN KEY(workspace_id,invoice_id,run_id) REFERENCES extraction_runs(workspace_id,invoice_id,id),
      FOREIGN KEY(workspace_id,order_version_id) REFERENCES order_versions(workspace_id,id),
      FOREIGN KEY(workspace_id,policy_id) REFERENCES policies(workspace_id,id)
    );
    ALTER TABLE invoices ADD CONSTRAINT current_check_fk FOREIGN KEY(workspace_id,id,current_check_id)
           REFERENCES checks(workspace_id,invoice_id,id);
    CREATE TABLE check_lines (
      id uuid PRIMARY KEY DEFAULT gen_random_uuid(), workspace_id uuid NOT NULL, check_id uuid NOT NULL,
      invoice_line_id uuid NOT NULL, order_line_id uuid, monetary_breakdown jsonb,
      created_at timestamptz NOT NULL DEFAULT now(),
      UNIQUE(workspace_id,check_id,invoice_line_id),
      FOREIGN KEY(workspace_id,check_id) REFERENCES checks(workspace_id,id),
      FOREIGN KEY(workspace_id,invoice_line_id) REFERENCES invoice_lines(workspace_id,id)
    );
    CREATE TABLE findings (
      id uuid NOT NULL, workspace_id uuid NOT NULL, check_id uuid NOT NULL, code text NOT NULL, location text NOT NULL,
      args jsonb NOT NULL, evidence_refs jsonb NOT NULL, severity text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY(workspace_id,check_id,id),
      FOREIGN KEY(workspace_id,check_id) REFERENCES checks(workspace_id,id)
    );
    CREATE INDEX open_items ON findings(workspace_id,check_id,code);
    """)
    for name in (
        "policies",
        "extraction_runs",
        "pages",
        "field_evidence",
        "checks",
        "check_lines",
        "findings",
    ):
        op.execute(
            f"CREATE TRIGGER protect_{name} BEFORE UPDATE OR DELETE ON {name} FOR EACH ROW EXECUTE FUNCTION reject_edit()"
        )


def downgrade():
    raise RuntimeError("Restore a verified backup into a separate instance.")
