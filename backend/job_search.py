"""
One job-search pipeline, two callers.

Both the chat agent's `search_jobs` tool (agent.py) and the daily email digest
(digest.py) need to do the exact same thing: resolve the role/location from the
user's saved preferences + resume, pull listings from every source, and rank
them by relevance. Keeping that logic here means the two can never drift apart
- a ranking fix made once shows up in the chat *and* in the email.
"""

import os
from dataclasses import dataclass, field

from job_aggregator import search_all_sources
from job_scoring import score_and_rank_jobs

DEFAULT_JOB_COUNT = 60
MAX_JOB_COUNT = 100


@dataclass
class JobSearchResult:
    jobs: list[dict] = field(default_factory=list)
    total_count: int = 0
    role: str = ""
    location: str = ""
    days: int = 3
    used_resume_role: bool = False
    # Set when the search couldn't produce any jobs. `message` is written so it
    # can be handed straight to the chat model as the tool result.
    error_kind: str | None = None  # "no_role" | "source_error" | "no_jobs"
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.error_kind is None and bool(self.jobs)


def run_job_search(
    prefs: dict | None,
    resume: dict | None,
    *,
    role: str | None = None,
    location: str | None = None,
    max_days_old: int | None = None,
    count: int | None = None,
) -> JobSearchResult:
    prefs = prefs or {}
    resume = resume or {}

    effective_role = (role or prefs.get("role") or "").strip()
    used_resume_role = False

    if not effective_role:
        preferred_roles = resume.get("preferred_roles") or []
        if preferred_roles:
            effective_role = preferred_roles[0].strip()
            used_resume_role = True

    if not effective_role:
        return JobSearchResult(
            error_kind="no_role",
            message=(
                "No role to search for. Ask the user to either tell you what "
                "role/keywords to search, save a role in Settings -> Job Search, "
                "or upload a resume there so a role can be inferred automatically."
            ),
        )

    effective_location = (location if location is not None else prefs.get("location")) or ""
    if prefs.get("remote_only") and not effective_location:
        effective_location = "Remote"

    effective_days = max_days_old or prefs.get("max_days_old") or 3

    # `results_per_page` in saved preferences is a *display* page size for the
    # UI - not a cap on how many jobs to fetch. Only an explicit count caps the
    # pool; otherwise fetch a deep pool so there's something to page through.
    requested_count = max(1, min(int(count), MAX_JOB_COUNT)) if count else DEFAULT_JOB_COUNT

    job_type = prefs.get("job_type") if prefs.get("job_type") not in (None, "any") else None

    # Fetch a wider pool than we'll keep so relevance ranking has real
    # candidates to choose between.
    fetch_count = min(MAX_JOB_COUNT, max(requested_count * 2, requested_count + 20))

    jobs, total_count, source_errors = search_all_sources(
        app_id=os.getenv("ADZUNA_APP_ID"),
        app_key=os.getenv("ADZUNA_APP_KEY"),
        what=effective_role,
        where=effective_location,
        country=prefs.get("country") or "in",
        results_per_page=fetch_count,
        max_days_old=effective_days,
        min_salary=prefs.get("min_salary"),
        job_type=job_type,
        what_exclude=prefs.get("keywords_exclude"),
    )

    base = dict(
        role=effective_role,
        location=effective_location,
        days=effective_days,
        used_resume_role=used_resume_role,
    )

    if not jobs:
        if source_errors:
            return JobSearchResult(
                error_kind="source_error",
                message="Job search failed: " + "; ".join(f"{name}: {msg}" for name, msg in source_errors.items()),
                **base,
            )
        where_note = f" in {effective_location}" if effective_location else ""
        return JobSearchResult(
            error_kind="no_jobs",
            message=f"No jobs found matching '{effective_role}'{where_note}.",
            **base,
        )

    ranked = score_and_rank_jobs(
        jobs,
        role_query=effective_role,
        wanted_location=effective_location,
        remote_only=bool(prefs.get("remote_only")),
        min_salary=prefs.get("min_salary"),
        max_days_old=effective_days,
        resume=resume,
    )[:requested_count]

    return JobSearchResult(jobs=ranked, total_count=total_count, **base)