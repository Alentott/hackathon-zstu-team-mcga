import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_BASE = "https://aistore.hztele.com.cn/v1"


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _flag(name: str, default: str = "false") -> bool:
    value = _env(name, default).lower()
    if value not in {"true", "false", "0", "1"}:
        raise ValueError(f"Invalid {name}")
    return value in {"true", "1"}


def _limit(name: str, default: int = 0) -> int:
    value = _env(name, str(default))
    if not value.isascii() or not value.isdecimal() or len(value) > 9:
        raise ValueError(f"Invalid {name}")
    return int(value)


def _valid_url(value: str, *, origin: bool, public: bool) -> bool:
    try:
        url = urlsplit(value)
        if url.port == 0 or not url.hostname:
            return False
    except ValueError:
        return False
    return (
        url.scheme in ({"https"} if public else {"https", "http"})
        and url.username is None and not url.query and not url.fragment
        and (not origin or not url.path)
        and "*" not in value and not any(c.isspace() for c in value)
    )


@dataclass
class Settings:
    app_mode: str = field(default_factory=lambda: _env("APP_MODE", "local"))
    data_dir: Path = field(default_factory=lambda: Path(
        _env("DATA_DIR") or Path.home() / ".local" / "share" / "TraceReview"
    ))
    allowed_origins: tuple[str, ...] = field(default_factory=lambda: tuple(
        item.strip() for item in _env("ALLOWED_ORIGINS").split(",") if item.strip()
    ))
    generation_enabled: bool = field(default_factory=lambda: _flag("GENERATION_ENABLED"))
    model_base_url: str = field(default_factory=lambda: _env("MODEL_BASE_URL") or DEFAULT_BASE)
    model_api_key: str = field(default="", repr=False)
    model_id: str = field(default_factory=lambda: _env("MODEL_ID"))
    fast_model_id: str = field(default_factory=lambda: _env("FAST_MODEL_ID") or _env("MODEL_ID") or "Qwen3.8-flash")
    reasoning_model_id: str = field(default_factory=lambda: _env("REASONING_MODEL_ID") or "qwen3.7-plus")
    review_model_id: str = field(default_factory=lambda: _env("REVIEW_MODEL_ID") or "Deepseek-v4.1-flash")
    map_model_id: str = field(default_factory=lambda: _env("MAP_MODEL_ID"))
    map_extended_budget: bool = field(default_factory=lambda: _flag("MAP_EXTENDED_BUDGET"))
    review_enabled: bool = field(default_factory=lambda: _flag("REVIEW_ENABLED"))
    max_tokens_per_request: int = field(default_factory=lambda: _limit("MAX_TOKENS_PER_REQUEST", 2800))
    complex_timeout_seconds: int = field(default_factory=lambda: _limit("COMPLEX_TIMEOUT_SECONDS", 45))
    review_timeout_seconds: int = field(default_factory=lambda: _limit("REVIEW_TIMEOUT_SECONDS", 30))
    review_output_tokens: int = field(default_factory=lambda: _limit("REVIEW_OUTPUT_TOKENS", 256))
    disable_review_thinking: bool = field(default_factory=lambda: _flag("DISABLE_REVIEW_THINKING", "true"))
    retrieval_engine: str = field(default_factory=lambda: _env("RETRIEVAL_ENGINE", "legacy"))
    session_daily_limit: int | None = None
    global_daily_limit: int | None = None

    def __post_init__(self):
        if not 128 <= self.review_output_tokens <= 512:
            raise ValueError("Invalid REVIEW_OUTPUT_TOKENS: expected 128–512")
        for name in ("complex_timeout_seconds", "review_timeout_seconds"):
            if not 1 <= getattr(self, name) <= 120:
                raise ValueError(f"Invalid {name.upper()}: expected 1–120 seconds")
        if self.app_mode not in {"local", "desktop", "public", "test"}:
            raise ValueError("Invalid APP_MODE")
        if self.retrieval_engine not in {"legacy", "v2"}:
            raise ValueError("Invalid RETRIEVAL_ENGINE: expected legacy or v2")
        self.data_dir = Path(self.data_dir).expanduser().resolve()
        if self.data_dir.exists() and not self.data_dir.is_dir():
            raise ValueError("Invalid DATA_DIR")
        public = self.app_mode == "public"
        if self.session_daily_limit is None:
            self.session_daily_limit = _limit("SESSION_DAILY_LIMIT", 0 if public else 100)
        if self.global_daily_limit is None:
            self.global_daily_limit = _limit("GLOBAL_DAILY_LIMIT", 0 if public else 1000)
        if self.app_mode == "test":
            self.model_api_key = ""
            self.generation_enabled = False
        elif not self.model_api_key:
            self.model_api_key = _env("MODEL_API_KEY")
        origins = tuple(self.allowed_origins)
        if not origins and not public:
            origins = tuple(f"http://{host}:{port}" for host in ("127.0.0.1", "localhost")
                            for port in (5173, 8000))
        if self.app_mode == "test" and "http://testserver" not in origins:
            origins += ("http://testserver",)
        if not origins or not all(_valid_url(o, origin=True, public=public) for o in origins):
            raise ValueError("Invalid ALLOWED_ORIGINS")
        self.allowed_origins = origins
        self.model_base_url = self.model_base_url.rstrip("/")
        if (not _valid_url(self.model_base_url, origin=False, public=True)
                or "\\" in self.model_base_url):
            raise ValueError("Invalid MODEL_BASE_URL")
        if public and self.model_api_key.lower() in {"default", "test", "changeme", "replace-me"}:
            raise ValueError("Invalid MODEL_API_KEY")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "tracereview.sqlite3"

    @property
    def generation_available(self) -> bool:
        return bool(
            self.generation_enabled and self.model_api_key and self.model_base_url
            and self.fast_model_id and self.reasoning_model_id
            and (not self.review_enabled or self.review_model_id)
            and self.max_tokens_per_request > 0
            and self.session_daily_limit > 0 and self.global_daily_limit > 0
        )
