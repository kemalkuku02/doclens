"""Write the projections and the immutable snapshots under the caller's row lock."""

from uuid import UUID

from doclens.application.commands import Data, pack
from doclens.storage.db import UnitOfWork


def insert_run(u: UnitOfWork, view: Data, job: UUID, pipeline: str) -> None:
    run = view["run_id"]
    u.execute(
        """INSERT INTO extraction_runs(id,workspace_id,invoice_id,document_version_id,job_id,
        pipeline_version,extractor_version,source_hash,diagnostics)
        VALUES(:run,:ws,:invoice,:src,:job,:pipe,:engine,:sha,CAST(:diagnostics AS jsonb))""",
        run=run,
        invoice=view["invoice_id"],
        src=view["document_version_id"],
        job=job,
        pipe=pipeline,
        engine=view["extractor_version"],
        sha=view["source_hash"],
        diagnostics=pack(view["diagnostics"]),
    )
    for page in view["pages"]:
        u.execute(
            """INSERT INTO pages(workspace_id,run_id,page_no,width,height,transforms,engine,preview_blob_id)
            VALUES(:ws,:run,:n,:width,:height,CAST(:meta AS jsonb),:engine,:preview)""",
            run=run,
            n=page["page_no"],
            width=page["width"],
            height=page["height"],
            meta=pack(page["transforms"]),
            engine=page["engine"],
            preview=page.pop("preview_blob_id"),
        )
    write_lines(u, view)
    write_fields(u, run, view["fields"])


def write_lines(u: UnitOfWork, view: Data) -> None:
    lines = [{**line, "position": i} for i, line in enumerate(view["invoice"]["lines"])]
    u.execute(
        """INSERT INTO invoice_lines(id,workspace_id,run_id,position,sku,name,qty,unit,price,line_total,vat_rate)
        SELECT line_id,:ws,:run,position,sku,name,qty,unit,price,line_total,vat_rate FROM
        jsonb_to_recordset(CAST(:lines AS jsonb)) AS l(line_id uuid,position int,sku text,name text,qty int,
            unit text,price numeric,line_total numeric,vat_rate numeric)
        ON CONFLICT(id) DO UPDATE SET position=excluded.position,sku=excluded.sku,name=excluded.name,
        qty=excluded.qty,unit=excluded.unit,price=excluded.price,line_total=excluded.line_total,vat_rate=excluded.vat_rate
        WHERE invoice_lines.run_id=:run AND invoice_lines.workspace_id=:ws""",
        run=view["run_id"],
        lines=pack(lines),
    )


def write_fields(u: UnitOfWork, run: str, fields: list[Data]) -> None:
    u.execute(
        """INSERT INTO field_values(id,workspace_id,run_id,line_id,path,field_type,raw_text,normalized_value,
         effective_value,engine,confidence,status,reasons,alternatives,verification)
         SELECT id,:ws,:run,line_id,path,field_type,raw_text,normalized_value,effective_value,engine,confidence,
         status,reasons,alternatives,verification FROM jsonb_to_recordset(CAST(:data AS jsonb))
         AS f(id uuid,line_id uuid,path text,field_type text,raw_text text,normalized_value jsonb,effective_value jsonb,
              engine text,confidence float,status text,reasons jsonb,alternatives jsonb, verification text)""",
        run=run,
        data=pack(fields),
    )
    refs = [dict(ref, field_id=f["id"]) for f in fields for ref in f["evidence"]]
    result = u.execute(
        """INSERT INTO field_evidence(workspace_id,run_id,field_id,page_id,bbox,polygon,engine)
         SELECT :ws,:run,r.field_id,p.id,r.bbox,r.polygon,r.engine
         FROM jsonb_to_recordset(CAST(:data AS jsonb)) AS r(field_id uuid,page_no int,bbox float[],polygon jsonb,engine text)
         JOIN pages p ON p.workspace_id=:ws AND p.run_id=:run AND p.page_no=r.page_no""",
        run=run,
        data=pack(refs),
    )
    if result.rowcount != len(refs):
        raise ValueError("Missing evidence page")


def store_snapshot(u: UnitOfWork, view: Data) -> None:
    check = view["check"]
    invoice = view["invoice"]
    policy = check["policy"]
    u.execute(
        """INSERT INTO policies(workspace_id,version,rules) VALUES(:ws,:version,CAST(:policy AS jsonb))
        ON CONFLICT(workspace_id,version) DO NOTHING""",
        version=policy["version"],
        policy=pack(policy),
    )
    p = u.one(
        "SELECT id,rules FROM policies WHERE workspace_id=:ws AND version=:version",
        version=policy["version"],
    )
    if p["rules"] != policy:
        raise ValueError("Policy version must change before a rule update")
    order_id = check["input_versions"]["order"]
    u.execute(
        """INSERT INTO checks(id,workspace_id,invoice_id,run_id,order_version_id,policy_id,input_revision,
        input_digest,mode,as_of,status,snapshot,monetary_breakdown,historical)
        VALUES(:id,:ws,:invoice,:run,:order,:policy,:revision,:digest,:mode,:time,:status,
         CAST(:data AS jsonb),CAST(:money AS jsonb),:historical)""",
        id=check["id"],
        invoice=view["invoice_id"],
        run=view["run_id"],
        order=order_id,
        policy=p["id"],
        revision=view["revision"],
        digest=check["input_digest"],
        mode=check["mode"],
        time=check["as_of"],
        status=check["check_status"],
        data=pack(view),
        money=pack(check["amounts"]),
        historical=check.get("historical", False),
    )
    pairs = {pair["line_id"]: pair for pair in check["pairs"]}
    lines = [
        {"line_id": line["line_id"], "pair": pairs.get(line["line_id"])}
        for line in invoice["lines"]
    ]
    u.execute(
        """INSERT INTO check_lines(workspace_id,check_id,invoice_line_id,order_line_id,monetary_breakdown)
       SELECT :ws,:check,line_id,CAST(pair->>'order_line_id' AS uuid),pair->'amounts'
         FROM jsonb_to_recordset(CAST(:lines AS jsonb)) AS r(line_id uuid,pair jsonb)""",
        check=check["id"],
        lines=pack(lines),
    )
    u.execute(
        """INSERT INTO findings(id,workspace_id,check_id,code,location,args,evidence_refs,severity)
       SELECT CAST(f->>'id' AS uuid),:ws,:check,f->>'code',f->>'path',f,f->'evidence_refs',f->>'severity'
          FROM jsonb_array_elements(CAST(:findings AS jsonb)) AS f""",
        check=check["id"],
        findings=pack(check["findings"]),
    )
    if check.get("historical"):
        return
    u.execute(
        """UPDATE invoices SET revision=:revision,current_check_id=:check,order_version_id=:order,supplier_id=:supplier,
         number=:number,invoice_date=:date,currency=:currency,vat_included=:vat,vat_total=:tax,total=:total
         WHERE workspace_id=:ws AND id=:id""",
        revision=view["revision"],
        check=check["id"],
        order=order_id,
        supplier=view.get("supplier_id"),
        id=view["invoice_id"],
        number=invoice.get("number"),
        date=invoice.get("date"),
        currency=invoice.get("currency"),
        vat=invoice.get("vat_included"),
        tax=invoice.get("vat_total"),
        total=invoice.get("total"),
    )
