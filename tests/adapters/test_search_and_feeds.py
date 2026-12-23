import json
from pathlib import Path

import httpx
import pytest
import respx

import job_scout.http
from job_scout.adapters.companies import parse_board
from job_scout.adapters.remote import parse_himalayas, parse_remoteok, parse_wwr
from job_scout.adapters.solidjobs import parse_feed
from job_scout.extract.ad import extract_salary
from job_scout.http import HttpClient, RobotsDisallowed, robots_allows
from job_scout.models import SearchQuery, SourceFetchStatus
from job_scout.normalize.employment import normalize_employment_types
from job_scout.normalize.location import open_to_poland
from job_scout.normalize.relevance import matches, title_score
from job_scout.normalize.salary import parse_salary, salary_from_text
from job_scout.registry import registry
from job_scout.store import JobStore

FIXTURES = Path("tests/fixtures")


def _json(name: str) -> object:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def web(monkeypatch):
    """A fresh unthrottled client over a mocked network where robots.txt allows everything."""
    monkeypatch.setattr(job_scout.http, "_shared_client", HttpClient(min_interval_seconds=0))
    with respx.mock(assert_all_called=False) as router:
        yield router


@pytest.mark.parametrize(
    "keywords, title, expected",
    [
        ("digitalizacja", "Specjalista ds. digitalizacji", True),
        ("analityk biznesowy", "Młodszy Analityk Biznesowego Wsparcia", True),
        ("ksiegowa", "Księgowy", True),
        ("ai automation", "AI & Automation Engineer", True),
        ("ai automation", "Maintenance Automation Engineer", False),
        ("trainee", "Staż w dziale finansów", True),
        ("trainee", "Praktykant / Praktykantka", True),
        ("trainee", "Internal Auditor", False),
        ("business analyst", "Business Developer", False),
    ],
)
def test_keyword_relevance(keywords, title, expected):
    assert matches(keywords, title) is expected


def test_student_flag_ignores_work_experience():
    offers = parse_board("greenhouse", "X", _json("companies/greenhouse.json"))
    senior = offers[0].model_copy(update={"title": "Analyst"})
    assert not matches("trainee", senior.title, "Wymagany minimum 3-letni staż pracy")
    assert matches("trainee", "Analyst", "Join our graduate programme")
    assert title_score("trainee", "junior-intern-warszawa") == 1


@pytest.mark.parametrize(
    "location, remote, expected",
    [
        ("Warsaw, Poland", False, True),
        ("Remote - Poland", False, True),
        ("Remote, EMEA", True, True),
        ("Anywhere in the World", True, True),
        ("Remote - US", True, False),
        ("Remote", True, False),
        ("Poznań, Poland", False, False),
    ],
)
def test_open_to_poland(location, remote, expected):
    assert open_to_poland(location, remote) is expected


@pytest.mark.parametrize("system", ["greenhouse", "lever", "ashby", "recruitee", "workable"])
def test_company_feeds(system):
    [offer] = parse_board(system, "Example", _json(f"companies/{system}.json"))
    assert offer.source == "companies" and offer.company == "Example" and offer.title
    assert offer.posted_at and "English B2" in offer.requirements
    assert offer.salary
    assert offer.salary[0].currency and offer.salary[0].period


def test_company_salary_fields_and_text():
    [ashby] = parse_board("ashby", "X", _json("companies/ashby.json"))
    [text] = parse_board("greenhouse", "X", _json("companies/greenhouse.json"))
    assert ashby.salary and text.salary
    assert (ashby.salary[0].min, ashby.salary[0].period) == (18000, "month")
    found = text.salary[0]
    assert (found.min, found.max, found.currency, found.period) == (20000, 25000, "PLN", "month")
    assert (found.gross_net, found.contract) == ("gross", "b2b")


def test_salary_from_text_skips_funding_and_counts():
    assert salary_from_text("We raised $10-20M and have 100 - 200 people") is None
    assert salary_from_text("You will close deals of $20K - $100K in annual value") is None
    [usd] = salary_from_text("Pay range: $120,000 - $150,000") or []
    assert (usd.min, usd.currency, usd.period) == (120000, "USD", "year")


def test_remote_feeds_drop_other_regions_and_attribute():
    rok = parse_remoteok(_json("remote/remoteok.json"))  # type: ignore[arg-type]
    wwr = parse_wwr((FIXTURES / "remote/wwr.rss").read_text(encoding="utf-8"))
    himalayas = parse_himalayas(_json("remote/himalayas.json"))  # type: ignore[arg-type]
    for offers, name in ((rok, "Remote OK"), (wwr, "We Work Remotely"), (himalayas, "Himalayas")):
        [offer] = offers
        assert f"Source: {name}, http" in offer.description
        assert offer.work_mode == ["remote"] and offer.posted_at
    assert rok[0].salary and rok[0].salary[0].period == "year"


def test_solidjobs_feed():
    offers = parse_feed(_json("solidjobs/feed.json"))  # type: ignore[arg-type]
    assert len(offers) == 30 and all(o.salary for o in offers)
    assert offers[0].requirements and offers[0].contract_types
    assert {o.salary[0].contract.value for o in offers if o.salary} >= {"b2b", "uop"}


def test_single_net_amount_is_parsed():
    [pay] = parse_salary("100,00 zł netto (+ VAT) / godz. | kontrakt B2B")[:1]  # type: ignore[index]
    assert (pay.min, pay.max, pay.period, pay.gross_net) == (100, 100, "hour", "net")


def test_contract_types_are_a_clean_list():
    assert normalize_employment_types(["CONTRACTOR", "FULL_TIME"]) == ["CONTRACTOR", "FULL_TIME"]
    assert normalize_employment_types("kontrakt B2B, umowa o pracę") == ["kontrakt B2B", "umowa o pracę"]
    assert normalize_employment_types(None) == []


def test_robots_rules():
    robots = (
        "User-agent: *\nDisallow: /*?keyword=\nDisallow: /jobs\nAllow: /jobs/api\n"
        "Disallow: /x$\nUser-agent: GPTBot\nDisallow: /\nUser-agent: *\nDisallow: /late\n"
    )
    allowed = {"/praca": True, "/praca?keyword=a": False, "/jobs/1": False, "/jobs/api?q=1": True}
    allowed |= {"/x": False, "/xy": True, "/late": False}
    assert {path: robots_allows(robots, path) for path in allowed} == allowed


async def test_robots_checked_on_redirects_and_unreadable_allows(web):
    web.get("https://a.test/robots.txt").respond(401)
    web.get("https://a.test/start").respond(302, headers={"Location": "https://b.test/private"})
    web.get("https://b.test/robots.txt").respond(200, text="User-agent: *\nDisallow: /private\n")
    target = web.get("https://b.test/private")
    with pytest.raises(RobotsDisallowed):
        await job_scout.http.get_http_client().get("https://a.test/start")
    assert not target.called


async def test_broken_connection_is_retried(web, monkeypatch):
    web.get("https://a.test/robots.txt").respond(404)
    web.get("https://a.test/page").mock(
        side_effect=[httpx.LocalProtocolError("closed"), httpx.Response(200)]
    )

    async def no_wait(seconds: float) -> None:
        return None

    monkeypatch.setattr("job_scout.http.asyncio.sleep", no_wait)
    resp = await job_scout.http.get_http_client().get("https://a.test/page", max_retries=1)
    assert resp.status_code == 200


async def test_linkedin_is_disabled_by_robots(web):
    web.get("https://www.linkedin.com/robots.txt").respond(200, text="User-agent: *\nDisallow: /\n")
    _, report = await registry.run_listing("linkedin", SearchQuery())
    assert report.status == SourceFetchStatus.DISABLED
    assert report.error and "robots.txt" in report.error
    assert "linkedin" not in [s.id for s in registry.list_sources() if s.enabled]


@pytest.mark.parametrize(
    "source, expected",
    [
        ("pracuj", "https://www.pracuj.pl/praca/ai%20automation;kw/warszawa;wp"),
        ("theprotocol", "https://theprotocol.it/filtry/warszawa;wp?kw=ai+automation"),
        ("justjoin", "https://justjoin.it/job-offers/warszawa?keyword=ai+automation"),
        ("rocketjobs", "https://rocketjobs.pl/oferty-pracy/warszawa?keyword=ai+automation"),
        ("nofluffjobs", "https://nofluffjobs.com/pl/warszawa?criteria=keyword%3Dai+automation"),
        ("olx", "https://www.olx.pl/praca/warszawa/q-ai-automation/"),
        ("pracapl", "https://www.praca.pl/s-ai-automation_m-warszawa.html"),
        ("aplikuj", "https://www.aplikuj.pl/praca/warszawa/strona-5"),
        ("bulldogjob", "https://bulldogjob.pl/companies/jobs/s/city,Warszawa/page,5"),
    ],
)
async def test_search_urls(web, source, expected):
    web.get(url__regex=r".*/robots\.txt$").respond(404)
    web.get(url__regex=r".*").respond(200, text="<html></html>")
    await registry.run_listing(source, SearchQuery(keywords="ai automation"))
    assert expected in [str(call.request.url) for call in web.calls]


async def test_likely_matches_are_fetched_first_and_the_rest_filtered(web, monkeypatch):
    web.get("https://www.aplikuj.pl/robots.txt").respond(404)
    links = "".join(f'<a href="/oferta/{n}/{slug}">x</a>' for n, slug in ((1, "driver"), (2, "sql-analyst")))
    web.get(url__regex=r"https://www\.aplikuj\.pl/praca/.*").respond(200, text=links)
    fetched: list[str] = []

    def detail(request: httpx.Request) -> httpx.Response:
        fetched.append(request.url.path)
        title = "SQL Analyst" if "sql" in request.url.path else "Driver"
        return httpx.Response(200, text=f"<h1>{title}</h1><p>Praca w Warszawie</p>")

    web.get(url__regex=r"https://www\.aplikuj\.pl/oferta/.*").mock(side_effect=detail)
    offers, _ = await registry.run_listing("aplikuj", SearchQuery(keywords="analyst"))
    assert fetched == ["/oferta/2/sql-analyst", "/oferta/1/driver"]
    assert [o.title for o in offers] == ["SQL Analyst"]


def test_offers_saved_before_salary_validation_still_load(tmp_path):
    [offer] = parse_feed({"jobs": [_json("solidjobs/feed.json")["jobs"][0]]})  # type: ignore[index]
    store = JobStore(tmp_path / "jobs.db")
    store.save_or_update_job(offer)
    with store._get_connection() as conn:
        conn.execute("UPDATE jobs SET data_json = json_set(data_json, '$.salary[0].min', 0)")
    stored = store.get_job_by_canonical_link(offer.link)
    assert stored is not None and stored.title == offer.title and stored.salary is None


def test_zero_minimum_keeps_the_maximum():
    page = '<script type="application/ld+json">{"@type": "JobPosting"}</script>'
    [pay] = extract_salary(page, {"baseSalary": {"currency": "PLN", "minValue": 0, "maxValue": 35.5}}) or []
    assert (pay.min, pay.max) == (None, 35.5)
