import json
import os
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv
from sqlalchemy import (
    create_engine,
    Column,
    Integer,
    Float,
    String,
    Text,
    DateTime,
    UniqueConstraint,
    case,
    inspect,
    or_,
    update,
)
from sqlalchemy.orm import declarative_base, sessionmaker

load_dotenv()

# ---------------------------------------------------------------------------
# Neon Postgres connection.
#
# Get this connection string from your Neon project dashboard -> Connection
# Details. It looks like:
#
#   DATABASE_URL=postgresql://user:password@ep-xxxx.aws.neon.tech/dbname?sslmode=require
#
# psycopg (v3) is used as the driver — SQLAlchemy needs the `+psycopg` in the
# URL scheme to pick it, so we rewrite a plain "postgresql://" string to
# "postgresql+psycopg://" automatically if that's what you pasted in.
# ---------------------------------------------------------------------------

DATABASE_URL = os.environ["DATABASE_URL"]

if DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("user_id", "thread_id", name="uq_conversations_user_thread"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(String, index=True, nullable=False)
    thread_id = Column(String, index=True, nullable=False)
    title = Column(String, default="New Chat")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(String, index=True, nullable=False)
    thread_id = Column(String, index=True)
    role = Column(String)
    content = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)


class UserUsage(Base):
    """
    A rolling hourly token budget per user, used to rate-limit chat usage.
    `tokens_used` is an approximation (see approx_token_count in app.py) —
    good enough to catch runaway usage without needing a provider-specific
    tokenizer for every model in the registry. The window resets itself the
    next time it's checked after `window_start` is more than an hour old.
    """

    __tablename__ = "user_usage"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(String, unique=True, index=True)
    window_start = Column(DateTime, default=datetime.utcnow)
    tokens_used = Column(Integer, default=0)
    # Lifetime counter — never reset by the rolling hourly window above.
    # Shown to the user as "total tokens used" in the usage popup.
    total_tokens_used = Column(Integer, default=0)
    # Per-user override of the app-wide hourly limit (HOURLY_TOKEN_LIMIT in
    # app.py, 2500 by default). NULL means "use the app-wide default".
    # Set to a specific number to raise (or lower) just this user's cap, or
    # to UNLIMITED_TOKEN_LIMIT (-1) to remove their cap entirely — e.g. for
    # an admin account. Manage this with set_user_token_limit() below.
    token_limit = Column(Integer, nullable=True)


class JobPreferences(Base):
    """
    Per-user job-search preferences, entered through the Settings modal.
    The chat agent reads these automatically whenever the user asks it to
    find jobs, so they never have to restate role/location/etc. in the chat
    itself — only an explicit mention in the message overrides these.
    """

    __tablename__ = "job_preferences"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(String, unique=True, index=True)
    role = Column(String, default="")  # e.g. "Backend Developer" — required for a search
    location = Column(String, default="")  # e.g. "Bangalore" or "Remote"
    country = Column(String, default="in")  # Adzuna 2-letter country code
    max_days_old = Column(Integer, default=3)  # "jobs from the last N days"
    results_per_page = Column(Integer, default=40)
    min_salary = Column(Integer, nullable=True)
    job_type = Column(String, default="any")  # any | full_time | part_time | contract | permanent
    remote_only = Column(Integer, default=0)  # 1/0
    keywords_exclude = Column(String, default="")  # comma-separated terms to filter out
    updated_at = Column(DateTime, default=datetime.utcnow)


class Resume(Base):
    """
    One parsed resume per user, uploaded through Settings -> Job Search ->
    Resume. `raw_text` is kept alongside the structured fields so the
    resume can be re-parsed later (e.g. after the extraction prompt gets
    better) without asking the user to re-upload it.

    Structured fields are stored as JSON text rather than a JSON column —
    this data is small, read-mostly, and this keeps the same simple-column
    pattern as everywhere else in this file, without needing a JSON-capable
    column type on every backend this might run on.

    Read by agent.py's search_jobs tool (as `resume` in the run config) to
    infer a role when none is given, and by job_scoring.py to score every
    listing's Skills Match / Experience Match against this data.
    """

    __tablename__ = "resumes"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(String, unique=True, index=True)
    filename = Column(String, default="")
    raw_text = Column(Text, default="")
    skills_json = Column(Text, default="[]")  # JSON list[str]
    experience_json = Column(Text, default="[]")  # JSON list[{title, company, years, description}]
    education_json = Column(Text, default="[]")  # JSON list[{degree, institution, year}]
    projects_json = Column(Text, default="[]")  # JSON list[{name, description}]
    preferred_roles_json = Column(Text, default="[]")  # JSON list[str], best-fit job titles
    experience_years = Column(Float, nullable=True)  # total years of experience, best estimate
    updated_at = Column(DateTime, default=datetime.utcnow)


class SavedJob(Base):
    """
    A job listing the user has bookmarked from a search result, so they can
    come back to it later without re-running the search. Listings don't
    come with a stable id from any of the sources in job_aggregator.py, so
    each saved job is keyed by `job_id` — a stable string computed the same
    way on the frontend (see computeJobId in lib/api.js): the job's URL when
    it has one, otherwise a lowercase "title::company::location" fallback.

    The full listing (title, company, description, etc.) is copied in at
    save time rather than re-fetched later, since Adzuna/RemoteOK/Remotive
    don't offer a "look this one listing back up" endpoint — once a search
    result scrolls out of the chat, this is the only place it still lives.
    """

    __tablename__ = "saved_jobs"
    __table_args__ = (UniqueConstraint("user_id", "job_id", name="uq_saved_jobs_user_job"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(String, index=True, nullable=False)
    job_id = Column(String, index=True, nullable=False)
    title = Column(String, default="")
    company = Column(String, default="")
    location = Column(String, default="")
    description = Column(Text, default="")
    url = Column(String, default="")
    created = Column(String, default="")  # original posting date/timestamp string from the source
    salary_min = Column(Integer, nullable=True)
    salary_max = Column(Integer, nullable=True)
    contract_time = Column(String, nullable=True)
    source = Column(String, default="")
    relevance_score = Column(Integer, nullable=True)
    saved_at = Column(DateTime, default=datetime.utcnow)


class DigestSubscription(Base):
    """
    One "daily job digest" subscription per user: every day at `send_time`
    (in the user's own `timezone`) the scheduler (scheduler.py) runs the
    same job search + ranking the chat agent uses, drops jobs this user was
    already emailed, and sends the best `max_jobs` to `to_email`.

    Safety / reliability columns:
      * email_confirmed  - double opt-in. Nothing is ever sent to an address
                           until its owner clicked the confirmation link, so
                           the feature can't be used to spam strangers.
      * last_sent_on     - the user's *local* date (YYYY-MM-DD) of the last
                           completed run; makes "at most once per local day"
                           trivial to check, regardless of server timezone.
      * locked_until /
        attempts_today /
        last_attempt_on  - claim-and-retry bookkeeping, see
                           claim_digest_send(). Lets several app instances
                           run the scheduler without double-sending.
      * sent_job_ids_json - recent job ids already emailed (de-duplication).
    """

    __tablename__ = "digest_subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(String, unique=True, index=True, nullable=False)
    to_email = Column(String, nullable=False)
    email_confirmed = Column(Integer, default=0, nullable=False)  # 1/0
    enabled = Column(Integer, default=1, nullable=False)  # 1/0
    send_time = Column(String, default="09:00", nullable=False)  # "HH:MM", user-local
    timezone = Column(String, default="UTC", nullable=False)  # IANA name, e.g. "Asia/Kolkata"
    max_jobs = Column(Integer, default=10, nullable=False)

    last_sent_on = Column(String, nullable=True)  # local date "YYYY-MM-DD"
    last_sent_at = Column(DateTime, nullable=True)  # UTC
    last_status = Column(String, default="", nullable=False)
    last_attempt_on = Column(String, nullable=True)  # local date "YYYY-MM-DD"
    attempts_today = Column(Integer, default=0, nullable=False)
    locked_until = Column(DateTime, nullable=True)  # UTC
    sent_job_ids_json = Column(Text, default="[]", nullable=False)

    confirm_sent_at = Column(DateTime, nullable=True)  # UTC, throttles confirmation emails
    last_test_at = Column(DateTime, nullable=True)  # UTC, throttles "send test" clicks
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class SearchSession(Base):
    """
    The job listings from the most recent search in ONE chat thread.

    search_jobs (agent.py) streams the full result list straight to the UI and
    deliberately returns only a one-line summary to the model, so chat memory
    never fills up with job descriptions. That left the agent unable to reason
    about the jobs it had just found. This table is the fix: the listings are
    parked here, server-side, and the agent pulls ONE job back on demand via
    get_job_details / save_job / tailor_resume_to_job / draft_cover_letter,
    referring to it by its rank number ("job 3") or a bit of its title/company.

    Keyed by `thread_key` (= "<user_id>:<thread_id>", the same namespaced id the
    LangGraph checkpointer uses) and always queried together with user_id, so a
    user can only ever read their own search results.
    """

    __tablename__ = "search_sessions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(String, index=True, nullable=False)
    thread_key = Column(String, unique=True, index=True, nullable=False)
    jobs_json = Column(Text, default="[]", nullable=False)
    meta_json = Column(Text, default="{}", nullable=False)  # role, location, country of that search
    updated_at = Column(DateTime, default=datetime.utcnow)


def init_db():
    Base.metadata.create_all(bind=engine)
    _ensure_user_usage_columns()


# Columns added to UserUsage after it was first deployed. Mapped to their
# ALTER TABLE type/default so a single loop can add whichever are missing.
_USER_USAGE_MIGRATIONS = {
    "total_tokens_used": "INTEGER DEFAULT 0",
    "token_limit": "INTEGER",
}


def _ensure_user_usage_columns():
    """
    `Base.metadata.create_all` only creates tables that don't exist yet — it
    never alters an existing table, so columns added to `UserUsage` after it
    was first deployed (total_tokens_used, token_limit) need a one-off
    ALTER TABLE. This runs once at startup and is a no-op for any column
    that's already there.

    Uses SQLAlchemy's `inspect()` instead of a raw PRAGMA/information_schema
    query so this works the same on Postgres (production, e.g. Neon) and
    SQLite (local dev) — `ALTER TABLE ... ADD COLUMN` is valid syntax on
    both.
    """
    try:
        inspector = inspect(engine)
        existing_columns = {col["name"] for col in inspector.get_columns("user_usage")}
        missing = {
            name: ddl for name, ddl in _USER_USAGE_MIGRATIONS.items() if name not in existing_columns
        }
        if missing:
            with engine.begin() as conn:
                for name, ddl in missing.items():
                    conn.exec_driver_sql(f"ALTER TABLE user_usage ADD COLUMN {name} {ddl}")
    except Exception:
        # Table may not exist yet on a brand-new database — create_all above
        # already created it with every column in that case, so it's safe
        # to continue rather than crash startup.
        pass


# ---------------------------------------------------------------------------
# Conversations — every query is scoped to user_id so one signed-in user can
# never read, rename, or delete another user's chats.
# ---------------------------------------------------------------------------


def create_or_update_conversation(user_id: str, thread_id: str, first_message: str | None = None):
    db = SessionLocal()

    try:
        conversation = (
            db.query(Conversation)
            .filter(Conversation.user_id == user_id, Conversation.thread_id == thread_id)
            .first()
        )

        if not conversation:
            title = "New Chat"

            if first_message:
                title = first_message.strip()[:40]
                if len(first_message.strip()) > 40:
                    title += "..."

            conversation = Conversation(
                user_id=user_id,
                thread_id=thread_id,
                title=title,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )

            db.add(conversation)

        else:
            conversation.updated_at = datetime.utcnow()

        db.commit()

    finally:
        db.close()


def get_conversation(user_id: str, thread_id: str):
    """Used to check ownership before returning/mutating a thread."""
    db = SessionLocal()

    try:
        return (
            db.query(Conversation)
            .filter(Conversation.user_id == user_id, Conversation.thread_id == thread_id)
            .first()
        )

    finally:
        db.close()


def list_conversations(user_id: str):
    db = SessionLocal()

    try:
        return (
            db.query(Conversation)
            .filter(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc())
            .all()
        )

    finally:
        db.close()


def rename_conversation(user_id: str, thread_id: str, title: str):
    db = SessionLocal()

    try:
        conversation = (
            db.query(Conversation)
            .filter(Conversation.user_id == user_id, Conversation.thread_id == thread_id)
            .first()
        )

        if not conversation:
            return None

        conversation.title = title
        conversation.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(conversation)
        return conversation

    finally:
        db.close()


def delete_conversation(user_id: str, thread_id: str):
    db = SessionLocal()

    try:
        db.query(ChatMessage).filter(
            ChatMessage.user_id == user_id, ChatMessage.thread_id == thread_id
        ).delete()

        db.query(Conversation).filter(
            Conversation.user_id == user_id, Conversation.thread_id == thread_id
        ).delete()

        db.query(SearchSession).filter(
            SearchSession.user_id == user_id, SearchSession.thread_key == f"{user_id}:{thread_id}"
        ).delete()

        db.commit()

    finally:
        db.close()


def save_chat_message(user_id: str, thread_id: str, role: str, content: str):
    db = SessionLocal()

    try:
        msg = ChatMessage(
            user_id=user_id,
            thread_id=thread_id,
            role=role,
            content=content,
            created_at=datetime.utcnow(),
        )

        db.add(msg)

        conversation = (
            db.query(Conversation)
            .filter(Conversation.user_id == user_id, Conversation.thread_id == thread_id)
            .first()
        )

        if conversation:
            conversation.updated_at = datetime.utcnow()

        db.commit()

    finally:
        db.close()


def get_chat_history(user_id: str, thread_id: str):
    db = SessionLocal()

    try:
        return (
            db.query(ChatMessage)
            .filter(ChatMessage.user_id == user_id, ChatMessage.thread_id == thread_id)
            .order_by(ChatMessage.created_at.asc())
            .all()
        )

    finally:
        db.close()


# ---------------------------------------------------------------------------
# Job search preferences — keyed by Clerk user id. Read by agent.py's
# search_jobs tool at call time.
# ---------------------------------------------------------------------------


def get_job_preferences(user_id: str):
    db = SessionLocal()

    try:
        return (
            db.query(JobPreferences)
            .filter(JobPreferences.user_id == user_id)
            .first()
        )

    finally:
        db.close()


def save_job_preferences(
    user_id: str,
    role: str,
    location: str = "",
    country: str = "in",
    max_days_old: int = 3,
    results_per_page: int = 40,
    min_salary: int | None = None,
    job_type: str = "any",
    remote_only: bool = False,
    keywords_exclude: str = "",
):
    db = SessionLocal()

    try:
        prefs = (
            db.query(JobPreferences)
            .filter(JobPreferences.user_id == user_id)
            .first()
        )

        if not prefs:
            prefs = JobPreferences(user_id=user_id)
            db.add(prefs)

        prefs.role = role
        prefs.location = location
        prefs.country = country or "in"
        prefs.max_days_old = max_days_old
        prefs.results_per_page = results_per_page
        prefs.min_salary = min_salary
        prefs.job_type = job_type
        prefs.remote_only = 1 if remote_only else 0
        prefs.keywords_exclude = keywords_exclude
        prefs.updated_at = datetime.utcnow()

        db.commit()
        db.refresh(prefs)
        return prefs

    finally:
        db.close()


# ---------------------------------------------------------------------------
# Resume — one per user, uploaded through Settings -> Job Search -> Resume.
# Parsed by agent.extract_resume_data at upload time; read back here by
# app.py to thread into the chat agent's run config (same pattern as
# JobPreferences above) and to power job_scoring.py.
# ---------------------------------------------------------------------------


def get_resume(user_id: str):
    db = SessionLocal()

    try:
        return db.query(Resume).filter(Resume.user_id == user_id).first()

    finally:
        db.close()


def save_resume(
    user_id: str,
    *,
    filename: str = "",
    raw_text: str = "",
    skills: list | None = None,
    experience: list | None = None,
    education: list | None = None,
    projects: list | None = None,
    preferred_roles: list | None = None,
    experience_years: float | None = None,
):
    """Creates or overwrites the signed-in user's single stored resume."""
    db = SessionLocal()

    try:
        resume = db.query(Resume).filter(Resume.user_id == user_id).first()

        if not resume:
            resume = Resume(user_id=user_id)
            db.add(resume)

        resume.filename = filename or ""
        resume.raw_text = raw_text or ""
        resume.skills_json = json.dumps(skills or [])
        resume.experience_json = json.dumps(experience or [])
        resume.education_json = json.dumps(education or [])
        resume.projects_json = json.dumps(projects or [])
        resume.preferred_roles_json = json.dumps(preferred_roles or [])
        resume.experience_years = experience_years
        resume.updated_at = datetime.utcnow()

        db.commit()
        db.refresh(resume)
        return resume

    finally:
        db.close()


def delete_resume(user_id: str) -> bool:
    db = SessionLocal()

    try:
        resume = db.query(Resume).filter(Resume.user_id == user_id).first()
        if not resume:
            return False
        db.delete(resume)
        db.commit()
        return True

    finally:
        db.close()


def resume_to_dict(resume) -> dict | None:
    """
    Deserializes a Resume row into the plain dict shape used both by the
    /resume API response and by the `resume` entry in the chat agent's run
    config. Returns None for "no resume uploaded yet" so callers can do
    `if resume_dict:` instead of checking for a specific sentinel shape.
    """
    if not resume:
        return None

    def _load(raw_json):
        try:
            return json.loads(raw_json or "[]")
        except (TypeError, ValueError):
            return []

    return {
        "filename": resume.filename or "",
        "skills": _load(resume.skills_json),
        "experience": _load(resume.experience_json),
        "education": _load(resume.education_json),
        "projects": _load(resume.projects_json),
        "preferred_roles": _load(resume.preferred_roles_json),
        "experience_years": resume.experience_years,
        "updated_at": resume.updated_at.isoformat() if resume.updated_at else None,
    }


def update_resume_fields(user_id: str, *, skills: list, preferred_roles: list, experience_years: float | None):
    """
    Partial-update entry point used by the Settings > Job Search > Resume
    edit UI — lets the user tweak their parsed skills, best-fit roles, and
    years of experience by hand (e.g. to delete a skill the parser picked
    up by mistake) without re-uploading and re-parsing the whole file.

    Unlike save_resume, this never touches filename/raw_text/experience/
    education/projects — those stay whatever they were from the last real
    upload. Creates an empty resume row if the user edits before ever
    uploading a file.
    """
    db = SessionLocal()

    try:
        resume = db.query(Resume).filter(Resume.user_id == user_id).first()

        if not resume:
            resume = Resume(user_id=user_id)
            db.add(resume)

        resume.skills_json = json.dumps(skills)
        resume.preferred_roles_json = json.dumps(preferred_roles)
        resume.experience_years = experience_years
        resume.updated_at = datetime.utcnow()

        db.commit()
        db.refresh(resume)
        return resume

    finally:
        db.close()


# ---------------------------------------------------------------------------
# Saved jobs — bookmarked listings, keyed by (user_id, job_id). See SavedJob
# above for how job_id is derived. Surfaced in the header's saved-jobs
# popup on the frontend.
# ---------------------------------------------------------------------------


def save_job(user_id: str, job_id: str, job: dict):
    """Bookmarks a listing. A no-op (returns the existing row) if this
    exact job_id is already saved for this user, rather than erroring or
    creating a duplicate."""
    db = SessionLocal()

    try:
        existing = (
            db.query(SavedJob)
            .filter(SavedJob.user_id == user_id, SavedJob.job_id == job_id)
            .first()
        )
        if existing:
            return existing

        saved = SavedJob(
            user_id=user_id,
            job_id=job_id,
            title=job.get("title") or "",
            company=job.get("company") or "",
            location=job.get("location") or "",
            description=job.get("description") or "",
            url=job.get("url") or "",
            created=str(job.get("created") or ""),
            salary_min=job.get("salary_min"),
            salary_max=job.get("salary_max"),
            contract_time=job.get("contract_time"),
            source=job.get("source") or "",
            relevance_score=job.get("relevance_score"),
            saved_at=datetime.utcnow(),
        )
        db.add(saved)
        db.commit()
        db.refresh(saved)
        return saved

    finally:
        db.close()


def list_saved_jobs(user_id: str):
    db = SessionLocal()

    try:
        return (
            db.query(SavedJob)
            .filter(SavedJob.user_id == user_id)
            .order_by(SavedJob.saved_at.desc())
            .all()
        )

    finally:
        db.close()


def delete_saved_job(user_id: str, job_id: str):
    db = SessionLocal()

    try:
        db.query(SavedJob).filter(SavedJob.user_id == user_id, SavedJob.job_id == job_id).delete()
        db.commit()

    finally:
        db.close()


def saved_job_to_dict(job) -> dict:
    return {
        "job_id": job.job_id,
        "title": job.title or "",
        "company": job.company or "",
        "location": job.location or "",
        "description": job.description or "",
        "url": job.url or "",
        "created": job.created or "",
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "contract_time": job.contract_time,
        "source": job.source or "",
        "relevance_score": job.relevance_score,
        "saved_at": job.saved_at.isoformat() if job.saved_at else None,
    }


# ---------------------------------------------------------------------------
# Per-user hourly token usage — a soft rate limit so one user's heavy usage
# (or a runaway conversation) can't run up the whole app's provider bill.
# ---------------------------------------------------------------------------

# Sentinel stored in `UserUsage.token_limit` meaning "no cap at all" — use
# this for admin accounts via set_user_token_limit(user_id, UNLIMITED_TOKEN_LIMIT).
UNLIMITED_TOKEN_LIMIT = -1


def get_usage_status(user_id: str, default_limit: int, window_seconds: int = 3600):
    """
    Returns (allowed, tokens_used, seconds_until_reset, total_tokens_used,
    effective_limit).

    `default_limit` is the app-wide fallback (HOURLY_TOKEN_LIMIT in app.py).
    If this user has a per-user override set (see set_user_token_limit),
    that's used instead — including UNLIMITED_TOKEN_LIMIT, which always
    reports `allowed=True` regardless of tokens_used. `effective_limit` is
    whichever limit actually applied, so callers (the /usage route, the
    chat-lock check) don't need to know about overrides themselves.

    Also auto-resets the hourly window if it's been more than
    window_seconds since it started — callers don't need a separate
    "reset" step. `total_tokens_used` is a lifetime counter that this
    reset never touches.
    """
    db = SessionLocal()

    try:
        usage = db.query(UserUsage).filter(UserUsage.user_id == user_id).first()
        now = datetime.utcnow()

        if not usage:
            usage = UserUsage(
                user_id=user_id, window_start=now, tokens_used=0, total_tokens_used=0, token_limit=None
            )
            db.add(usage)
            db.commit()
            db.refresh(usage)

        elapsed = (now - usage.window_start).total_seconds()

        if elapsed >= window_seconds:
            usage.window_start = now
            usage.tokens_used = 0
            db.commit()
            elapsed = 0

        seconds_until_reset = max(0, int(window_seconds - elapsed))
        effective_limit = default_limit if usage.token_limit is None else usage.token_limit
        unlimited = effective_limit == UNLIMITED_TOKEN_LIMIT
        allowed = True if unlimited else usage.tokens_used < effective_limit

        return allowed, usage.tokens_used, seconds_until_reset, (usage.total_tokens_used or 0), effective_limit

    finally:
        db.close()


def add_usage(user_id: str, tokens: int):
    """
    Adds to this user's usage counter for the current window, and to their
    lifetime total (which is never reset).
    """
    db = SessionLocal()

    try:
        usage = db.query(UserUsage).filter(UserUsage.user_id == user_id).first()

        if not usage:
            usage = UserUsage(
                user_id=user_id, window_start=datetime.utcnow(), tokens_used=0, total_tokens_used=0, token_limit=None
            )
            db.add(usage)

        spent = max(0, tokens)
        usage.tokens_used = (usage.tokens_used or 0) + spent
        usage.total_tokens_used = (usage.total_tokens_used or 0) + spent
        db.commit()

    finally:
        db.close()


def set_user_token_limit(user_id: str, limit: int | None):
    """
    Manually override one user's hourly token limit. Creates the user's
    usage row if it doesn't exist yet, so this works even before they've
    ever sent a message. Run this from a one-off script or a Python shell —
    there's no admin UI for it yet.

        set_user_token_limit("user_abc123", 10000)               # raise their cap to 10,000
        set_user_token_limit("user_admin1", UNLIMITED_TOKEN_LIMIT)  # no cap at all
        set_user_token_limit("user_abc123", None)                 # back to the app-wide default
    """
    db = SessionLocal()

    try:
        usage = db.query(UserUsage).filter(UserUsage.user_id == user_id).first()

        if not usage:
            usage = UserUsage(
                user_id=user_id, window_start=datetime.utcnow(), tokens_used=0, total_tokens_used=0
            )
            db.add(usage)

        usage.token_limit = limit
        db.commit()

    finally:
        db.close()


def get_user_token_limit(user_id: str) -> int | None:
    """
    Returns this user's raw override (None if they're on the app-wide
    default, or UNLIMITED_TOKEN_LIMIT if their cap has been removed).
    """
    db = SessionLocal()

    try:
        usage = db.query(UserUsage).filter(UserUsage.user_id == user_id).first()
        return usage.token_limit if usage else None

    finally:
        db.close()


# ---------------------------------------------------------------------------
# Daily job digest — see DigestSubscription above, digest.py (what gets
# sent), scheduler.py (when) and digest_routes.py (the HTTP API).
#
# Everything here returns plain dicts rather than ORM rows, so callers in the
# scheduler thread never touch a detached/closed SQLAlchemy session.
# ---------------------------------------------------------------------------

MAX_SENT_IDS_REMEMBERED = 400


def utcnow() -> datetime:
    """Naive UTC "now" (the rest of this file stores naive UTC datetimes)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def digest_to_dict(sub) -> dict | None:
    if not sub:
        return None

    try:
        sent_ids = json.loads(sub.sent_job_ids_json or "[]")
    except (TypeError, ValueError):
        sent_ids = []

    return {
        "id": sub.id,
        "user_id": sub.user_id,
        "to_email": sub.to_email,
        "email_confirmed": bool(sub.email_confirmed),
        "enabled": bool(sub.enabled),
        "send_time": sub.send_time,
        "timezone": sub.timezone,
        "max_jobs": sub.max_jobs,
        "last_sent_on": sub.last_sent_on,
        "last_sent_at": sub.last_sent_at,
        "last_status": sub.last_status or "",
        "confirm_sent_at": sub.confirm_sent_at,
        "last_test_at": sub.last_test_at,
        "sent_job_ids": sent_ids if isinstance(sent_ids, list) else [],
    }


def get_digest_subscription(user_id: str) -> dict | None:
    db = SessionLocal()
    try:
        return digest_to_dict(
            db.query(DigestSubscription).filter(DigestSubscription.user_id == user_id).first()
        )
    finally:
        db.close()


def upsert_digest_subscription(
    user_id: str,
    *,
    to_email: str,
    send_time: str,
    timezone_name: str,
    max_jobs: int,
    enabled: bool,
) -> dict:
    """Creates or updates the user's subscription. Changing the destination
    address resets `email_confirmed` (the new address must be re-confirmed)
    and clears the "already sent" memory."""
    db = SessionLocal()
    try:
        sub = db.query(DigestSubscription).filter(DigestSubscription.user_id == user_id).first()
        if not sub:
            sub = DigestSubscription(user_id=user_id, to_email=to_email, email_confirmed=0)
            db.add(sub)

        if sub.to_email != to_email:
            sub.to_email = to_email
            sub.email_confirmed = 0
            sub.confirm_sent_at = None
            sub.sent_job_ids_json = "[]"

        sub.send_time = send_time
        sub.timezone = timezone_name
        sub.max_jobs = max_jobs
        sub.enabled = 1 if enabled else 0
        sub.updated_at = utcnow()

        db.commit()
        db.refresh(sub)
        return digest_to_dict(sub)
    finally:
        db.close()


def delete_digest_subscription(user_id: str) -> bool:
    db = SessionLocal()
    try:
        deleted = db.query(DigestSubscription).filter(DigestSubscription.user_id == user_id).delete()
        db.commit()
        return bool(deleted)
    finally:
        db.close()


def set_digest_enabled(user_id: str, enabled: bool) -> dict | None:
    db = SessionLocal()
    try:
        sub = db.query(DigestSubscription).filter(DigestSubscription.user_id == user_id).first()
        if not sub:
            return None
        sub.enabled = 1 if enabled else 0
        sub.updated_at = utcnow()
        db.commit()
        db.refresh(sub)
        return digest_to_dict(sub)
    finally:
        db.close()


def confirm_digest_email(user_id: str, to_email: str) -> bool:
    """Marks the address confirmed - but only if it is still the address on
    file (a confirmation link for an address the user has since replaced
    must not confirm the new one)."""
    db = SessionLocal()
    try:
        updated = (
            db.query(DigestSubscription)
            .filter(DigestSubscription.user_id == user_id, DigestSubscription.to_email == to_email)
            .update({"email_confirmed": 1, "updated_at": utcnow()})
        )
        db.commit()
        return bool(updated)
    finally:
        db.close()


def touch_digest_timestamp(user_id: str, column: str, when: datetime | None = None):
    """Stamps confirm_sent_at / last_test_at (used to throttle those actions)."""
    if column not in ("confirm_sent_at", "last_test_at"):
        raise ValueError(f"Unsupported column: {column}")
    db = SessionLocal()
    try:
        db.query(DigestSubscription).filter(DigestSubscription.user_id == user_id).update(
            {column: when or utcnow()}
        )
        db.commit()
    finally:
        db.close()


def list_active_digest_subscriptions() -> list[dict]:
    """Every subscription the scheduler should even consider: enabled and
    with a confirmed address."""
    db = SessionLocal()
    try:
        rows = (
            db.query(DigestSubscription)
            .filter(DigestSubscription.enabled == 1, DigestSubscription.email_confirmed == 1)
            .all()
        )
        return [digest_to_dict(r) for r in rows]
    finally:
        db.close()


def claim_digest_send(
    sub_id: int,
    local_date: str,
    now_utc: datetime,
    *,
    lock_minutes: int = 10,
    max_attempts: int = 3,
) -> bool:
    """
    Atomically "claims" today's digest for one subscription. Returns True for
    exactly one caller; everyone else (another app instance, the next
    scheduler tick while a send is still running) gets False.

    It's a single conditional UPDATE, so it is race-free on Postgres and
    SQLite alike without any extra locking. The claim succeeds only if:
      * the digest hasn't already been completed for this local date,
      * no other worker holds an unexpired lock,
      * fewer than `max_attempts` attempts were made today.

    The lock is deliberately NOT released on failure: it simply expires, which
    spaces retries `lock_minutes` apart (up to `max_attempts` per day).
    """
    stmt = (
        update(DigestSubscription)
        .where(
            DigestSubscription.id == sub_id,
            DigestSubscription.enabled == 1,
            DigestSubscription.email_confirmed == 1,
            or_(DigestSubscription.last_sent_on.is_(None), DigestSubscription.last_sent_on != local_date),
            or_(DigestSubscription.locked_until.is_(None), DigestSubscription.locked_until < now_utc),
            or_(
                DigestSubscription.last_attempt_on.is_(None),
                DigestSubscription.last_attempt_on != local_date,
                DigestSubscription.attempts_today < max_attempts,
            ),
        )
        .values(
            locked_until=now_utc + timedelta(minutes=lock_minutes),
            attempts_today=case(
                (DigestSubscription.last_attempt_on == local_date, DigestSubscription.attempts_today + 1),
                else_=1,
            ),
            last_attempt_on=local_date,
        )
        .execution_options(synchronize_session=False)
    )

    db = SessionLocal()
    try:
        result = db.execute(stmt)
        db.commit()
        return result.rowcount == 1
    finally:
        db.close()


def finish_digest_send(
    sub_id: int,
    *,
    local_date: str,
    status: str,
    completed: bool,
    new_job_ids: list[str] | None = None,
):
    """
    Records the outcome of a claimed run.
      completed=True  -> done for today (sent, or nothing new to send): stamp
                         last_sent_on, release the lock, remember job ids.
      completed=False -> failed: keep the lock so the retry waits for it to
                         expire; only the status text is updated.
    """
    db = SessionLocal()
    try:
        sub = db.query(DigestSubscription).filter(DigestSubscription.id == sub_id).first()
        if not sub:
            return

        sub.last_status = (status or "")[:200]

        if completed:
            sub.last_sent_on = local_date
            sub.last_sent_at = utcnow()
            sub.locked_until = None

            if new_job_ids:
                try:
                    previous = json.loads(sub.sent_job_ids_json or "[]")
                except (TypeError, ValueError):
                    previous = []
                merged = list(dict.fromkeys(list(new_job_ids) + list(previous)))
                sub.sent_job_ids_json = json.dumps(merged[:MAX_SENT_IDS_REMEMBERED])

        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Search sessions - the listings behind the agent's job-reasoning tools.
# See the SearchSession model above for why these exist.
# ---------------------------------------------------------------------------


def save_search_session(user_id: str, thread_key: str, jobs: list[dict], meta: dict | None = None):
    """Replaces this thread's remembered search results with the latest search."""
    db = SessionLocal()
    try:
        row = db.query(SearchSession).filter(SearchSession.thread_key == thread_key).first()
        if row and row.user_id != user_id:
            return  # never overwrite someone else's thread, whatever the caller passes
        if not row:
            row = SearchSession(user_id=user_id, thread_key=thread_key)
            db.add(row)

        row.jobs_json = json.dumps(jobs, ensure_ascii=False)
        row.meta_json = json.dumps(meta or {}, ensure_ascii=False)
        row.updated_at = utcnow()
        db.commit()
    finally:
        db.close()


def get_search_session(user_id: str, thread_key: str) -> dict | None:
    """Returns {"jobs": [...], "meta": {...}} or None if this thread hasn't searched yet."""
    db = SessionLocal()
    try:
        row = (
            db.query(SearchSession)
            .filter(SearchSession.user_id == user_id, SearchSession.thread_key == thread_key)
            .first()
        )
        if not row:
            return None
        try:
            jobs = json.loads(row.jobs_json or "[]")
            meta = json.loads(row.meta_json or "{}")
        except (TypeError, ValueError):
            return None
        return {"jobs": jobs if isinstance(jobs, list) else [], "meta": meta if isinstance(meta, dict) else {}}
    finally:
        db.close()