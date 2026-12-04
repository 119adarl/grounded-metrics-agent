"""The fact ledger: the reason a number in an answer can be trusted.

Every value a tool computes is stored as a Fact with an id (f1, f2, ...). The model
is told to cite facts as [[f1]] instead of typing digits. Before an answer reaches
the user, `render` swaps each citation for the application's own formatting of the
stored value, and `violations` rejects any numeral the model typed itself.

What the model may type is tracked by kind, so that one kind never vouches for
another: a date is accepted as a date, never as the bare numbers inside it; a pull
request number as "#482", never as a count; a name such as "p50_hours" as that whole
name. Only a standalone number the user typed may be repeated as a standalone number.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

CITE_RE = re.compile(r"\[\[(f\d+)\]\]")
_CITE = "\ue000"  # stands in for a valid citation while a draft is checked

NUMBER_WORDS = re.compile(
    r"\b(?:zero|(?<!no )(?<!the )(?<!this )(?<!that )(?<!which )(?<!each )(?<!every )(?<!any )(?<!another )"
    r"(?<!some )one(?! another)|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
    r"fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"hundreds?|thousands?|millions?|billions?|dozens?|couple|pair|several|few|handful|single|"
    r"(?<!first )(?<!second )half|halved|doubled?|twice|thrice|tripled?|quadrupled?|"
    r"(?:two|three|four|five|six|seven|eight|nine|ten|hundred|thousand)fold)\b", re.IGNORECASE)

_MONTHS = {name: i // 2 + 1 for i, name in enumerate(
    "January Jan February Feb March Mar April Apr May May June Jun July Jul August Aug "
    "September Sep October Oct November Nov December Dec".split())}
_MONTH = r"(?P<{0}>" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?"
_DAY = r"(?P<{0}>\d{{1,2}})(?:st|nd|rd|th)?"
_YEAR = r"(?P<{0}>\d{{4}})"
_END = r"(?![\w]|[.,]\d)"  # the numeral stops here: no glued letter, digit or decimal part

# Places where a numeral is not a quantity. Tried in this order at each position.
STRUCTURE_RE = re.compile("|".join([
    r"(?<![\w.-])(?P<iso>\d{4}-\d{2}-\d{2})(?![\w]|-\d|\.\d)",
    r"(?<![\w.-])(?P<isomonth>\d{4}-\d{2})(?![\w]|-\d|\.\d)",
    r"(?<![\w.:])(?P<time>\d{1,2}:\d{2}(?::\d{2})?)(?![\w:]|\.\d)",
    r"(?:(?<![\w#])#|\b(?:PR|[Pp]ull request) #?)(?P<ref>\d+)" + _END,
    r"\b" + _MONTH.format("m1") + " " + _DAY.format("d1") + r",? " + _YEAR.format("y1") + _END,
    # Without a year, "June 30" is a date only if a count cannot follow it ("In June 30 PRs were merged").
    r"\b" + _MONTH.format("m0") + " " + _DAY.format("d0") + _END + r"(?=\s*(?:[^\w\s]|$|(?:and|to|through|until|or)\b))",
    r"(?<![\w.,:/+-])" + _DAY.format("d2") + r" (?:of )?" + _MONTH.format("m2") + r"(?:,? " + _YEAR.format("y2") + _END + r")?(?!\w)",
    r"\b" + _MONTH.format("m3") + r",? " + _YEAR.format("y3") + _END,
    r"\b[QH][1-4](?:[ -](?:of )?" + _YEAR.format("y4") + _END + r")?(?!\w)",
    r"(?<![\w.,:/+-])" + _YEAR.format("y5") + r"[ -][QH][1-4]\b",
    r"\b(?:quarter|half) of " + _YEAR.format("y6") + _END,
]))
NUMERAL_RE = re.compile(r"\d+(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
MIXED_WORD_RE = re.compile(r"(?<!\w)(?=[^\W\d]*\d)(?=\d*[^\W\d])\w+(?!\w)")

_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63"), "-")
_TRANSLATE = {**_DASHES, 0x2044: "/", 0x2215: "/", 0x066B: ".", 0x066C: ",", 0x2030: "%", 0x066A: "%"}


def normalise(text: str) -> str:
    """Fold look-alikes to ASCII so the checks below see what a reader would see."""
    text = unicodedata.normalize("NFKC", text).translate(_TRANSLATE)
    out = []
    for ch in text:
        category = unicodedata.category(ch)
        if category in ("Cf", "Co"):  # zero-width and private-use characters
            continue
        out.append(str(unicodedata.digit(ch)) if category == "Nd" and not ch.isascii() else ch)
    return "".join(out)


def _canonical(numeral: str, sign: str = "", percent: bool = False) -> str:
    value = Decimal(numeral.replace(",", ""))
    return sign + format(value.normalize(), "f") + ("%" if percent else "")


def _blank(text: str, start: int, end: int) -> str:
    return text[:start] + " " * (end - start) + text[end:]


def _structures(text: str) -> tuple[list[tuple], str]:
    """Find dates, times and PR references. Returns them and the text with them blanked out."""
    found = []
    for m in STRUCTURE_RE.finditer(text):
        g = {k: v for k, v in m.groupdict().items() if v is not None}
        try:
            if "iso" in g:
                item = ("date", date.fromisoformat(g["iso"]))
            elif "isomonth" in g:
                first = date.fromisoformat(g["isomonth"] + "-01")
                item = ("month", (first.year, first.month))
            elif "time" in g:
                item = ("time", g["time"])
            elif "ref" in g:
                item = ("ref", int(g["ref"]))
            elif "m0" in g or "m1" in g or "m2" in g:
                month = _MONTHS[g.get("m0") or g.get("m1") or g["m2"]]
                day = int(g.get("d0") or g.get("d1") or g["d2"])
                year = g.get("y1") or g.get("y2")
                date(int(year or 2024), month, day)  # 2024 is a leap year, so any real day passes
                item = ("date", date(int(year), month, day)) if year else ("month_day", (month, day))
            else:
                year = next((v for k, v in g.items() if k[0] == "y"), None)
                item = ("year", int(year)) if year else None  # a bare Q2 or H1 needs no check
        except ValueError:
            continue  # not a real date: leave the digits in place to be checked as numbers
        if item:
            found.append((*item, m.group()))
        text = _blank(text, m.start(), m.end())
    return found, text


def _numerals(text: str) -> list[tuple[str, str | None]]:
    """Every remaining numeral as (what was typed, canonical form or None if glued to letters)."""
    found = []
    for m in NUMERAL_RE.finditer(text):
        before, after = text[:m.start()], text[m.end():]
        if (before[-1:].isalpha() or before[-1:] == "_" or after[:1].isalpha() or after[:1] == "_"):
            word = re.search(r"\w*$", before).group() + m.group() + re.match(r"\w*", after).group()
            found.append((word, None))
            continue
        sign = before[-1] if before[-1:] in ("-", "+") and not re.search(r"[\w)\]%]$", before[:-1]) else ""
        percent = re.match(r"\s?%", after)
        shown = sign + m.group() + ("%" if percent else "")
        found.append((shown, _canonical(m.group(), sign, bool(percent))))
    return found


@dataclass(frozen=True)
class Fact:
    id: str
    label: str
    value: float | int | None
    unit: str

    @property
    def text(self) -> str:
        return format_value(self.value, self.unit)


def format_value(value: float | int | None, unit: str) -> str:
    if value is None:
        return "no data"
    if unit == "count":
        return f"{int(round(value)):,}"
    if unit == "lines":
        return f"{int(round(value)):,} lines"
    if unit == "hours":
        return f"{value:,.1f} hours"
    if unit == "percent":
        return f"{value:.1f}%"
    return f"{value:,.2f}"


class Ledger:
    def __init__(self) -> None:
        self.facts: dict[str, Fact] = {}
        self.numbers: set[str] = set()              # standalone numbers the user typed
        self.dates: set[date] = set()               # the question, today, tool windows, PR open dates
        self.month_days: set[tuple[int, int]] = set()
        self.months: set[tuple[int, int]] = set()
        self.years: set[int] = set()
        self.times: set[str] = set()
        self.refs: set[int] = set()                 # pull request numbers
        self.names: set[str] = set()                # repositories, metrics, authors: whole names only
        self.quotes: set[str] = set()               # PR titles whose only numeral is their own PR number

    def add(self, label: str, value: float | int | None, unit: str) -> Fact:
        fact = Fact(f"f{len(self.facts) + 1}", label, value, unit)
        self.facts[fact.id] = fact
        return fact

    def _allow_date(self, day: date) -> None:
        self.dates.add(day)
        self.month_days.add((day.month, day.day))
        self.months.add((day.year, day.month))
        self.years.add(day.year)

    def allow(self, *texts: str) -> None:
        """Text the user typed. Each numeral in it may be repeated in the same role, and no other."""
        for text in texts:
            found, rest = _structures(normalise(str(text)))
            for kind, value, _ in found:
                if kind == "date":
                    self._allow_date(value)
                elif kind == "month":
                    self.months.add(value)
                    self.years.add(value[0])
                elif kind == "month_day":
                    self.month_days.add(value)
                elif kind == "year":
                    self.years.add(value)
                elif kind == "time":
                    self.times.add(value)
                elif kind == "ref":
                    self.refs.add(value)
            self.names.update(m.group() for m in MIXED_WORD_RE.finditer(rest))
            self.numbers.update(canon for _, canon in _numerals(rest) if canon is not None)

    def allow_dates(self, *values: str) -> None:
        """ISO dates (YYYY-MM-DD) or months (YYYY-MM) from the application. Accepted only as dates."""
        for value in values:
            try:
                if len(str(value)) == 7:
                    first = date.fromisoformat(f"{value}-01")
                    self.months.add((first.year, first.month))
                    self.years.add(first.year)
                else:
                    self._allow_date(date.fromisoformat(str(value)))
            except (TypeError, ValueError):
                continue

    def allow_names(self, *names: str | None) -> None:
        """Names that may contain digits (acme/web2, p50_hours). A name made only of digits is not a name."""
        for name in names:
            name = normalise(str(name or "")).strip()
            if any(ch.isdigit() for ch in name) and any(ch.isalpha() for ch in name):
                self.names.add(name)

    def allow_pull_request(self, number: int, title: str = "") -> None:
        """A PR may be referred to as #number. Its title may be quoted only if it carries no other numeral."""
        self.refs.add(int(number))
        title = normalise(title).strip()
        digits = re.findall(r"\d+", title)
        if digits and all(d == str(number) for d in digits):
            self.quotes.add(title)

    def cited(self, text: str) -> list[str]:
        return CITE_RE.findall(text)

    def _known(self, kind: str, value) -> bool:
        return value in {"date": self.dates, "month": self.months, "month_day": self.month_days,
                         "year": self.years, "time": self.times, "ref": self.refs}[kind]

    def violations(self, text: str) -> list[str]:
        """Reasons this draft must not be shown. Empty list means it is grounded."""
        problems = []
        text = normalise(text)
        for fid in self.cited(text):
            if fid not in self.facts:
                problems.append(f"cites [[{fid}]], which does not exist")
        marked = CITE_RE.sub(_CITE, text)
        if "[[" in marked or "]]" in marked:
            problems.append("contains a malformed citation; write exactly [[f1]]")
        if re.search(rf"[^\W_]{_CITE}|[+\-]{_CITE}|\d[.,]{_CITE}|{_CITE}(?:[^\W_]|\s?%|[.,]\d|{_CITE})", marked):
            problems.append("has a sign, digit, letter, percent sign or another citation touching a citation; "
                            "the application adds the sign and the unit itself")
        stripped = marked.replace(_CITE, " ")
        if any(not ch.isascii() and unicodedata.numeric(ch, None) is not None for ch in stripped):
            problems.append("contains a numeral in a non-ASCII script; cite a fact instead")

        for quote in sorted(self.quotes, key=len, reverse=True):
            stripped = stripped.replace(quote, " " * len(quote))
        found, stripped = _structures(stripped)
        for kind, value, shown in found:
            if not self._known(kind, value):
                what = "pull request reference" if kind == "ref" else "date or time"
                problems.append(f"contains the {what} {shown!r}, which is not in the question or a tool result")
        for name in sorted(self.names, key=len, reverse=True):
            stripped = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " " * len(name), stripped)

        for shown, canon in _numerals(stripped):
            if canon in self.numbers:
                continue
            reason = f"contains the number {shown!r}, which did not come from a tool result"
            if canon is not None and canon.isdigit() and int(canon) in self.years:
                reason += "; write a year only next to its month or quarter, such as 'June 2026', or in a full date"
            elif canon is not None and canon.isdigit() and int(canon) in self.refs:
                reason += "; write a pull request as #number"
            problems.append(reason)
        for m in NUMBER_WORDS.finditer(stripped):
            problems.append(f"spells out the quantity {m.group()!r}; cite a fact instead")
        return problems

    def render(self, text: str) -> str:
        return CITE_RE.sub(lambda m: self.facts[m.group(1)].text, text)

    def fallback(self) -> str:
        """Deterministic answer used when the model cannot produce a grounded one."""
        if not self.facts:
            return "I could not produce a verified answer to that question."
        lines = ["I could not produce a verified summary, so here are the computed figures:"]
        lines += [f"- {f.label}: {f.text}" for f in self.facts.values()]
        return "\n".join(lines)
