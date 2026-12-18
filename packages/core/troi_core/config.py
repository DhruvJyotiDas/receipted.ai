"""Environment-validated settings. Production mode refuses insecure demo defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEV_SECRET = "dev-only-insecure-secret-change-me"  # noqa: S105 - development placeholder; production refuses it


class ConfigError(RuntimeError):
    pass


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    env: str = "development"  # development | test | demo | production  (demo: hosted, hardened, synthetic data only)
    database_url: str = ""  # runtime API role (non-owner, RLS enforced)
    worker_database_url: str = ""  # worker role
    admin_database_url: str = ""  # owner role: migrations and seeding only
    secret_key: str = DEV_SECRET
    storage_dir: Path = field(default_factory=lambda: ROOT / "var" / "objects")
    storage_key: str = ""  # base64 32-byte key for AES-GCM object encryption
    allowed_origins: list[str] = field(default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"])
    session_ttl_hours: int = 12
    demo_mode: bool = True
    demo_password: str = ""
    max_upload_bytes: int = 20 * 1024 * 1024
    max_batch_items: int = 1000
    rate_limit_per_minute: int = 600
    llm_provider: str = "none"  # none | anthropic
    llm_model: str = "claude-sonnet-5-5"
    llm_api_key: str = ""
    build: str = "dev"
    web_dist: Path = field(default_factory=lambda: ROOT / "apps" / "web" / "dist")
    cookie_secure: bool = False

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def is_hosted(self) -> bool:
        """Reachable by others (hosted demo or production): secrets, secure cookies and real DB passwords required."""
        return self.env in ("production", "demo")


def load_env_file(path: Path) -> None:
    """Minimal .env loader (KEY=VALUE lines). Existing environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def get_settings() -> Settings:
    load_env_file(ROOT / ".env")
    env = os.environ.get("TROI_ENV", "development")
    s = Settings(
        env=env,
        database_url=os.environ.get("TROI_DATABASE_URL", ""),
        worker_database_url=os.environ.get("TROI_WORKER_DATABASE_URL", os.environ.get("TROI_DATABASE_URL", "")),
        admin_database_url=os.environ.get("TROI_ADMIN_DATABASE_URL", ""),
        secret_key=os.environ.get("TROI_SECRET_KEY", DEV_SECRET),
        storage_dir=Path(os.environ.get("TROI_STORAGE_DIR", str(ROOT / "var" / "objects"))),
        storage_key=os.environ.get("TROI_STORAGE_KEY", ""),
        allowed_origins=[o for o in os.environ.get("TROI_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o],
        session_ttl_hours=int(os.environ.get("TROI_SESSION_TTL_HOURS", "12")),
        demo_mode=_bool(os.environ.get("TROI_DEMO_MODE"), default=env != "production"),
        demo_password=os.environ.get("TROI_DEMO_PASSWORD", ""),
        max_upload_bytes=int(os.environ.get("TROI_MAX_UPLOAD_BYTES", str(20 * 1024 * 1024))),
        rate_limit_per_minute=int(os.environ.get("TROI_RATE_LIMIT_PER_MINUTE", "600")),
        llm_provider=os.environ.get("TROI_LLM_PROVIDER", "none"),
        llm_model=os.environ.get("TROI_LLM_MODEL", "claude-sonnet-5-5"),
        llm_api_key=os.environ.get("TROI_LLM_API_KEY", ""),
        build=os.environ.get("TROI_BUILD", "dev"),
        cookie_secure=_bool(os.environ.get("TROI_COOKIE_SECURE"), default=env in ("production", "demo")),
    )
    validate(s)
    return s


def validate(s: Settings) -> None:
    problems: list[str] = []
    if s.env not in {"development", "test", "demo", "production"}:
        problems.append(f"TROI_ENV must be development, test, demo or production (got {s.env!r})")
    if not s.database_url:
        problems.append("TROI_DATABASE_URL is required (run `uv run troi dev` to create a local cluster)")
    if s.is_production and s.demo_mode:
        problems.append("production refuses TROI_DEMO_MODE=true")
    if s.env == "demo" and not s.demo_mode:
        problems.append("TROI_ENV=demo is for synthetic demo data only and requires TROI_DEMO_MODE=true")
    if s.env == "demo" and not s.demo_password:
        problems.append("TROI_ENV=demo requires TROI_DEMO_PASSWORD (there is no local file to read it from)")
    if s.is_hosted:
        if s.secret_key == DEV_SECRET or len(s.secret_key) < 32:
            problems.append(f"{s.env} requires TROI_SECRET_KEY of at least 32 characters")
        if not s.storage_key:
            problems.append(f"{s.env} requires TROI_STORAGE_KEY for encrypted object storage")
        for url in (s.database_url, s.worker_database_url):
            if "@" not in url or ":@" in url or "127.0.0.1" in url and "pgserver" in url:
                problems.append(f"{s.env} requires password-authenticated database URLs (no local trust cluster)")
                break
        if not s.cookie_secure:
            problems.append(f"{s.env} requires secure cookies")
        if any(o.startswith("http://") and "localhost" not in o for o in s.allowed_origins):
            problems.append(f"{s.env} CORS origins must use https")
    if problems:
        raise ConfigError("; ".join(problems))
