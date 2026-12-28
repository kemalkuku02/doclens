"""Immutable decisions per check and constraints for currently accepted identities."""

from alembic import op

revision = "007_decisions"
down_revision = "006_invoice_identity"


def upgrade():
    op.execute("""
    CREATE TABLE decisions (
      id uuid PRIMARY KEY, workspace_id uuid NOT NULL, invoice_id uuid NOT NULL, check_id uuid NOT NULL,
      version int NOT NULL CHECK(version>0), revision bigint NOT NULL, actor uuid NOT NULL,
      decision text NOT NULL CHECK(decision IN ('accepted','disputed','reversed')),
      reason text, reason_by_finding jsonb NOT NULL CHECK(jsonb_typeof(reason_by_finding)='object'),
      previous_decision_id uuid, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE(workspace_id,id), UNIQUE(workspace_id,check_id,id),
      UNIQUE(workspace_id,check_id,version), UNIQUE(workspace_id,invoice_id,revision),
      FOREIGN KEY(workspace_id,invoice_id,check_id) REFERENCES checks(workspace_id,invoice_id,id),
      FOREIGN KEY(workspace_id,actor) REFERENCES users(workspace_id,id),
      FOREIGN KEY(workspace_id,check_id,previous_decision_id) REFERENCES decisions(workspace_id,check_id,id),
      CHECK((version=1)=(previous_decision_id IS NULL)),
      CHECK(decision='accepted' OR NULLIF(btrim(reason),'') IS NOT NULL),
      CHECK(decision<>'reversed' OR previous_decision_id IS NOT NULL)
    );
    CREATE TABLE accepted_findings (
      workspace_id uuid NOT NULL, decision_id uuid NOT NULL, check_id uuid NOT NULL, finding_id uuid NOT NULL,
      reason text NOT NULL CHECK(btrim(reason)<>''),
      PRIMARY KEY(workspace_id,decision_id,finding_id),
      FOREIGN KEY(workspace_id,check_id,decision_id) REFERENCES decisions(workspace_id,check_id,id),
      FOREIGN KEY(workspace_id,check_id,finding_id) REFERENCES findings(workspace_id,check_id,id)
    );
    CREATE TABLE active_acceptances (
      workspace_id uuid NOT NULL, purpose text NOT NULL CHECK(purpose IN ('supplier','inn','order')),
      key_hash text NOT NULL, decision_id uuid NOT NULL,
      PRIMARY KEY(workspace_id,purpose,key_hash),
      FOREIGN KEY(workspace_id,decision_id) REFERENCES decisions(workspace_id,id),
      UNIQUE(workspace_id,decision_id,purpose)
    );
    CREATE TRIGGER protect_decisions BEFORE UPDATE OR DELETE ON decisions FOR EACH ROW EXECUTE FUNCTION reject_edit();
    CREATE TRIGGER protect_accepted_findings BEFORE UPDATE OR DELETE ON accepted_findings FOR EACH ROW EXECUTE FUNCTION reject_edit();
    """)


def downgrade():
    raise RuntimeError(
        "Preserve recorded decisions. Restore a verified backup to roll back."
    )
