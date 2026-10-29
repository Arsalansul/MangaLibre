from datetime import datetime

from pydantic import model_validator
from pydantic_settings import BaseSettings
from functools import lru_cache
from urllib.parse import urlsplit


# Values that are only safe while the whole stack runs on one developer's
# machine. Reaching a public server they fail quietly rather than loudly -- a
# known signing key forges any session, and a localhost image host sends the
# reader's browser to the reader's own machine -- so ENVIRONMENT=production
# refuses to start on any of them. See `_reject_development_defaults`.
DEV_SECRET_KEY = "your-secret-key-change-in-production"
DEV_DB_PASSWORD = "webmanga_secret"
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "::1")


def _is_local(url: str) -> bool:
    return any(host in url for host in _LOCAL_HOSTS)


class Settings(BaseSettings):
    # App
    APP_NAME: str = "MangaLibre"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = True
    # "development" or "production". Not derived from DEBUG: DEBUG only turns on
    # SQL echo and is switched off in the dev Compose file, so it cannot also
    # mean "this is a public server".
    ENVIRONMENT: str = "development"

    # Database
    # Docker-only runtime: all app instances must connect to the Compose database.
    DATABASE_URL: str = "postgresql+asyncpg://webmanga:webmanga_secret@db:5432/webmanga"

    # Redis
    REDIS_URL: str = "redis://redis:6379"

    # JWT
    SECRET_KEY: str = DEV_SECRET_KEY
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # MangaDex
    MANGADEX_BASE_URL: str = "https://api.mangadex.org"
    MANGADEX_UPLOADS_URL: str = "https://uploads.mangadex.org"
    # Whether covers borrowed from MangaDex are fetched by the visitor's browser
    # from this site (True) or straight from uploads.mangadex.org (False).
    # Proxying costs egress -- a 256px cover is tens of kilobytes and nginx
    # caches it -- and buys two things: the catalogue still shows covers where
    # MangaDex itself is unreachable, and a visitor is not exposed to a host
    # this site does not control. Off makes covers somebody else's traffic.
    PROXY_MANGADEX_COVERS: bool = True
    MANGADEX_CACHE_TTL: int = 3600  # 1 hour
    # Chapter pages are relayed through /api/mangadex/images/ rather than
    # fetched by the browser from an At-Home node, so a reader's address bar
    # and a reader's Network tab both show this site and nothing else.
    # Concurrency is the process-wide ceiling on fetches in flight; unlike MWX
    # this is one upstream operator with a real CDN, so it is not split per
    # source and the number can be generous.
    MANGADEX_IMAGE_CONCURRENCY: int = 12
    MANGADEX_IMAGE_MAX_BYTES: int = 20 * 1024 * 1024
    # How long the page list of one chapter is reused (app/services/page_cache.py).
    # No longer bounded by the shortest-lived link in the list: every provider
    # now stores paths on this API, and the ephemeral part of a MangaDex page
    # URL -- the At-Home node -- is looked up per request behind that path.
    PAGE_LIST_CACHE_TTL: int = 600  # 10 minutes
    # How long a filtered catalogue total is reused. Counting a genre filter
    # walks the join table, and an infinite scroll asks for the same total
    # once per page even though it cannot change between them. A catalogue
    # that gained a title reads the same for a few minutes either way.
    CATALOG_COUNT_CACHE_TTL: int = 300  # 5 minutes
    # The vocabulary listing counts every row in `title_genres` to put a
    # number beside each filter option, and the vocabulary itself only
    # changes when someone edits `genre_vocabulary.py` and redeploys.
    CATALOG_VOCABULARY_CACHE_TTL: int = 900  # 15 minutes
    # Personalized rows are disposable: PostgreSQL remains the source of
    # truth, while the profile version in the key makes mutations miss stale
    # values immediately without a Redis key scan.
    RECOMMENDATIONS_CACHE_TTL: int = 1800  # 30 minutes
    # Libra starts as a reading reward only. Production keeps issuance off
    # until the operator explicitly enables it; balances and history remain
    # readable while issuance is disabled.
    LIBRA_REWARDS_ENABLED: bool = False
    LIBRA_READING_REWARD_AMOUNT: int = 2
    LIBRA_DAILY_REWARD_LIMIT: int = 20
    LIBRA_REWARD_PROGRAM_VERSION: int = 1
    # Required when issuance is enabled. Existing read-progress rows before
    # this instant form the rollout baseline and can never be rewarded later.
    LIBRA_REWARDS_STARTED_AT: str = ""
    # Kill switch for paid Libra bundles. Unlike missing provider credentials,
    # this intentionally hides the storefront and rejects direct checkout calls.
    LIBRA_PURCHASES_ENABLED: bool = True
    ROBOKASSA_MERCHANT_LOGIN: str = ""
    ROBOKASSA_PASSWORD1: str = ""
    ROBOKASSA_PASSWORD2: str = ""
    ROBOKASSA_TEST_MODE: bool = True
    ROBOKASSA_PAYMENT_URL: str = "https://auth.robokassa.ru/Merchant/Index.aspx"
    CHAPTER_PROVIDER: str = "mangadex"
    MANGAPDF_API_URL: str = "https://api.mangapdf.org"
    MANGAPDF_TIMEOUT_SECONDS: float = 20.0
    NYORA_BRIDGE_URL: str = "http://nyora-bridge:8010"
    # Browser-facing base for page images. It points at this API rather than at
    # the bridge: the bridge runs parsers and must not be reachable by visitors,
    # and its Docker service name would not resolve for them anyway. Set it to
    # the public origin ("https://example.org/api/nyora") when deploying.
    NYORA_IMAGE_PUBLIC_URL: str = "http://localhost:8000/api/nyora"
    NYORA_BRIDGE_TIMEOUT_SECONDS: float = 30.0
    # Page relays in flight towards the bridge. It had no ceiling at all: a
    # reader opening a long chapter could put one connection per page on a
    # service whose whole job is running parsers.
    NYORA_IMAGE_CONCURRENCY: int = 16
    # Dedicated MangaBuff service account. Adult chapter routes return a
    # disguised 404 to anonymous clients, so these credentials remain on the
    # backend and are never exposed through an API response.
    MANGABUFF_LOGIN: str = ""
    MANGABUFF_PASSWORD: str = ""
    # Nyora sources exposed as chapter providers, as '<source id>@<language>'
    # (e.g. "parser:READMANGA_RU@ru"). Empty by default: the bridge lists ~390
    # parsers, and each one has to be checked against a real title before it is
    # trusted to number chapters the way the rest of the catalogue does.
    NYORA_SOURCES: list[str] = []
    # Keep legacy providers registered so their saved releases remain readable,
    # while avoiding duplicate upstream traffic when MWX owns the same site.
    # Read by every background pass that contacts a source -- the feed walk,
    # the sweep, the nyora catalogue script and the reading shelf's refresh --
    # and by none of the paths a reader is waiting on: an excluded source still
    # answers when a title is opened. The shelf is on this side of the line
    # although a page load starts it, and the criterion is what puts it there:
    # nothing it fetches reaches the response that triggered it, and its volume
    # follows the number of logged-in readers rather than the number of titles
    # anybody opened.
    BACKGROUND_SYNC_EXCLUDED_KEYS: list[str] = ["nyora-weebcentral"]

    # MWX concurrency. Two queues per source, because for 14 of the 17 sources
    # (plus Mangabuff) the chapter HTML and the page images are different
    # hosts: one budget for both made a reader opening a chapter and the
    # catalogue pass fight over the same two slots.
    # HTML is the polite side -- it is scraping, not serving a reader. Note
    # that seimanga's robots.txt asks for Crawl-Delay: 1, which a semaphore
    # cannot express: this is "two at a time, as fast as the source answers",
    # not "one per second". Honouring that needs a per-host rate limiter.
    MWX_SOURCE_HTML_CONCURRENCY: int = 2
    # The real per-reader ceiling: a chapter is ~20 images from one source, and
    # a browser opens about six connections per origin anyway. Raising it
    # widens the burst each source's CDN sees, and 429 is retried, so a source
    # that starts refusing wants this lowered before anything else.
    MWX_SOURCE_IMAGE_CONCURRENCY: int = 4
    # Process-wide ceiling on top, so one popular source cannot use the whole
    # process. 18 sources x MWX_SOURCE_IMAGE_CONCURRENCY is well past it, which
    # is the point: this is the number that bounds memory and egress.
    MWX_IMAGE_CONCURRENCY: int = 32
    # asyncio.to_thread's pool, set explicitly in main.lifespan. The default is
    # min(32, cpu_count + 4) -- six threads on a two-core box -- so every
    # semaphore above was measuring a queue it did not control. Must stay
    # comfortably above MWX_IMAGE_CONCURRENCY: source HTML fetches and chapter
    # uploads share this pool, and at parity a busy reader starves both.
    #
    # Its price was memory, measured: each worker this pool ever started added
    # roughly 14 MiB to the process's anonymous footprint permanently, because
    # a freed page image went to the worker's arena and not to the kernel.
    # Saturated, that was 772 MiB against 112 MiB idle. `core/allocator.py`
    # freezes the glibc threshold that caused it, so raising this number no
    # longer buys that cost.
    #
    # It is still the constant to read `services/canaries.py` before moving,
    # for the opposite reason now: `RSS_THREAD_COST` there is the pre-freeze
    # 14 MiB and nobody has re-measured it, so the memory canary is currently
    # far more tolerant of a leak than it looks. `docs/tech-debt.md` says what
    # re-measuring takes and why it cannot be done from here.
    BLOCKING_THREAD_POOL_SIZE: int = 48
    # Origin for the image URLs handed to readers. Empty means relative --
    # the right answer while images are served from the site the reader is
    # already on, and the reason a cached page list cannot leak one deploy's
    # hostname into another's. Set it to move page images behind a separate
    # host or CDN ("https://img.example.org") without touching a provider.
    IMAGE_PUBLIC_ORIGIN: str = ""
    # MangaDex had no ceiling of any kind: only a retry with backoff once the
    # API had already answered 429. Every background pass that touches it asks
    # for five languages at a time, and the feed walk and the chapter sweep can
    # be inside `_request_json` together, so "five" was as easily ten.
    #
    # This bounds requests in flight, not their rate, and is not MangaDex's
    # documented 5/s: four slots against a 50 ms answer would be eighty a
    # second. The measured steady rate is nowhere near either -- one feed page
    # per twenty minutes plus a swept batch -- so the honest fix for a rate
    # limit is a token bucket, and that is worth building when 429 shows up in
    # the logs and not before. Same shape of debt as seimanga's Crawl-Delay
    # above.
    MANGADEX_API_CONCURRENCY: int = 4

    # Database connections. SQLAlchemy's own defaults are 5 plus 10 overflow
    # with a 30-second wait, which is a cliff rather than a slope: the
    # sixteenth concurrent query does not fail, it queues -- holding its
    # request, its worker and its memory open while more arrive behind it --
    # so latency stays flat until the queue stops draining and everything
    # times out at once. Postgres is configured for 100 connections, and the
    # application was using 15 of them.
    DB_POOL_SIZE: int = 20
    DB_MAX_OVERFLOW: int = 10
    # Fail fast instead of queueing. A reader who has waited 30 seconds has
    # already closed the tab; the wait only keeps a connection, a worker and a
    # request's memory busy on their behalf, which is what turns a slow minute
    # into an outage. Five seconds is long enough to ride out a burst and short
    # enough that the queue drains.
    DB_POOL_TIMEOUT: int = 5
    # Hand back connections before Postgres, a restart or an idle timeout drops
    # the socket underneath one. Paired with pool_pre_ping, which costs a round
    # trip per checkout and turns a stale connection from a 500 into a reconnect.
    DB_POOL_RECYCLE: int = 1800
    # Work nobody is waiting on -- the scheduled syncs, and the refresh a title
    # page queues after it has already answered -- gets its own pool. Opening
    # one title page queues two of those refreshes, so a burst of readers is
    # also a burst of scraping; sharing one pool let the scraping, which is by
    # far the slower of the two, take the slots the readers needed. Small on
    # purpose: it must not be able to crowd out someone who is waiting.
    DB_BACKGROUND_POOL_SIZE: int = 5
    DB_BACKGROUND_MAX_OVERFLOW: int = 5

    # Where a team looks up a title this catalogue has never carried. Metadata
    # and covers only -- no chapter is ever read from it. See
    # app/services/title_metadata.py for why this catalogue and not AniList.
    SHIKIMORI_BASE_URL: str = "https://shikimori.one"
    # The API refuses a request with no User-Agent, and asks that it name the
    # application rather than imitate a browser.
    SHIKIMORI_USER_AGENT: str = "MangaLibre"
    SHIKIMORI_TIMEOUT_SECONDS: float = 15.0

    # Own storage. Chapters uploaded by translation teams are the only bytes this
    # site holds itself; everything else is a URL borrowed from a source.
    # "local" keeps the site working with no credentials at all, and moving to
    # R2/B2/MinIO is filling the S3_* lines in and nothing else.
    UPLOAD_STORAGE: str = "local"
    UPLOAD_LOCAL_PATH: str = "/data/uploads"
    # Origin the browser fetches stored pages from. Empty means "reuse the origin
    # already proven to be reachable by a visitor" -- the one NYORA_IMAGE_PUBLIC_URL
    # carries -- so a deploy has one fewer line to get right.
    UPLOAD_PUBLIC_URL: str = ""
    S3_ENDPOINT_URL: str = ""
    # "auto" is what R2 wants; a real region only matters on AWS itself.
    S3_REGION: str = "auto"
    S3_BUCKET: str = ""
    S3_ACCESS_KEY_ID: str = ""
    S3_SECRET_ACCESS_KEY: str = ""
    # Public origin of the bucket (a CDN or an r2.dev domain). Without it pages
    # are served through presigned URLs, which expire and defeat caching.
    S3_PUBLIC_BASE_URL: str = ""
    # nginx caps the upload path separately (nginx/includes/app.conf); raising
    # this without raising that one only moves where the upload is refused.
    MAX_UPLOAD_ARCHIVE_BYTES: int = 200 * 1024 * 1024
    MAX_UPLOAD_PAGE_BYTES: int = 20 * 1024 * 1024
    MAX_UPLOAD_PAGES: int = 500

    # Bug reports, delivered to a Telegram group rather than by e-mail. A bot is
    # two minutes of setup against an SMTP account plus SPF, DKIM and DMARC, and
    # a report that quietly lands in a spam folder is a report nobody reads. The
    # price is one outbound dependency, which some hosts block -- checked before
    # the server is paid for, see docs/deploy.html §02.
    #
    # Both empty means the feature is simply off: the endpoint reports itself
    # unavailable and the frontend does not render the button. Deliberately not
    # part of `_reject_development_defaults` -- a deploy that does not want bug
    # reports must still boot.
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_BUG_CHAT_ID: str = ""
    # Optional account linking through the same bot. Outbound bug reports do
    # not require these values, and leaving them empty keeps linking disabled.
    TELEGRAM_BOT_USERNAME: str = ""
    TELEGRAM_WEBHOOK_URL: str = ""
    TELEGRAM_WEBHOOK_SECRET: str = ""
    # The other direction of the same bot: the server reporting that a
    # background pass has stopped working. A separate chat because the readers
    # are different people -- whoever triages reader complaints is not
    # necessarily whoever can restart a container -- and because an alert that
    # arrives between two bug reports is an alert that gets scrolled past.
    # Empty means alerts are off; the token alone does not turn them on, and a
    # deploy that wants none of this still boots.
    TELEGRAM_ALERT_CHAT_ID: str = ""
    # How long one unchanged condition stays quiet after being reported. The
    # canaries run every five minutes and a broken one stays broken, so without
    # this the channel carries twelve identical messages an hour.
    TELEGRAM_ALERT_COOLDOWN_SECONDS: float = 3600.0
    TELEGRAM_API_BASE_URL: str = "https://api.telegram.org"
    TELEGRAM_TIMEOUT_SECONDS: float = 10.0
    # Parser failures can also become GitHub issues. The App key is base64 so
    # it stays one line in .env and needs no mandatory Compose bind mount.
    GITHUB_ISSUES_REPOSITORY: str = ""
    GITHUB_APP_ID: str = ""
    GITHUB_APP_INSTALLATION_ID: str = ""
    GITHUB_APP_PRIVATE_KEY_BASE64: str = ""
    GITHUB_API_BASE_URL: str = "https://api.github.com"
    GITHUB_API_TIMEOUT_SECONDS: float = 15.0
    # The other half of being told: an external dead-man's switch, which pages
    # somebody when this process stops calling it. Every alert above travels
    # over the one channel it is reporting about, so none of them can report
    # that the scheduler died, the loop wedged or the bot token was revoked --
    # in all three the site goes quiet, and quiet is what healthy looks like.
    #
    # Empty is a working state, not a disabled one: the job is registered, the
    # check runs every tick, and it logs whenever it would have withheld. What
    # is missing is only somebody to tell.
    #
    # A wrong value fails in the worst direction there is. A URL that is not
    # the switch's means the switch hears from nothing and pages for ever, or
    # hears from something else and never pages at all. And it is a credential
    # in its own right -- anyone holding it can suppress your page by calling
    # it themselves -- so it belongs in `.env`, never as a literal in compose,
    # and never under a `NEXT_PUBLIC_` name.
    HEARTBEAT_PING_URL: str = ""
    # Reports accepted from one address per window. Telegram itself throttles a
    # bot at roughly 20 messages a minute into one group, so without a limit of
    # our own the first spammer costs everyone else their reports.
    BUG_REPORT_RATE_LIMIT: int = 3
    BUG_REPORT_RATE_WINDOW_SECONDS: int = 3600

    # Transactional e-mail. The application talks to this small internal
    # contract rather than to a provider from its auth code, so changing Resend
    # later does not change the password-recovery flow.
    MAIL_PROVIDER: str = ""
    RESEND_API_KEY: str = ""
    MAIL_FROM: str = ""
    MAIL_API_TIMEOUT_SECONDS: float = 10.0
    PASSWORD_RESET_EXPIRE_MINUTES: int = 30
    PASSWORD_RESET_RATE_LIMIT: int = 5
    PASSWORD_RESET_RATE_WINDOW_SECONDS: int = 3600

    # VK ID OAuth 2.1. No secret is needed for the PKCE authorization-code
    # flow. The callback URL must exactly match the one registered in VK ID.
    VK_ID_CLIENT_ID: str = ""
    VK_ID_REDIRECT_URI: str = ""
    VK_ID_BASE_URL: str = "https://id.vk.com"
    EXTERNAL_LINK_EXPIRE_MINUTES: int = 10

    # CORS. The site's own origin, not the API's: this lists the pages allowed
    # to call us from somewhere else. Port 3000 stopped being an entry point
    # when the frontend container stopped publishing it.
    CORS_ORIGINS: list[str] = ["http://localhost"]

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.strip().lower() == "production"

    @property
    def uses_s3_storage(self) -> bool:
        return self.UPLOAD_STORAGE.strip().lower() == "s3"

    @property
    def bug_reports_enabled(self) -> bool:
        """Both halves or nothing: a token with no chat id has nowhere to send."""
        return bool(self.TELEGRAM_BOT_TOKEN.strip() and self.TELEGRAM_BUG_CHAT_ID.strip())

    @property
    def alerts_enabled(self) -> bool:
        """Both halves or nothing, the same way bug reports are."""
        return bool(self.TELEGRAM_BOT_TOKEN.strip() and self.TELEGRAM_ALERT_CHAT_ID.strip())

    @property
    def github_issues_enabled(self) -> bool:
        return all(value.strip() for value in (
            self.GITHUB_ISSUES_REPOSITORY,
            self.GITHUB_APP_ID,
            self.GITHUB_APP_INSTALLATION_ID,
            self.GITHUB_APP_PRIVATE_KEY_BASE64,
        ))

    @property
    def telegram_linking_enabled(self) -> bool:
        return all(value.strip() for value in (
            self.TELEGRAM_BOT_TOKEN,
            self.TELEGRAM_BOT_USERNAME,
            self.TELEGRAM_WEBHOOK_URL,
            self.TELEGRAM_WEBHOOK_SECRET,
        ))

    @property
    def vk_linking_enabled(self) -> bool:
        return bool(self.VK_ID_CLIENT_ID.strip() and self.VK_ID_REDIRECT_URI.strip())

    @property
    def heartbeat_enabled(self) -> bool:
        """Whether there is anybody to hear the ping. Mirrors `alerts_enabled`."""
        return bool(self.HEARTBEAT_PING_URL.strip())

    @property
    def mail_enabled(self) -> bool:
        provider = self.MAIL_PROVIDER.strip().lower()
        return provider == "resend" and bool(self.RESEND_API_KEY.strip() and self.MAIL_FROM.strip())

    @property
    def site_origin(self) -> str:
        """This site's own origin, without a trailing slash.

        Derived from NYORA_IMAGE_PUBLIC_URL because that is the one setting a
        deploy is already forced to get right -- the boot check below rejects a
        localhost value -- and it is an address a visitor has to be able to
        reach. Anything served by this API rather than out of a bucket belongs
        under this origin.
        """
        parts = urlsplit(self.NYORA_IMAGE_PUBLIC_URL.strip())
        if parts.scheme and parts.netloc:
            return f"{parts.scheme}://{parts.netloc}"
        return ""

    @property
    def upload_public_origin(self) -> str:
        """Origin serving stored page images, without a trailing slash.

        Falls back to the site's own origin rather than to NYORA_IMAGE_PUBLIC_URL
        itself: that setting carries the Nyora proxy's path, and stored pages
        live under a different one.
        """
        if self.UPLOAD_PUBLIC_URL.strip():
            return self.UPLOAD_PUBLIC_URL.strip().rstrip("/")
        return self.site_origin

    @model_validator(mode="after")
    def _background_pool_stays_smaller_than_the_readers(self) -> "Settings":
        """The split is only worth having while background is the smaller half.

        Inverted, the separation still exists and does the opposite of its job:
        scraping would hold more connections than the readers it was carved out
        to protect.
        """
        if self.DB_BACKGROUND_POOL_SIZE >= self.DB_POOL_SIZE:
            raise ValueError(
                f"DB_BACKGROUND_POOL_SIZE ({self.DB_BACKGROUND_POOL_SIZE}) must stay "
                f"below DB_POOL_SIZE ({self.DB_POOL_SIZE}): background work has nobody "
                "waiting on it and must not be able to crowd out a reader who has."
            )
        return self

    @model_validator(mode="after")
    def _validate_libra_rewards(self) -> "Settings":
        if self.LIBRA_READING_REWARD_AMOUNT <= 0:
            raise ValueError("LIBRA_READING_REWARD_AMOUNT must be positive")
        if self.LIBRA_DAILY_REWARD_LIMIT < self.LIBRA_READING_REWARD_AMOUNT:
            raise ValueError(
                "LIBRA_DAILY_REWARD_LIMIT must be at least one reading reward"
            )
        if self.LIBRA_REWARD_PROGRAM_VERSION <= 0:
            raise ValueError("LIBRA_REWARD_PROGRAM_VERSION must be positive")
        if self.LIBRA_REWARDS_ENABLED and not self.LIBRA_REWARDS_STARTED_AT.strip():
            raise ValueError(
                "LIBRA_REWARDS_STARTED_AT is required when Libra rewards are enabled"
            )
        if self.LIBRA_REWARDS_STARTED_AT.strip():
            try:
                start = datetime.fromisoformat(
                    self.LIBRA_REWARDS_STARTED_AT.strip().replace("Z", "+00:00")
                )
            except ValueError as exc:
                raise ValueError("LIBRA_REWARDS_STARTED_AT must be an ISO-8601 instant") from exc
            if start.tzinfo is None:
                raise ValueError("LIBRA_REWARDS_STARTED_AT must include a timezone")
        return self

    @property
    def libra_rewards_started_at(self) -> datetime | None:
        value = self.LIBRA_REWARDS_STARTED_AT.strip()
        return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None

    @model_validator(mode="after")
    def _validate_robokassa(self) -> "Settings":
        credentials = (
            self.ROBOKASSA_MERCHANT_LOGIN.strip(),
            self.ROBOKASSA_PASSWORD1.strip(),
            self.ROBOKASSA_PASSWORD2.strip(),
        )
        if any(credentials) and not all(credentials):
            raise ValueError("all ROBOKASSA credentials must be configured together")
        if self.is_production and self.ROBOKASSA_TEST_MODE and all(credentials):
            raise ValueError("ROBOKASSA_TEST_MODE must be false in production")
        return self

    @property
    def robokassa_enabled(self) -> bool:
        return all((
            self.ROBOKASSA_MERCHANT_LOGIN.strip(),
            self.ROBOKASSA_PASSWORD1.strip(),
            self.ROBOKASSA_PASSWORD2.strip(),
        ))

    @property
    def libra_purchases_enabled(self) -> bool:
        return self.LIBRA_PURCHASES_ENABLED and self.robokassa_enabled

    @model_validator(mode="after")
    def _thread_pool_outsizes_the_image_ceiling(self) -> "Settings":
        """Keep the image semaphore from quietly becoming a fiction again.

        Separate from the check below because that one returns early outside
        production, and this invariant is just as wrong on a laptop.
        """
        if self.BLOCKING_THREAD_POOL_SIZE < self.MWX_IMAGE_CONCURRENCY + 8:
            raise ValueError(
                f"BLOCKING_THREAD_POOL_SIZE ({self.BLOCKING_THREAD_POOL_SIZE}) must "
                f"exceed MWX_IMAGE_CONCURRENCY ({self.MWX_IMAGE_CONCURRENCY}) by at "
                "least 8: image fetches would otherwise starve chapter uploads and "
                "the catalogue pass, and the semaphore would stop being the real limit."
            )
        return self

    @model_validator(mode="after")
    def _reject_development_defaults(self) -> "Settings":
        """Fail the boot instead of the visitor.

        Every setting checked here breaks something a deploy smoke test would
        not notice: the site renders, and only signing in or opening a chapter
        goes wrong, hours later and for someone else.
        """
        if not self.is_production:
            return self

        problems: list[str] = []
        if self.SECRET_KEY == DEV_SECRET_KEY:
            problems.append("SECRET_KEY is still the development default")
        if DEV_DB_PASSWORD in self.DATABASE_URL:
            problems.append("DATABASE_URL still carries the development password")
        if _is_local(self.NYORA_IMAGE_PUBLIC_URL):
            problems.append(
                "NYORA_IMAGE_PUBLIC_URL points at localhost, so no page image "
                "would load for a visitor"
            )
        local_origins = [origin for origin in self.CORS_ORIGINS if _is_local(origin)]
        if local_origins:
            problems.append("CORS_ORIGINS still lists " + ", ".join(local_origins))
        if not self.mail_enabled:
            problems.append(
                "password recovery needs MAIL_PROVIDER=resend, RESEND_API_KEY and MAIL_FROM"
            )
        elif "@resend.dev" in self.MAIL_FROM.lower():
            problems.append("MAIL_FROM still uses Resend's account-only test domain")
        if self.uses_s3_storage:
            # Half-configured object storage does not fail until the first team
            # uploads a chapter, and by then the failure belongs to them.
            if not self.S3_BUCKET.strip():
                problems.append("UPLOAD_STORAGE=s3 but S3_BUCKET is empty")
            if not (self.S3_ACCESS_KEY_ID.strip() and self.S3_SECRET_ACCESS_KEY.strip()):
                problems.append(
                    "UPLOAD_STORAGE=s3 but S3_ACCESS_KEY_ID/S3_SECRET_ACCESS_KEY are empty"
                )

        if problems:
            raise ValueError(
                "ENVIRONMENT=production with development settings:\n  - "
                + "\n  - ".join(problems)
                + "\nFill these in .env before starting."
            )
        return self

    class Config:
        env_file = ".env"
        case_sensitive = True


@lru_cache()
def get_settings() -> Settings:
    return Settings()
