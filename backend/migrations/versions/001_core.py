"""Core tenant, identity, immutable originals, queue and command log."""

from alembic import op

revision = "001_core"
down_revision = None


def upgrade():
    op.execute("""
    CREATE TABLE workspaces(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        profile text NOT NULL CHECK(profile IN ('local','test','demo')),
        created_at timestamptz NOT NULL DEFAULT now(),
        revision bigint NOT NULL DEFAULT 1
    );
    CREATE UNIQUE INDEX single_workspace ON workspaces ((true));

    CREATE TABLE users(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id uuid NOT NULL REFERENCES workspaces,
        login text NOT NULL, active boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(workspace_id,id), UNIQUE(workspace_id,login)
    );
    CREATE TABLE memberships(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id uuid NOT NULL REFERENCES workspaces,
        user_id uuid NOT NULL, role text NOT NULL,
        active boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now(),
        FOREIGN KEY(workspace_id,user_id) REFERENCES users(workspace_id,id),
        UNIQUE(workspace_id,user_id)
    );
    CREATE TABLE sessions(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id uuid NOT NULL REFERENCES workspaces,
        user_id uuid NOT NULL, fingerprint text NOT NULL UNIQUE,
        created_at timestamptz NOT NULL DEFAULT now(),
        expires_at timestamptz NOT NULL, revoked_at timestamptz,
        FOREIGN KEY(workspace_id,user_id) REFERENCES users(workspace_id,id)
    );
    CREATE TABLE suppliers(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id uuid NOT NULL REFERENCES workspaces,
        external_id text NOT NULL, name text NOT NULL, inn text NOT NULL,
        verified_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(workspace_id,external_id), UNIQUE(workspace_id,id)
    );
    CREATE TABLE supplier_aliases(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id uuid NOT NULL REFERENCES workspaces,
        supplier_id uuid NOT NULL, alias text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(workspace_id,alias),
        FOREIGN KEY(workspace_id,supplier_id) REFERENCES suppliers(workspace_id,id)
    );
    CREATE TABLE blobs(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id uuid NOT NULL REFERENCES workspaces,
        storage_key uuid NOT NULL UNIQUE,
        sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
        media_type text NOT NULL, size_bytes bigint NOT NULL CHECK(size_bytes>0),
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(workspace_id,sha256), UNIQUE(workspace_id,id)
    );
    CREATE TABLE documents(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id uuid NOT NULL REFERENCES workspaces,
        kind text NOT NULL, current_version_id uuid,
        revision bigint NOT NULL DEFAULT 1,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(workspace_id,id), UNIQUE(workspace_id,id,kind)
    );
    CREATE TABLE document_versions(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id uuid NOT NULL REFERENCES workspaces,
        document_id uuid NOT NULL, version_no int NOT NULL CHECK(version_no>0),
        kind text NOT NULL, blob_id uuid NOT NULL, original_filename text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(workspace_id,id), UNIQUE(workspace_id,document_id,id),
        UNIQUE(workspace_id,document_id,version_no), UNIQUE(workspace_id,kind,blob_id),
        FOREIGN KEY(workspace_id,document_id,kind) REFERENCES documents(workspace_id,id,kind),
        FOREIGN KEY(workspace_id,blob_id) REFERENCES blobs(workspace_id,id)
    );
    ALTER TABLE documents ADD FOREIGN KEY(workspace_id,id,current_version_id)
        REFERENCES document_versions(workspace_id,document_id,id);
    CREATE TABLE jobs(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id uuid NOT NULL REFERENCES workspaces,
        document_version_id uuid NOT NULL,
        operation text NOT NULL, pipeline_version text NOT NULL, run_id uuid NOT NULL,
        priority int NOT NULL DEFAULT 0, attempt int NOT NULL DEFAULT 0,
        status text NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','processing','ready','failed','cancelled')),
        next_at timestamptz NOT NULL DEFAULT now(),
        lease_token uuid, leased_until timestamptz, owner text, error_code text,
        cancel_requested boolean NOT NULL DEFAULT false, page_no int NOT NULL DEFAULT 0,
        page_count int NOT NULL DEFAULT 0, input_revision bigint NOT NULL DEFAULT 1,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(workspace_id,id), UNIQUE(workspace_id,document_version_id,operation,pipeline_version,run_id),
        FOREIGN KEY(workspace_id,document_version_id) REFERENCES document_versions(workspace_id,id)
    );
    CREATE INDEX available_jobs ON jobs(workspace_id,status,next_at,priority DESC);
    CREATE TABLE worker_heartbeats(
        workspace_id uuid NOT NULL REFERENCES workspaces,
        owner text NOT NULL, seen_at timestamptz NOT NULL, ocr boolean NOT NULL,
        PRIMARY KEY(workspace_id,owner)
    );
    CREATE TABLE idempotency(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id uuid NOT NULL REFERENCES workspaces,
        actor uuid NOT NULL, operation text NOT NULL, dedup_key text NOT NULL,
        request_hash text NOT NULL, response_code int NOT NULL, response jsonb NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(workspace_id,actor,operation,dedup_key),
        FOREIGN KEY(workspace_id,actor) REFERENCES users(workspace_id,id)
    );
    CREATE TABLE audit_events(
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        workspace_id uuid NOT NULL REFERENCES workspaces, actor uuid,
        command text NOT NULL, object_id uuid NOT NULL, before_ref text, after_ref text,
        reason text, request_id uuid NOT NULL, details jsonb NOT NULL DEFAULT '{}',
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        FOREIGN KEY(workspace_id,actor) REFERENCES users(workspace_id,id)
    );
    CREATE INDEX object_events ON audit_events(workspace_id,object_id,created_at,id);
    CREATE FUNCTION reject_edit() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN RAISE EXCEPTION 'immutable data'; END $$;
    CREATE TRIGGER protect_audit BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION reject_edit();
    CREATE TRIGGER protect_sources BEFORE UPDATE OR DELETE ON document_versions
        FOR EACH ROW EXECUTE FUNCTION reject_edit();
    """)


def downgrade():
    raise RuntimeError("Restore a verified backup into a separate instance.")
