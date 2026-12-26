"""Append-only verification events and immutable extraction facts."""

from alembic import op

revision = "005_field_events"
down_revision = "004_checks"


def upgrade():
    op.execute("""
    CREATE TABLE field_events (
      id uuid PRIMARY KEY, workspace_id uuid NOT NULL, invoice_id uuid NOT NULL,
      field_id uuid NOT NULL, base_check_id uuid NOT NULL, actor_id uuid NOT NULL,
      request_id uuid NOT NULL, operation text NOT NULL CHECK(operation IN ('correct_field','confirm_field')),
      previous_value jsonb, new_value jsonb NOT NULL, reason text,
      origin text NOT NULL CHECK(origin IN ('manual','source')), evidence jsonb NOT NULL,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      CHECK(operation='confirm_field' OR (reason IS NOT NULL AND length(trim(reason))>0)),
      FOREIGN KEY(workspace_id,invoice_id,base_check_id) REFERENCES checks(workspace_id,invoice_id,id),
      FOREIGN KEY(workspace_id,field_id) REFERENCES field_values(workspace_id,id),
      FOREIGN KEY(workspace_id,actor_id) REFERENCES users(workspace_id,id)
    );
    CREATE INDEX field_history ON field_events(workspace_id,field_id,created_at);
    CREATE TRIGGER protect_field_events BEFORE UPDATE OR DELETE ON field_events FOR EACH ROW EXECUTE FUNCTION reject_edit();
    CREATE TRIGGER protect_raw_fields BEFORE DELETE OR UPDATE OF id,workspace_id,run_id,line_id,field_type,raw_text,
      normalized_value,confidence,engine,status,reasons,alternatives,created_at ON field_values
      FOR EACH ROW EXECUTE FUNCTION reject_edit()
    """)


def downgrade():
    raise RuntimeError("Restore a verified backup into a separate instance.")
