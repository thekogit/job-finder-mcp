"""Keyword relevance and student-programme detection, tolerant of diacritics and Polish endings."""

import re
import unicodedata


def remove_diacritics(text: str) -> str:
    cleaned = text.replace("ł", "l").replace("Ł", "L")
    normalized = unicodedata.normalize("NFKD", cleaned)
    return "".join(c for c in normalized if not unicodedata.combining(c))


def _fold(text: str) -> str:
    return remove_diacritics(text.lower())


# Folded text. "staż" alone also means work experience, so it only counts in a title.
_STUDENT_TITLE = re.compile(
    r"\b(interns?|internships?|trainees?|traineeships?|graduates?|apprentices?|apprenticeships?"
    r"|praktyk|praktyki|praktykant\w*|praktykan\w*|staz|stazu|stazysta|stazystka|stazystow"
    r"|working student)\b"
)
_STUDENT_TEXT = re.compile(
    r"\b(internship program\w*|(this|paid|summer) internship|graduate (program\w*|scheme)"
    r"|trainee program\w*|traineeship|program\w* (stazow\w*|praktyk)|praktyki studenckie"
    r"|platny staz)\b"
)
_STUDENT_QUERIES = {
    "intern",
    "internship",
    "trainee",
    "traineeship",
    "graduate",
    "staz",
    "stazysta",
    "praktyki",
    "praktykant",
}
_ENDINGS = ("ami", "ach", "ego", "emu", "ych", "ymi", "ow", "om", "em", "ie", "ja", "ji", "a", "i", "y", "e", "u", "o")


def is_student_programme(title: str, text: str = "") -> bool:
    return bool(_STUDENT_TITLE.search(_fold(title)) or _STUDENT_TEXT.search(_fold(text)))


def _pattern(word: str) -> re.Pattern[str]:
    if len(word) <= 3:
        return re.compile(rf"(?<!\w){re.escape(word)}s?(?!\w)")
    stem = word
    ending = next((e for e in _ENDINGS if len(word) - len(e) >= 5 and word.endswith(e)), "")
    stem = word.removesuffix(ending)
    return re.compile(rf"(?<!\w){re.escape(stem)}\w{{0,4}}(?!\w)")


def _words(keywords: str) -> list[str]:
    return re.findall(r"\w+[+#]*", _fold(keywords))


def matches(keywords: str, title: str, text: str = "") -> bool:
    """True when every keyword word occurs; student words match any student programme."""
    haystack = _fold(f"{title}\n{text}")
    return all(
        is_student_programme(title, text)
        if word in _STUDENT_QUERIES
        else bool(_pattern(word).search(haystack))
        for word in _words(keywords)
    )


def title_score(keywords: str, title: str) -> int:
    """Number of keyword words found in a title or URL slug."""
    plain = _fold(re.sub(r"[-_/,.+]+", " ", title))
    return sum(
        bool(_STUDENT_TITLE.search(plain))
        if word in _STUDENT_QUERIES
        else bool(_pattern(word).search(plain))
        for word in _words(keywords)
    )
