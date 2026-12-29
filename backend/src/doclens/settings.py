import os
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, SecretStr


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    profile: Literal["local", "demo", "test"]
    db_user: Literal["doclens", "doclens_api", "doclens_worker"] = "doclens"
    db_host: str = "db"
    db_port: int = 5432
    db_name: str | None = None
    db_password: SecretStr | None = None
    data_dir: Path = Path("/data")
    teaching_replay: str = ""
    organization_timezone: str = "Europe/Moscow"

    @classmethod
    def from_env(cls) -> Self:
        return cls.model_validate(
            {
                "organization_timezone": os.getenv("DOCLENS_TIMEZONE", "Europe/Moscow"),
                "profile": os.getenv("DOCLENS_PROFILE", "local"),
                "db_user": os.getenv("POSTGRES_USER", "doclens"),
                "db_name": os.getenv("POSTGRES_DB"),
                "db_password": os.getenv("POSTGRES_PASSWORD"),
                "teaching_replay": os.getenv("DOCLENS_TEACHING_REPLAY", "")
                if os.getenv("DOCLENS_PROFILE") in ("demo", "test")
                else "",
                "data_dir": os.getenv("DOCLENS_DATA", "/data"),
            }
        )
