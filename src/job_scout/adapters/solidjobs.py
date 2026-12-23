"""SOLID.Jobs public offer feed; the newest 500 offers reach back about four weeks."""

from typing import Any

from job_scout.adapters.feed import FeedAdapter, feed_offer
from job_scout.http import get_http_client
from job_scout.models import JobOffer, SalaryContract, SearchQuery, WorkMode
from job_scout.normalize.location import is_warsaw_location
from job_scout.normalize.salary import salary_range

# The API requires a campaign name; it identifies no one.
FEED = "https://solid.jobs/public-api/offers?campaign=job-search"
CONTRACTS = {
    "b2b": SalaryContract.B2B,
    "uop": SalaryContract.UOP,
    "uz": SalaryContract.UZ,
    "uod": SalaryContract.UOD,
}


def parse_feed(data: dict[str, Any]) -> list[JobOffer]:
    offers = []
    for job in data["jobs"]:
        flags = (("isRemote", WorkMode.REMOTE), ("isHybrid", WorkMode.HYBRID))
        modes = [mode for flag, mode in flags if job.get(flag)] or [WorkMode.ONSITE]
        cities = ", ".join(job.get("locations") or [])
        pay = job.get("salary") or {}
        kind = str(pay.get("employmentType") or "")
        offer = feed_offer(
            "solidjobs",
            link=job["url"],
            title=job["title"],
            company=job.get("company"),
            location=f"Remote, {cities}" if job.get("isRemote") else cities,
            description=job.get("description") or "",
            posted=job.get("validFrom"),
            work_mode=modes,
            salary=salary_range(
                pay.get("from"),
                pay.get("to"),
                pay.get("currency"),
                str(pay.get("period") or "month"),
                contract=CONTRACTS.get(kind.lower(), SalaryContract.UNKNOWN),
            ),
            contract_types=[kind] if kind else [],
        )
        skills = [str(s["name"]) for s in job.get("skills") or [] if s.get("name")]
        if skills:
            offer.requirements, offer.requirements_confidence = skills[:40], "structured"
        offer.student_programme = offer.student_programme or kind == "Staż"
        offers.append(offer)
    return offers


class SolidJobsAdapter(FeedAdapter):
    id = "solidjobs"
    tier = 2
    expiry_markers = [
        "not found",
        "ogłoszenie wygasło",
        "oferta wygasła",
        "nie znaleziono oferty",
    ]

    async def _load(self) -> list[JobOffer]:
        resp = await get_http_client().get(FEED, max_retries=0)
        resp.raise_for_status()
        return parse_feed(resp.json())

    async def search(self, query: SearchQuery) -> list[JobOffer]:
        offers = await self._gather({"solid.jobs": self._load})
        return [
            o
            for o in offers
            if is_warsaw_location(o.location, o.work_mode, query.include_metro)
        ]
