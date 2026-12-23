from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_ARTIFACT_DIR = "./data/autonomous_artifacts"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    host: str = "127.0.0.1"
    port: int = 8011
    database_path: str = "./data/hunterxjob-v2.db"
    application_mode: str = Field(default="dry_run", pattern="^(review|dry_run|autonomous)$")
    automation_enabled: bool = False
    allow_live_submission: bool = False
    max_applications_per_day: int = 5
    min_match_score: int = 60
    min_salary_cad: int = Field(default=60000, ge=0, le=1_000_000)
    quiet_hours_start: str = "23:00"
    quiet_hours_end: str = "07:00"
    # IANA zone used for quiet hours and for "today" in the daily caps.
    timezone: str = "America/Toronto"

    # API authentication. Every endpoint except /api/health and the static
    # dashboard needs the X-API-Key header. With no key the API refuses
    # requests, unless LOCAL_DEV_MODE=true and HOST is a loopback address.
    api_key: str = ""
    local_dev_mode: bool = False
    # Comma-separated browser origins allowed to call the API (CORS). Only the
    # Expo *web* preview needs this (e.g. http://localhost:8081); the Android
    # app does not. Empty = no CORS headers. The API key is still required.
    cors_origins: str = ""

    # Continuous run: discover -> score -> prepare -> dry-run on an interval.
    # Off by default. Dry-runs never submit; live submission stays locked.
    continuous_run_enabled: bool = False
    cycle_interval_minutes: int = Field(default=60, ge=5, le=1440)
    cycle_startup_delay_seconds: int = Field(default=60, ge=0, le=3600)
    cycle_max_score: int = Field(default=50, ge=0, le=500)
    cycle_max_prepare: int = Field(default=2, ge=0, le=20)
    cycle_max_dry_runs: int = Field(default=3, ge=0, le=20)
    max_dry_runs_per_day: int = Field(default=10, ge=0, le=100)

    # SQLite backups (timestamped copies; oldest beyond the retention are pruned).
    backup_dir: str = "./data/backups"
    backup_retention: int = Field(default=14, ge=1, le=365)
    backup_interval_hours: int = Field(default=24, ge=0, le=720)

    llm_provider: str = "ollama"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_fast_model: str = "llama3.2:1b"
    ollama_quality_model: str = "llama3.2:3b"
    ai_connect_timeout: float = 10.0
    ai_generation_timeout: float = 1200.0
    ai_max_retries: int = 2
    ai_keep_alive: str = "60m"

    # Application materials (résumé / cover letter drafts). Generation is
    # deterministic from verified profile facts. Optional LLM rewording is off
    # by default and must pass the truthfulness guard (see app.material_llm).
    materials_dir: str = "./data/materials"
    materials_llm_enabled: bool = False
    materials_llm_provider: str = Field(default="ollama", pattern="^(ollama|openai)$")
    materials_llm_base_url: str = ""
    materials_llm_model: str = ""
    materials_llm_api_key: str = ""
    materials_llm_timeout: float = Field(default=180.0, gt=0, le=1800)

    target_locations: str = "Ottawa,Gatineau,National Capital Region,Remote,Remote Canada,Canada"
    target_keywords: str = "fraud,disputes,AML,KYC,compliance,collections,credit,accounts receivable,accounts payable,loss mitigation,risk,investigations,bilingual"
    excluded_locations: str = "Bengaluru,Dublin,Tokyo"
    excluded_titles: str = "software engineer,legal counsel,product manager"
    blacklisted_companies: str = ""

    # Public job boards to discover from (comma-separated board tokens/slugs).
    # Editable from the phone (Settings > Job sources); see examples/boards.canada.example.env.
    greenhouse_board_tokens: str = ""
    lever_companies: str = ""
    ashby_orgs: str = ""
    workable_companies: str = ""
    breezy_companies: str = ""
    recruitee_companies: str = ""
    workday_sites: str = ""
    workday_search_queries: str = ""
    adzuna_app_id: str = ""
    adzuna_app_key: str = ""
    adzuna_countries: str = "ca"
    smartrecruiters_companies: str = ""
    generic_feed_urls: str = ""

    # Optional paid-credit Context.dev fallback for incomplete public postings.
    # Off until a key and call budget are configured. CONTEXT_DEV_API_KEY is the
    # canonical secret; CONTEXT_API_KEY is accepted as a legacy alias.
    context_dev_enabled: bool = False
    context_dev_api_key: str = Field(default="", repr=False)
    context_api_key: str = Field(default="", repr=False)
    context_dev_cache_hours: float = Field(default=6.0, ge=0, le=8760)
    context_dev_timeout_seconds: float = Field(default=20.0, ge=1, le=300)
    context_dev_budget_seconds: float = Field(default=25.0, ge=1, le=300)
    context_dev_max_calls_per_run: int = Field(default=2, ge=0, le=20)
    context_dev_zdr: bool = False
    context_dev_audit_path: str = "./data/context_dev_retrievals.jsonl"

    # Real-form dry-runs (read-only). The public Greenhouse API is primary;
    # the browser is optional verification/fallback and needs the [browser] extra.
    greenhouse_form_timeout: float = 20.0
    greenhouse_browser_verify: bool = False
    greenhouse_browser_fallback: bool = False
    greenhouse_browser_timeout: float = 45.0
    # Lever (server-rendered /apply page) and Ashby (public GraphQL, read via GET).
    # Browser verification is optional and uses the same timeout as Greenhouse.
    lever_browser_verify: bool = False
    ashby_browser_verify: bool = False
    # Directory for Playwright trace zips of browser verification sessions
    # (hashed into the dry-run evidence). Empty = no trace is written.
    browser_trace_dir: str = ""
    artifact_dir: str = DEFAULT_ARTIFACT_DIR

    # Optional outbound SMTP configuration for owner-approved follow-up emails.
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""

    # Optional external CAPTCHA solver configuration (never defaults to a mock solver).
    captcha_provider: str = ""
    captcha_api_key: str = ""

    # Liveness / closed-listing detection. A posting is closed only after two
    # definitive "gone" answers at least ``liveness_confirm_minutes`` apart;
    # transient errors back off exponentially and never close anything.
    liveness_timeout: float = 15.0
    liveness_recheck_hours: float = 24.0
    liveness_confirm_minutes: float = 30.0
    liveness_backoff_minutes: float = 30.0
    liveness_backoff_max_hours: float = 24.0
    liveness_review_after_failures: int = 5
    liveness_max_age_prepare_hours: float = 6.0
    liveness_max_age_dry_run_minutes: float = 30.0
    cycle_max_liveness: int = 20

    @staticmethod
    def _csv(value: str) -> list[str]:
        return [item.strip() for item in value.split(",") if item.strip()]

    @property
    def greenhouse_board_list(self) -> list[str]:
        return self._csv(self.greenhouse_board_tokens)

    @property
    def lever_company_list(self) -> list[str]:
        return self._csv(self.lever_companies)

    @property
    def ashby_org_list(self) -> list[str]:
        return self._csv(self.ashby_orgs)

    @property
    def workable_company_list(self) -> list[str]:
        return self._csv(self.workable_companies)

    @property
    def breezy_company_list(self) -> list[str]:
        return self._csv(self.breezy_companies)

    @property
    def recruitee_company_list(self) -> list[str]:
        return self._csv(self.recruitee_companies)

    @property
    def workday_site_list(self) -> list[str]:
        return self._csv(self.workday_sites)

    @property
    def workday_search_query_list(self) -> list[str]:
        return self._csv(self.workday_search_queries)

    @property
    def adzuna_country_list(self) -> list[str]:
        return self._csv(self.adzuna_countries) if (self.adzuna_app_id and self.adzuna_app_key) else []

    @property
    def smartrecruiters_company_list(self) -> list[str]:
        return self._csv(self.smartrecruiters_companies)

    @property
    def target_location_list(self) -> list[str]:
        return self._csv(self.target_locations)

    @property
    def target_keyword_list(self) -> list[str]:
        return self._csv(self.target_keywords)

    @property
    def excluded_location_list(self) -> list[str]:
        return self._csv(self.excluded_locations)

    @property
    def excluded_title_list(self) -> list[str]:
        return self._csv(self.excluded_titles)

    @property
    def blacklisted_company_list(self) -> list[str]:
        return self._csv(self.blacklisted_companies)

    def source_counts(self) -> dict[str, int]:
        """How many job sources are configured (feed URLs are never revealed; board slugs are public)."""
        return {
            "greenhouse_boards": len(self._csv(self.greenhouse_board_tokens)),
            "lever_companies": len(self._csv(self.lever_companies)),
            "ashby_orgs": len(self._csv(self.ashby_orgs)),
            "workable_companies": len(self._csv(self.workable_companies)),
            "breezy_companies": len(self._csv(self.breezy_companies)),
            "recruitee_companies": len(self._csv(self.recruitee_companies)),
            "workday_sites": len(self._csv(self.workday_sites)),
            "adzuna_countries": len(self.adzuna_country_list),
            "smartrecruiters_companies": len(self._csv(self.smartrecruiters_companies)),
            "generic_feeds": len(self._csv(self.generic_feed_urls)),
        }

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin for origin in self._csv(self.cors_origins) if origin != "*"]

    @property
    def database_file(self) -> Path:
        raw = Path(self.database_path).expanduser()
        if not raw.is_absolute() and Path.cwd().name != "v2":
            v2_candidate = Path("v2") / raw
            if v2_candidate.exists():
                return v2_candidate.resolve()
        return raw.resolve()

    @property
    def database_url(self) -> str:
        path = self.database_file
        path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{path}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
