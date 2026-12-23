"""Base for sources that publish whole job lists as open JSON or RSS feeds."""

import asyncio
import html
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime

from job_scout.adapters.base import DETAIL_BUDGET_S, BaseAdapter
from job_scout.models import (
    WARSAW_TZ,
    JobOffer,
    SalaryRange,
    SearchQuery,
    WorkMode,
    now_warsaw_iso,
)
from job_scout.normalize.dates import parse_date
from job_scout.normalize.requirements import normalize_requirements
from job_scout.normalize.salary import salary_from_text
from job_scout.normalize.text import html_to_plain_text, truncate_description
from job_scout.store import canonicalize_url, compute_job_id

logger = logging.getLogger("job_scout.adapters.feed")

CACHE_TTL_S = 1800.0


def feed_offer(
    source: str,
    link: str,
    title: str,
    company: str | None,
    location: str,
    description: str,
    posted: str | float | None,
    work_mode: list[WorkMode] | None = None,
    salary: list[SalaryRange] | None = None,
    contract_types: list[str] | None = None,
    attribution: str = "",
) -> JobOffer:
    """"posted" is an ISO date string or epoch seconds; "description" may be HTML or escaped HTML."""
    canon_url = canonicalize_url(link)
    now_iso = now_warsaw_iso()
    plain = html_to_plain_text(html.unescape(description))
    reqs, nice, confidence = normalize_requirements(html_or_text=plain)
    body, truncated = truncate_description(plain)
    if attribution:
        body = f"{body}\n\nSource: {attribution}, {link}"
    if isinstance(posted, int | float):
        posted = datetime.fromtimestamp(posted, WARSAW_TZ).isoformat()
    posted_at, date_confidence = parse_date(posted)
    return JobOffer(
        id=compute_job_id(canon_url),
        link=canon_url,
        source=source,
        title=title.strip(),
        company=company,
        location=location,
        description=body,
        description_truncated=truncated,
        requirements=reqs,
        requirements_confidence=confidence,
        nice_to_have=nice,
        salary=salary or salary_from_text(plain),
        work_mode=work_mode,
        raw_work_mode=location,
        contract_types=contract_types or [],
        posted_at=posted_at,
        date_confidence=date_confidence,
        first_seen_at=now_iso,
        last_checked_at=now_iso,
    )


Loader = Callable[[], Awaitable[list[JobOffer]]]


class FeedAdapter(BaseAdapter):
    keyword_search = False
    from_feed = True

    def __init__(self) -> None:
        self._cache: dict[str, tuple[float, list[JobOffer]]] = {}

    async def _gather(self, loaders: dict[str, Loader]) -> list[JobOffer]:
        """Loads stale feeds in parallel; what misses the budget is left for the next search."""
        now = time.monotonic()
        tasks = {
            asyncio.ensure_future(load()): key
            for key, load in loaders.items()
            if key not in self._cache or now - self._cache[key][0] > CACHE_TTL_S
        }
        failed: list[str] = []
        errors: list[BaseException] = []
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=DETAIL_BUDGET_S)
            for task in pending:
                task.cancel()
                failed.append(f"{tasks[task]} (timeout)")
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                error = task.exception()
                if error:
                    logger.warning("%s: feed %s failed: %r", self.id, tasks[task], error)
                    failed.append(f"{tasks[task]} ({type(error).__name__})")
                    errors.append(error)
                else:
                    self._cache[tasks[task]] = (now, task.result())
        offers = [o for key in loaders if key in self._cache for o in self._cache[key][1]]
        if errors and len(errors) == len(loaders):
            raise errors[0]
        self.partial_error = f"Feeds not read: {', '.join(sorted(failed))}" if failed else None
        return offers

    async def search(self, query: SearchQuery) -> list[JobOffer]:
        raise NotImplementedError

    async def fetch_detail(self, url: str) -> JobOffer:
        raise ValueError(f"'{self.id}' offers come with full text from search_jobs; search first")
