"""Storage-level primitives shared by the queue and interactive commands."""

from collections import Counter
from dataclasses import asdict, dataclass
from uuid import UUID, uuid4

from doclens.application.commands import pack
from doclens.application.errors import Problem, missing
from doclens.domain.allocations import Assignment
from doclens.storage.db import Row, UnitOfWork

PIPELINE = "document-3"


def enqueue(u: UnitOfWork, source: UUID, pages: int, revision: int = 1) -> UUID:
    run = uuid4()
    job = uuid4()
    u.execute(
        """INSERT INTO jobs(id,workspace_id,document_version_id,operation,pipeline_version,run_id,page_count,input_revision)
            VALUES(:id,:ws,:src,'extract',:pipeline,:run,:pages,:rev)""",
        id=job,
        src=source,
        pipeline=PIPELINE,
        run=run,
        pages=pages,
        rev=revision,
    )
    return job


def get_job(u: UnitOfWork, job_id: UUID) -> Row:
    row = u.find(
        """SELECT j.id,j.status,j.attempt,j.page_no,j.page_count,j.error_code,j.cancel_requested,
                j.created_at,j.next_at,j.input_revision AS revision,i.id AS invoice_id,
                CASE WHEN j.id<>i.job_id OR i.current_check_id IS NOT NULL OR j.input_revision<>i.revision THEN ARRAY[]::text[]
                     WHEN j.status IN ('failed','cancelled') THEN ARRAY['retry']
                     WHEN j.status IN ('queued','processing') AND NOT j.cancel_requested THEN ARRAY['cancel']
                     ELSE ARRAY[]::text[] END AS allowed_actions
            FROM jobs j JOIN invoices i ON i.workspace_id=j.workspace_id AND i.document_version_id=j.document_version_id
            WHERE j.workspace_id=:ws AND j.id=:id""",
        id=job_id,
    )
    if row is None:
        raise missing()
    return row


@dataclass(frozen=True, slots=True)
class StockCommand:
    u: UnitOfWork
    order_id: UUID
    decision_id: UUID
    ledger_revision: int


@dataclass(frozen=True, slots=True)
class Allocate(StockCommand):
    check_id: UUID
    plan: tuple[Assignment, ...]


@dataclass(frozen=True, slots=True)
class Reverse(StockCommand):
    previous: UUID
    allocation_ids: frozenset[UUID]


@dataclass(frozen=True, slots=True)
class AllocationReceipt:
    ledger_revision: int
    movement_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class Reversal:
    ledger_revision: int
    movement_ids: tuple[UUID, ...]
    reversed_ids: frozenset[UUID]


def commit_allocation(command: Allocate) -> AllocationReceipt:
    """Append the complete verified plan in the caller's open transaction."""
    rows = command.u.rows(
        """
       INSERT INTO allocations(workspace_id,order_id,decision_id,ledger_revision,check_id,
            invoice_line_id,order_line_id,receipt_line_id,qty)
       SELECT :ws,:order,:decision,:revision,:check,invoice_line_id,order_line_id,receipt_line_id,qty
       FROM jsonb_to_recordset(CAST(:plan AS jsonb)) AS p(invoice_line_id uuid,order_line_id uuid,receipt_line_id uuid,qty int)
       RETURNING id,invoice_line_id,order_line_id,receipt_line_id,qty""",
        order=command.order_id,
        decision=command.decision_id,
        revision=command.ledger_revision,
        check=command.check_id,
        plan=pack([asdict(part) for part in command.plan]),
    )
    written = Counter(
        Assignment(
            str(row["invoice_line_id"]),
            str(row["order_line_id"]),
            str(row["receipt_line_id"]),
            row["qty"],
        )
        for row in rows
    )
    if not command.plan or written != Counter(command.plan):
        raise Problem(
            503,
            "INCOMPLETE_ALLOCATION",
            "Не удалось записать весь план. Согласование отменено.",
        )
    return AllocationReceipt(command.ledger_revision, tuple(r["id"] for r in rows))


def reverse_allocation(command: Reverse) -> Reversal:
    rows = command.u.rows(
        """
       INSERT INTO reversals(workspace_id,order_id,decision_id,ledger_revision,previous_decision_id,reversed_id)
       SELECT :ws,:order,:decision,:revision,:previous,id FROM allocations
       WHERE workspace_id=:ws AND order_id=:order AND decision_id=:previous ORDER BY id RETURNING id,reversed_id""",
        order=command.order_id,
        decision=command.decision_id,
        revision=command.ledger_revision,
        previous=command.previous,
    )
    reversed_ids = frozenset(r["reversed_id"] for r in rows)
    if (
        not rows
        or reversed_ids != command.allocation_ids
        or len(rows) != len(reversed_ids)
    ):
        raise Problem(
            503,
            "INCOMPLETE_REVERSAL",
            "Не удалось отменить все распределения. Решение сохранено без изменений.",
        )
    return Reversal(command.ledger_revision, tuple(r["id"] for r in rows), reversed_ids)
