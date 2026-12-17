from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized configuration. Values come from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://industria:industria@db:5432/industriacrm"
    DATABASE_SYNC_URL: str = "postgresql+psycopg2://industria:industria@db:5432/industriacrm"

    # Cache / queue
    REDIS_URL: str = "redis://cache:6379/0"

    # Auth
    JWT_SECRET: str = Field(default="change-me-in-prod")
    JWT_ALGORITHM: str = "HS256"
    # 15 minutes was too aggressive in real use — sales kept getting kicked
    # out mid-call. The frontend also auto-refreshes on 401, so this is the
    # outer ceiling, not the typical lifetime.
    JWT_ACCESS_TTL_MIN: int = 720          # 12 hours
    JWT_REFRESH_TTL_DAYS: int = 30

    # Environment ("dev" seeds demo users; "prod" refuses defaults)
    APP_ENV: str = "dev"

    # CORS
    CORS_ORIGINS: list[str] = ["http://localhost:5173", "http://localhost:3000"]

    # AI / LLM
    OPENAI_API_KEY: str | None = None
    OPENAI_MODEL: str = "gpt-4o-mini"
    OPENAI_EMBED_MODEL: str = "text-embedding-3-large"
    AI_BUDGET_IDR_MONTH: int = 5_000_000  # cap

    # WhatsApp
    WA_PROVIDER: str = "meta_cloud"
    WA_TOKEN: str | None = None
    WA_PHONE_ID: str | None = None

    # Webhook secret (n8n shared)
    N8N_WEBHOOK_SECRET: str = "change-me-webhook"

    # Storage. "local" writes to STORAGE_LOCAL_DIR; "s3" writes to any
    # S3-compatible bucket. For Cloudflare R2 set S3_ENDPOINT_URL to
    # https://<account-id>.r2.cloudflarestorage.com and leave S3_REGION as
    # "auto"; for real AWS S3 leave the endpoint unset and name the region.
    # Reads always follow the path stored on the row, so switching backends
    # does not strand files written under the previous one.
    STORAGE_BACKEND: str = "local"  # local | s3
    STORAGE_LOCAL_DIR: str = "/data/storage"
    S3_BUCKET: str | None = None
    S3_REGION: str | None = "auto"
    S3_ENDPOINT_URL: str | None = None
    S3_ACCESS_KEY_ID: str | None = None
    S3_SECRET_ACCESS_KEY: str | None = None

    # How often the background web-push sweeper wakes up.
    #
    # This is a database cost before it is anything else. Every tick opens a
    # session, takes an advisory lock and runs queries, and a serverless
    # Postgres (Neon) only suspends its compute after a few minutes idle — so
    # a sweeper on a 90-second timer kept the database awake 24 hours a day
    # and billed for it whether or not a single person was using the app. It
    # ran through a month's compute allowance on its own.
    #
    # 5 minutes, so an alert the sweeper carries is never more than a few
    # minutes behind (the hand-offs that start someone's work go out the
    # moment they happen anyway: services/role_push). It runs only in working
    # hours, when open tabs keep the database awake regardless. When nothing is
    # subscribed there is nothing to deliver at all, so it backs off to the
    # idle interval and stops touching the database almost entirely.
    #
    # Set WEBPUSH_SWEEP_SECONDS=0 to switch the sweeper off; pushes raised
    # inline by an event (a mention, a new discussion message) still go out.
    WEBPUSH_SWEEP_SECONDS: int = 300
    WEBPUSH_IDLE_SECONDS: int = 3600
    # ...and only during the working day (TIMEZONE). Outside these hours the
    # sweeper does not touch the database at all, so the compute can sleep
    # through the night and the weekend: a tick every 15 minutes overnight
    # was keeping it awake about a third of every night hour, every night,
    # to deliver alerts nobody reads at 3 a.m. Whatever piled up goes out on
    # the first tick of the morning. Pushes raised by an event (a mention, a
    # chat message) are not affected — they go out whenever the event happens.
    # Days are Python weekdays (0 = Monday); "" or "00:00-24:00" = always.
    WEBPUSH_ACTIVE_HOURS: str = "07:00-19:00"
    WEBPUSH_ACTIVE_DAYS: str = "0,1,2,3,4,5"

    # Misc
    DEFAULT_CURRENCY: str = "IDR"
    TIMEZONE: str = "Asia/Jakarta"

    # ── Working day, for attendance and the pay that follows from it ──
    # Times are local (TIMEZONE). Days are Python weekdays: 0 = Monday.
    WORK_START: str = "08:30"
    WORK_END: str = "17:00"
    WORK_DAYS: str = "0,1,2,3,4"
    # Clocking in up to this many minutes late costs nothing; past it, every
    # minute late is deducted at the per-minute wage.
    LATE_GRACE_MINUTES: int = 15
    # Staying at least this long past WORK_END files overtime for a manager
    # or the director to approve; only approved overtime is paid.
    OVERTIME_MIN_MINUTES: int = 30
    # Monthly hours an hourly wage is worked out from (Indonesian practice:
    # hourly = monthly wage / 173).
    PAY_MONTHLY_HOURS: int = 173

    # Discount thresholds (override per tenant if needed)
    DISCOUNT_AUTO_MAX: float = 5.0
    DISCOUNT_MANAGER_MAX: float = 15.0

    # When true, EVERY submitted quotation requires director approval —
    # the discount-tier auto-approve / manager-approve shortcuts are
    # disabled. Set to false to fall back to the tiered thresholds above.
    QUOTATION_ALWAYS_DIRECTOR_APPROVAL: bool = True

    # Fixed company token baked into every auto-generated quotation number,
    # e.g. "TSE" → QT-TSE-2026-0005. Sales can still override the full number
    # per-quotation when needed (see QuotationCreate.number).
    QUOTATION_COMPANY_TOKEN: str = "TSE"

    # Where a supplier delivers to. This prints on every purchase order as the
    # ship-to, so it is the one address on our paperwork a vendor acts on —
    # which is exactly why it must not be a literal buried in an endpoint, as
    # it was. Set COMPANY_WAREHOUSE_ADDRESS in the environment to the real
    # goods-inwards address; the PO says the address is unset rather than
    # printing a guess when it is blank.
    COMPANY_WAREHOUSE_ADDRESS: str = ""
    COMPANY_WAREHOUSE_LABEL: str = "PT. Transmisi Enjinering Warehouse"

    # Where a customer pays. This prints on every invoice the system
    # generates, so — like the warehouse address — it is configuration and
    # not a literal buried in a template. The defaults are the account
    # already printed on the invoices the company sends out; override them in
    # the environment if the account ever changes, and the sheet says the
    # account is unset rather than printing a stale one if they are cleared.
    # The note at the foot of the Surat Jalan Ekspedisi: where the signed
    # white copy of the delivery order comes back to.
    COMPANY_DO_RETURN_NOTE: str = (
        "TOLONG DO INI SETELAH DI TERIMA, MOHON DO (SURAT JALAN) PUTIH, DI KIRIM "
        "KEMBALI KE ALAMAT KANTOR KITA DI : JL. KAPUK RAYA NO.89, KOMPLEK "
        "PERGUDANGAN DUTA INDAH KAPUK 1 NO. B11, JAKARTA UTARA. "
        "UP : IBU EVONE (081933234903)."
    )
    COMPANY_BANK_NAME: str = "Bank BCA"
    COMPANY_BANK_BRANCH: str = "KCP Niaga Grisenda, Jakarta"
    COMPANY_BANK_ACCOUNT_NO: str = "578-5523889"
    COMPANY_BANK_ACCOUNT_NAME: str = "PT. TRANSMISI ENJINERING"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
