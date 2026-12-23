import asyncio
from pathlib import Path

import pytest

from job_scout.adapters.base import BaseAdapter
from job_scout.adapters.linkedin import LinkedInAdapter
from job_scout.adapters.nofluffjobs import NoFluffJobsAdapter
from job_scout.adapters.pracuj import PracujAdapter
from job_scout.adapters.theprotocol import TheProtocolAdapter
from job_scout.models import JobOffer, SearchQuery

JUNK = ("_typeof", "--gp-", "cookie", "Sign in", "@context")


def _parse(adapter: BaseAdapter, name: str) -> JobOffer:
    html = Path(f"tests/fixtures/{adapter.id}/{name}.html").read_text(encoding="utf-8")
    offer: JobOffer = adapter._parse_job_posting(html, "https://example.com/job")  # type: ignore[attr-defined]
    return offer


def _assert_ad_text_only(offer: JobOffer) -> None:
    text = "\n".join([offer.description, *offer.requirements, *offer.nice_to_have])
    assert not [junk for junk in JUNK if junk.lower() in text.lower()]


@pytest.mark.parametrize(
    "adapter, low, high",
    [(PracujAdapter(), 20000, 25000), (TheProtocolAdapter(), 12000, 15000)],
)
def test_pay_and_clean_text(adapter, low, high):
    offer = _parse(adapter, "detail_pay")
    assert offer.salary
    assert [(s.min, s.max, s.contract, s.gross_net, s.period) for s in offer.salary] == [
        (low, high, "b2b", "net", "month")
    ]
    assert offer.requirements and offer.description
    _assert_ad_text_only(offer)


def test_jsonld_pay_without_page_block():
    html = (
        '<script type="application/ld+json">{"@type":"JobPosting","title":"Dev","description":"x",'
        '"baseSalary":{"@type":"MonetaryAmount","minValue":100,"maxValue":120,"currency":"PLN",'
        '"unitText":"HOUR"}}</script>'
    )
    offer = PracujAdapter()._parse_job_posting(html, "https://example.com/job")
    assert offer.salary
    assert [(s.min, s.max, s.period) for s in offer.salary] == [(100, 120, "hour")]


def test_nofluffjobs_one_salary_per_contract():
    offer = _parse(NoFluffJobsAdapter(), "detail_pay")
    assert offer.salary
    assert [(s.min, s.max, s.contract, s.gross_net, s.period) for s in offer.salary] == [
        (19000, 27000, "b2b", "net", "month"),
        (19000, 27000, "uop", "gross", "month"),
    ]


def test_linkedin_keeps_only_the_ad():
    offer = _parse(LinkedInAdapter(), "detail_loginwall")
    assert offer.requirements == ["SQL basics", "English B2"]
    _assert_ad_text_only(offer)
    with pytest.raises(ValueError):
        LinkedInAdapter()._parse_job_posting("<body>Sign in</body>", "https://example.com/job")


async def test_slow_details_keep_what_was_fetched(monkeypatch):
    adapter = PracujAdapter()
    offer = _parse(adapter, "detail_pay")

    async def fetch(url: str) -> JobOffer:
        if url == "slow":
            await asyncio.sleep(5)
        return offer

    monkeypatch.setattr("job_scout.adapters.base.DETAIL_BUDGET_S", 0.05)
    monkeypatch.setattr(adapter, "fetch_detail", fetch)
    assert await adapter._fetch_details(["fast", "slow", "fast"], SearchQuery()) == [offer]
