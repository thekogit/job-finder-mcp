"""Ad text and salary taken from a job page, shared by the HTML adapters."""

from typing import Any, Literal, NamedTuple

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from job_scout.models import SalaryContract, SalaryGrossNet, SalaryPeriod, SalaryRange
from job_scout.normalize.requirements import normalize_requirements
from job_scout.normalize.salary import parse_single_salary_clause
from job_scout.normalize.text import html_to_plain_text, truncate_description

_NOISE_TAGS = "script, style, noscript, svg, template, nav, footer, dialog"
_NOISE_BLOCKS = (
    '[role="dialog"]',
    '[aria-modal="true"]',
    '[id*="cookie" i]',
    '[class*="cookie" i]',
    '[id*="consent" i]',
    '[class*="consent" i]',
)
# Ad body of pracuj.pl and theprotocol.it, in page order.
_SECTIONS = (
    "about-project",
    "technologies",
    "responsibilities",
    "requirements",
    "offered",
    "benefits",
)
_LINKEDIN_AD = ".show-more-less-html__markup, .description__text"
# One block per contract type: pracuj.pl, theprotocol.it, nofluffjobs.com.
_SALARY_BLOCKS = (
    '[data-test="section-salaryPerContractType"]',
    '[data-test="section-contracts"] [data-test="section-contract"]',
    "common-posting-salaries-list > div",
)


class AdContent(NamedTuple):
    description: str
    truncated: bool
    requirements: list[str]
    nice_to_have: list[str]
    confidence: Literal["structured", "section", "not_found"]


def _clean_tree(html_content: str) -> HTMLParser:
    tree = HTMLParser(html_content)
    for node in tree.css(_NOISE_TAGS):
        node.decompose()
    for selector in _NOISE_BLOCKS:
        # One node at a time: a match list may hold children of an already removed node.
        while (noise := tree.css_first(f"body {selector}")) is not None:
            noise.decompose()
    return tree


def contract_types(value: Any) -> list[str]:
    """JSON-LD employmentType as a clean list; boards send a string, a comma list or an array."""
    items = value if isinstance(value, list) else str(value or "").split(",")
    return [text for item in items if (text := str(item).strip())]


def page_text(html_content: str) -> str:
    """Visible page text without scripts, styles, navigation and cookie or login dialogs."""
    root = _clean_tree(html_content).body
    return root.text(separator="\n") if root else ""


def _items(tree: HTMLParser, name: str) -> list[str]:
    nodes = tree.css(f'[data-test="section-{name}"] li')
    return list(dict.fromkeys(text for n in nodes if (text := n.text(strip=True))))


def ad_content(html_content: str, jp: dict[str, Any], linkedin: bool = False) -> AdContent:
    tree = _clean_tree(html_content)
    raw_desc = str(jp.get("description") or "")

    if linkedin:
        # LinkedIn surrounds the ad with login and cookie text, so never fall back to the page.
        node = tree.css_first(_LINKEDIN_AD)
        raw_desc = raw_desc or (node.html or "" if node else "")
        if not raw_desc:
            raise ValueError("LinkedIn returned a login or consent page instead of the ad")
        reqs, nice, confidence = normalize_requirements(html_or_text=html_to_plain_text(raw_desc))
    else:
        if not raw_desc:
            blocks = [
                node.text(separator="\n", strip=True)
                for name in _SECTIONS
                for node in tree.css(f'[data-test="section-{name}"]')
            ]
            raw_desc = "\n".join(dict.fromkeys(blocks))
        text = tree.body.text(separator="\n") if tree.body else ""
        raw_desc = raw_desc or text
        expected = _items(tree, "requirements-expected")
        optional = _items(tree, "requirements-optional")
        expected = expected or [i for i in _items(tree, "requirements") if i not in optional]
        reqs, nice, confidence = normalize_requirements(
            structured_reqs=expected, structured_nice=optional, html_or_text=text
        )

    description, truncated = truncate_description(html_to_plain_text(raw_desc))
    return AdContent(description, truncated, reqs, nice, confidence)


def _page_salary(tree: HTMLParser) -> list[SalaryRange]:
    found: dict[tuple[object, ...], SalaryRange] = {}
    for selector in _SALARY_BLOCKS:
        for block in tree.css(selector):
            amount, terms = block.css_first("h4"), block.css_first("span")
            nodes = [amount, terms] if block.css_matches("h4") and amount and terms else [block]
            raw = " ".join(" ".join(n.text(separator=" ") for n in nodes).split())
            item = parse_single_salary_clause(raw)
            if item:
                key = (item.min, item.max, item.period, item.gross_net, item.contract)
                found.setdefault(key, item)
    return list(found.values())


def _jsonld_salary(base: Any) -> SalaryRange | None:
    if not isinstance(base, dict):
        return None
    value = base.get("value")
    # schema.org nests min/max in "value"; pracuj.pl and theprotocol.it put them in baseSalary.
    source = value if isinstance(value, dict) else base
    single = source.get("value")
    low, high = source.get("minValue"), source.get("maxValue")
    if low is None and high is None:
        low = high = single
    if not isinstance(low, int | float) and not isinstance(high, int | float):
        return None
    currency = str(base.get("currency") or "PLN")
    unit = str(source.get("unitText") or base.get("unitText") or "MONTH").upper()
    period = next((p for p in SalaryPeriod if p.value.upper() in unit), SalaryPeriod.MONTH)
    return SalaryRange(
        min=low,
        max=high,
        currency=currency,
        period=period,
        gross_net=SalaryGrossNet.UNKNOWN,
        contract=SalaryContract.UNKNOWN,
        raw=f"{low} - {high} {currency} / {unit}",
    )


def extract_salary(html_content: str, jp: dict[str, Any]) -> list[SalaryRange] | None:
    """Per-contract salaries shown on the page, else the JSON-LD range."""
    found = _page_salary(HTMLParser(html_content))
    if found:
        return found
    single = _jsonld_salary(jp.get("baseSalary"))
    return [single] if single else None
