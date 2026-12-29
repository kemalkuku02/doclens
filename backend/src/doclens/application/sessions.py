import hashlib
import secrets
from dataclasses import dataclass
from uuid import UUID, uuid4

from doclens.application.errors import Problem, unauthorized
from doclens.storage.db import Database, UnitOfWork


@dataclass(frozen=True)
class Actor:
    workspace_id: UUID
    user_id: UUID
    session_id: UUID
    role: str
    login: str


def fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def csrf(token: str) -> str:
    return fingerprint("csrf/" + token)


def issue_code(db: Database) -> str:
    code = secrets.token_urlsafe(18)
    with db.open_uow(db.workspace_id) as u:
        u.require_writable()
        u.execute(
            """INSERT INTO login_codes(workspace_id,fingerprint,expires_at)
           VALUES (:ws,:digest,now()+interval '10 minutes')
           ON CONFLICT(workspace_id) DO UPDATE SET fingerprint=excluded.fingerprint,expires_at=excluded.expires_at""",
            digest=fingerprint(code),
        )
    return code


def enter(db: Database, code: str | None) -> str:
    token = secrets.token_urlsafe(32)
    with db.open_uow(db.workspace_id) as u:
        u.require_writable()
        if db.settings.profile != "demo" and (
            not code
            or not u.scalar(
                """DELETE FROM login_codes WHERE workspace_id=:ws
                AND fingerprint=:digest AND expires_at>clock_timestamp() RETURNING true""",
                digest=fingerprint(code),
            )
        ):
            raise unauthorized()
        user = u.scalar("""SELECT a.id FROM users a JOIN memberships m
             ON a.workspace_id=m.workspace_id AND a.id=m.user_id
             WHERE a.workspace_id=:ws AND login='operator' AND m.role='operator' AND a.active AND m.active""")
        if not user:
            raise unauthorized()
        session = u.scalar(
            """INSERT INTO sessions(workspace_id,user_id,fingerprint,expires_at)
                      VALUES (:ws,:user,:digest,now()+interval '8 hours') RETURNING id""",
            user=user,
            digest=fingerprint(token),
        )
        u.execute(
            """INSERT INTO audit_events(workspace_id,actor,command,object_id,request_id)
                     VALUES (:ws,:actor,'login',:id,:request)""",
            actor=user,
            id=session,
            request=uuid4(),
        )
    return token


def authenticate(db: Database, token: str | None) -> Actor:
    if not token or len(token) > 96:
        raise unauthorized()
    with db.open_uow(db.workspace_id) as u:
        row = u.find(
            """SELECT s.id,s.user_id,a.login,m.role FROM sessions s
                JOIN users a ON a.workspace_id=s.workspace_id AND s.user_id=a.id
                JOIN memberships m ON m.workspace_id=s.workspace_id AND s.user_id=m.user_id
                WHERE s.workspace_id=:ws AND s.fingerprint=:digest AND s.revoked_at IS NULL
                AND s.expires_at>now() AND a.active AND m.active""",
            digest=fingerprint(token),
        )
        if not row:
            raise unauthorized()
        if row["role"] != "operator":
            raise Problem(403, "FORBIDDEN", "Нет доступа к рабочей области")
        return Actor(
            db.workspace_id, row["user_id"], row["id"], row["role"], row["login"]
        )


def revoke(u: UnitOfWork, actor: Actor, request_id: UUID) -> None:
    u.require_writable()
    u.execute(
        "UPDATE sessions SET revoked_at=now() WHERE workspace_id=:ws AND id=:id AND user_id=:actor",
        id=actor.session_id,
        actor=actor.user_id,
    )
    u.execute(
        """INSERT INTO audit_events(workspace_id,actor,command,object_id,request_id)
                 VALUES (:ws,:actor,'logout',:id,:request)""",
        actor=actor.user_id,
        id=actor.session_id,
        request=request_id,
    )
