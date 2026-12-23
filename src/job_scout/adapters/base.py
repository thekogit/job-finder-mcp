import asyncio
import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from urllib.parse import unquote, urlparse

from job_scout.http import RobotsDisallowed, get_http_client
from job_scout.models import (
    JobOffer,
    SearchQuery,
    ValidityResult,
    now_warsaw_iso,
)
from job_scout.normalize.location import is_warsaw_location
from job_scout.normalize.relevance import title_score

logger = logging.getLogger("job_scout.adapters.base")

COMMON_EXPIRY_MARKERS = [
    "oferta wygasła",
    "ogłoszenie jest nieaktualne",
    "ogłoszenie wygasło",
    "ta oferta jest już nieaktualna",
    "this job is no longer available",
    "no longer accepting applications",
    "this position has been filled",
    "ogłoszenie zakończone",
    "oferta nie jest już dostępna",
    "nie znaleziono oferty",
    "ta oferta pracy wygasła",
]


# Registry cancels a source after 45 s and discards everything it fetched.
# Adapters that fetch detail pages one by one stop at this budget and return what they have.
DETAIL_BUDGET_S = 38.0
# Five listing pages take about 10 s at the host rate limit, leaving room for detail pages.
KEYWORDLESS_PAGES = 5


class BaseAdapter(ABC):
    id: str
    tier: int
    enabled_by_default: bool = True
    robots_ok: bool = True
    # False when the site cannot search by keyword, so results are checked after fetching.
    keyword_search: bool = True
    # True when offers come whole from a feed and have no detail page to parse.
    from_feed: bool = False
    partial_error: str | None = None
    expiry_markers: list[str] = COMMON_EXPIRY_MARKERS

    @abstractmethod
    async def search(self, query: SearchQuery) -> list[JobOffer]:
        return []

    @abstractmethod
    async def fetch_detail(self, url: str) -> JobOffer:
        now_iso = now_warsaw_iso()
        return JobOffer(
            id="fallback",
            link=url,
            source=self.id,
            title="Unknown",
            description="",
            requirements=[],
            first_seen_at=now_iso,
            last_checked_at=now_iso,
            is_valid=False,
        )

    async def _fetch_details(
        self, links: list[str], query: SearchQuery, started: float | None = None
    ) -> list[JobOffer]:
        """"started" is when the search began, if reading the listing took a part of the budget."""
        offers: list[JobOffer] = []
        deadline = (started or time.monotonic()) + DETAIL_BUDGET_S
        links = list(dict.fromkeys(links))
        keywords = query.keywords
        if keywords:
            # The budget covers few detail pages, so likely matches go first.
            links.sort(key=lambda link: -title_score(keywords, unquote(urlparse(link).path)))
        disallowed: RobotsDisallowed | None = None
        for link in links[: min(query.limit, 100)]:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                offer = await asyncio.wait_for(self.fetch_detail(link), remaining)
            except TimeoutError:
                break
            except RobotsDisallowed as e:
                disallowed = e
                continue
            except Exception as e:
                logger.debug("%s: failed fetching detail %s: %s", self.id, link, e)
                continue
            if is_warsaw_location(offer.location, offer.work_mode, query.include_metro):
                offers.append(offer)
        if time.monotonic() >= deadline:
            logger.info("%s: detail budget reached after %d offers", self.id, len(offers))
        if disallowed and not offers:
            raise disallowed
        return offers

    async def _listing_links(
        self, first: str, page: str, keywords: str | None, links_in: Callable[[str], list[str]]
    ) -> list[str]:
        """For boards without keyword search: read more listing pages, so there is more to rank."""
        client = get_http_client()
        links: list[str] = []
        for number in range(1, KEYWORDLESS_PAGES + 1 if keywords else 2):
            resp = await client.get(first if number == 1 else page.format(number))
            if resp.status_code != 200:
                logger.warning("%s listing page %d returned %d", self.id, number, resp.status_code)
                break
            links += links_in(resp.text)
        return links

    async def check_valid(self, url: str) -> ValidityResult:
        now_iso = now_warsaw_iso()
        client = get_http_client()
        try:
            resp = await client.get(url)
            if resp.status_code in (404, 410):
                return ValidityResult(
                    url=url,
                    is_valid=False,
                    reason=f"HTTP {resp.status_code}",
                    checked_at=now_iso,
                )

            # Check if redirected to search or listing page
            target_path = str(resp.url.path).lower()
            if any(p in target_path for p in ("/search", "/praca?", "/oferty-pracy", "/jobs?", "/wyniki")):
                orig_path = str(urlparse(url).path).lower()
                if orig_path != target_path:
                    return ValidityResult(
                        url=url,
                        is_valid=False,
                        reason=f"Redirected to listing page: {resp.url}",
                        checked_at=now_iso,
                    )

            body_lower = resp.text.lower()
            all_markers = self.expiry_markers + COMMON_EXPIRY_MARKERS
            for marker in all_markers:
                if marker.lower() in body_lower:
                    return ValidityResult(
                        url=url,
                        is_valid=False,
                        reason=f"Expiry marker found: '{marker}'",
                        checked_at=now_iso,
                    )

            return ValidityResult(
                url=url,
                is_valid=True,
                reason=None,
                checked_at=now_iso,
            )
        except RobotsDisallowed as e:
            # Unknown is not expired: dropping the offer would lose it.
            return ValidityResult(
                url=url, is_valid=True, reason=f"Not checked: {e}", checked_at=now_iso
            )
        except Exception as e:
            return ValidityResult(
                url=url,
                is_valid=False,
                reason=f"Request error: {e}",
                checked_at=now_iso,
            )
