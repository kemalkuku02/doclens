-- Disposable list timing fixture. Deliberately only the feed projection, not 10k extracted originals.
BEGIN;
DO $$ BEGIN
  IF current_database() !~ '^doclens_test_[a-f0-9]{12}$'
     OR (SELECT profile FROM workspaces) IS DISTINCT FROM 'test'
     OR (SELECT count(*) FROM invoices) <> 11 THEN
    RAISE EXCEPTION 'Requires a fresh test workload';
  END IF;
END $$;
CREATE TEMP TABLE feed_inputs ON COMMIT DROP AS
SELECT id AS ws,n,gen_random_uuid() AS blob,gen_random_uuid() AS doc,
  gen_random_uuid() AS src,gen_random_uuid() AS job,gen_random_uuid() AS run,
  gen_random_uuid() AS inv,gen_random_uuid() AS check_id,
  encode(sha256(convert_to('test-archive-'||n,'UTF8')),'hex') AS sha
FROM workspaces CROSS JOIN generate_series(1,9989) AS n;
CREATE TEMP TABLE template ON COMMIT DROP AS
SELECT * FROM checks WHERE order_version_id IS NULL ORDER BY created_at LIMIT 1;
INSERT INTO blobs(id,workspace_id,storage_key,sha256,media_type,size_bytes)
SELECT blob,ws,gen_random_uuid(),sha,'application/pdf',15000 FROM feed_inputs;
INSERT INTO documents(id,workspace_id,kind) SELECT doc,ws,'invoices' FROM feed_inputs;
INSERT INTO document_versions(id,workspace_id,document_id,version_no,kind,blob_id,original_filename)
SELECT src,ws,doc,1,'invoices',blob,'archive-'||n||'.pdf' FROM feed_inputs;
UPDATE documents SET current_version_id=src FROM feed_inputs WHERE documents.id=doc;
INSERT INTO jobs(id,workspace_id,document_version_id,operation,pipeline_version,run_id,attempt,status,page_count,page_no)
SELECT job,ws,src,'extract','document-3',run,1,'ready',1,1 FROM feed_inputs;
INSERT INTO invoices(id,workspace_id,document_version_id,job_id,number,invoice_date,currency,total,created_at)
SELECT inv,ws,src,job,n::text,DATE '2026-03-10','RUB',52000.00,now()-n*interval '1 minute' FROM feed_inputs;
INSERT INTO extraction_runs(id,workspace_id,invoice_id,document_version_id,job_id,pipeline_version,extractor_version,source_hash,diagnostics)
SELECT run,ws,inv,src,job,'document-3','text-2',sha,'[]'::jsonb FROM feed_inputs;
INSERT INTO checks(id,workspace_id,invoice_id,run_id,policy_id,input_revision,input_digest,mode,as_of,status,snapshot,monetary_breakdown)
SELECT f.check_id,ws,inv,run,t.policy_id,1,sha,t.mode,t.as_of,t.status,t.snapshot||
  jsonb_build_object('invoice_id',inv,'job_id',job,'document_version_id',src,'source_hash',sha),t.monetary_breakdown
FROM feed_inputs f CROSS JOIN template t;
UPDATE invoices i SET current_check_id=f.check_id FROM feed_inputs f WHERE f.inv=i.id;
COMMIT;
ANALYZE;
SELECT count(*) FROM invoices;
