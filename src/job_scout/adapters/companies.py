"""Employers' public applicant-tracking feeds, listed in companies.json."""

import json
from functools import partial
from pathlib import Path
from typing import Any

from job_scout.adapters.feed import FeedAdapter, feed_offer
from job_scout.http import get_http_client
from job_scout.models import JobOffer, SearchQuery, WorkMode
from job_scout.normalize.location import open_to_poland
from job_scout.normalize.salary import salary_range
from job_scout.normalize.work_mode import normalize_work_mode

CONFIG = Path(__file__).parent.parent / "companies.json"
FEEDS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}?includeCompensation=true",
    "recruitee": "https://{}.recruitee.com/api/offers/",
    "workable": "https://apply.workable.com/api/v1/widget/accounts/{}?details=true",
}


def _modes(location: str, title: str, text: str, declared: str) -> list[WorkMode] | None:
    modes, _ = normalize_work_mode(f"{declared} {location} {title}")
    if modes:
        return modes
    # Ad text mentions offices and remote colleagues freely; only "hybrid" is safe to read from it.
    return [WorkMode.HYBRID] if "hybrid" in text.lower() or "hybryd" in text.lower() else None


def _jobs(system: str, data: Any) -> list[dict[str, Any]]:
    """Each system's payload as feed_offer arguments plus "places" and "remote"."""
    rows: list[dict[str, Any]] = []
    for job in data if system == "lever" else data["offers" if system == "recruitee" else "jobs"]:
        declared, salary, kinds, remote = "", None, [], False
        if system == "greenhouse":
            link, title, posted = job["absolute_url"], job["title"], job.get("first_published")
            places = str((job.get("location") or {}).get("name") or "").split(";")
            text = job.get("content") or ""
        elif system == "lever":
            cats = job.get("categories") or {}
            link, title = job["hostedUrl"], job["text"]
            posted = job["createdAt"] / 1000 if job.get("createdAt") else None
            places = cats.get("allLocations") or [cats.get("location") or ""]
            declared = str(job.get("workplaceType") or "")
            lists = "".join(f"<h3>{x['text']}</h3><ul>{x['content']}</ul>" for x in job.get("lists") or [])
            text = f"{job.get('description', '')}{lists}{job.get('additional', '')}"
            kinds = [cats.get("commitment")]
            pay = job.get("salaryRange") or {}
            salary = salary_range(
                pay.get("min"), pay.get("max"), pay.get("currency"), str(pay.get("interval", "year"))
            )
        elif system == "ashby":
            link, title, posted = job["jobUrl"], job["title"], job.get("publishedAt")
            places = [job.get("location") or ""] + [
                s.get("location") or "" for s in job.get("secondaryLocations") or []
            ]
            remote = bool(job.get("isRemote"))
            declared = str(job.get("workplaceType") or ("remote" if remote else ""))
            text = job.get("descriptionHtml") or job.get("descriptionPlain") or ""
            kinds = [job.get("employmentType")]
            for part in (job.get("compensation") or {}).get("summaryComponents") or []:
                if part.get("compensationType") == "Salary":
                    salary = salary_range(
                        part.get("minValue"),
                        part.get("maxValue"),
                        part.get("currencyCode"),
                        str(part.get("interval", "1 YEAR")),
                    )
                    break
        elif system == "recruitee":
            link, title = job["careers_url"], job["title"]
            posted = str(job.get("published_at") or "").removesuffix(" UTC").replace(" ", "T", 1)
            places = [f"{x.get('city')}, {x.get('country')}" for x in job.get("locations") or []]
            places = places or [job.get("location") or ""]
            remote = bool(job.get("remote"))
            declared = " ".join(k for k in ("remote", "hybrid") if job.get(k))
            declared += " onsite" if job.get("on_site") else ""
            text = f"{job.get('description', '')}{job.get('requirements', '')}"
            kinds = [job.get("employment_type_code")]
            pay = job.get("salary") or {}
            salary = salary_range(
                float(pay.get("min") or 0),
                float(pay.get("max") or 0),
                pay.get("currency"),
                str(pay.get("period") or "month"),
            )
        else:
            link, title, posted = job["url"], job["title"], job.get("published_on")
            places = [
                f"{x.get('city') or ''}, {x.get('country') or ''}" for x in job.get("locations") or []
            ] or [f"{job.get('city') or ''}, {job.get('country') or ''}"]
            remote = bool(job.get("telecommuting"))
            declared = "remote" if remote else ""
            text = job.get("description") or ""
            kinds = [job.get("employment_type")]
        places = [str(p).strip(" ,") for p in places]
        rows.append(
            {
                "link": link,
                "title": title,
                "posted": posted or None,
                "places": places,
                "remote": remote or "remote" in declared.lower(),
                "description": text,
                "salary": salary,
                "work_mode": _modes("; ".join(places), title, text, declared),
                "contract_types": [str(k) for k in kinds if k],
            }
        )
    return rows


def parse_board(system: str, company: str, data: Any) -> list[JobOffer]:
    offers = []
    for row in _jobs(system, data):
        places, remote = row.pop("places"), row.pop("remote")
        if any(open_to_poland(place, remote) for place in places):
            location = "; ".join(places)
            offers.append(feed_offer("companies", company=company, location=location, **row))
    return offers


class CompaniesAdapter(FeedAdapter):
    id = "companies"
    tier = 1

    async def _load(self, board: dict[str, str]) -> list[JobOffer]:
        url = FEEDS[board["system"]].format(board["board"])
        resp = await get_http_client().get(url, max_retries=0)
        resp.raise_for_status()
        return parse_board(board["system"], board["company"], resp.json())

    async def search(self, query: SearchQuery) -> list[JobOffer]:
        boards = json.loads(CONFIG.read_text(encoding="utf-8"))
        return await self._gather({b["company"]: partial(self._load, b) for b in boards})
