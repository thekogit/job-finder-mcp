"""Remote jobs open to Poland or the EU, from boards that publish open feeds.

Each board asks for a link back and to be named as the source; offers carry both.
Remotive is left out because its robots.txt disallows /api/.
"""

import email.utils
import xml.etree.ElementTree as ET
from functools import partial
from typing import Any
from urllib.parse import quote_plus

from job_scout.adapters.feed import FeedAdapter, feed_offer
from job_scout.http import get_http_client
from job_scout.models import JobOffer, SearchQuery, WorkMode
from job_scout.normalize.location import open_to_poland
from job_scout.normalize.salary import salary_range

REMOTEOK = "https://remoteok.com/api"
WWR = "https://weworkremotely.com/remote-jobs.rss"
HIMALAYAS = "https://himalayas.app/jobs/api/search?country=PL&sort=recent"
HIMALAYAS_PAGES = 3


def parse_remoteok(data: list[dict[str, Any]]) -> list[JobOffer]:
    offers = []
    # The first element is the legal notice.
    for job in data[1:]:
        location = str(job.get("location") or "")
        if not open_to_poland(location, remote=True):
            continue
        offers.append(
            feed_offer(
                "remote",
                link=job["url"],
                title=job["position"],
                company=job.get("company") or None,
                location=f"Remote: {location}",
                description=job.get("description") or "",
                posted=job.get("date"),
                work_mode=[WorkMode.REMOTE],
                salary=salary_range(job.get("salary_min"), job.get("salary_max"), "USD", "year"),
                attribution="Remote OK",
            )
        )
    return offers


def parse_wwr(rss: str) -> list[JobOffer]:
    offers = []
    for item in ET.fromstring(rss).iter("item"):
        region = item.findtext("region") or ""
        countries = item.findtext("country") or ""
        if not ("Poland" in countries if countries else open_to_poland(region, remote=True)):
            continue
        company, separator, title = (item.findtext("title") or "").partition(": ")
        published = email.utils.parsedate_tz(item.findtext("pubDate") or "")
        kind = item.findtext("type")
        offers.append(
            feed_offer(
                "remote",
                link=item.findtext("link") or "",
                title=title if separator else company,
                company=company if separator else None,
                location=f"Remote: {region}",
                description=item.findtext("description") or "",
                posted=email.utils.mktime_tz(published) if published else None,
                work_mode=[WorkMode.REMOTE],
                contract_types=[kind] if kind else [],
                attribution="We Work Remotely",
            )
        )
    return offers


def parse_himalayas(data: dict[str, Any]) -> list[JobOffer]:
    offers = []
    for job in data["jobs"]:
        countries = job.get("locationRestrictions") or []
        # No restriction means worldwide.
        if countries and "Poland" not in countries:
            continue
        kind = job.get("employmentType")
        offers.append(
            feed_offer(
                "remote",
                link=job["guid"],
                title=job["title"],
                company=job.get("companyName") or None,
                location="Remote: Poland" if countries else "Remote: Worldwide",
                description=job.get("description") or "",
                posted=job.get("pubDate"),
                work_mode=[WorkMode.REMOTE],
                salary=salary_range(
                    job.get("minSalary"),
                    job.get("maxSalary"),
                    job.get("currency") or "USD",
                    job.get("salaryPeriod") or "annual",
                ),
                contract_types=[kind] if kind else [],
                attribution="Himalayas",
            )
        )
    return offers


class RemoteAdapter(FeedAdapter):
    id = "remote"
    tier = 2

    async def _get(self, url: str) -> Any:
        resp = await get_http_client().get(url, max_retries=0)
        resp.raise_for_status()
        return resp

    async def _remoteok(self) -> list[JobOffer]:
        return parse_remoteok((await self._get(REMOTEOK)).json())

    async def _wwr(self) -> list[JobOffer]:
        return parse_wwr((await self._get(WWR)).text)

    async def _himalayas(self, keywords: str) -> list[JobOffer]:
        url = f"{HIMALAYAS}&q={quote_plus(keywords)}" if keywords else HIMALAYAS
        offers: list[JobOffer] = []
        for page in range(1, HIMALAYAS_PAGES + 1):
            data = (await self._get(f"{url}&page={page}")).json()
            offers.extend(parse_himalayas(data))
            if len(data["jobs"]) < 20:
                break
        return offers

    async def search(self, query: SearchQuery) -> list[JobOffer]:
        keywords = query.keywords or ""
        return await self._gather(
            {
                "Remote OK": self._remoteok,
                "We Work Remotely": self._wwr,
                f"Himalayas {keywords}".strip(): partial(self._himalayas, keywords),
            }
        )
