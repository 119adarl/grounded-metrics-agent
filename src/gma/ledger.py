"""The fact ledger: the reason a number in an answer can be trusted.

Every value a tool computes is stored as a Fact with an id (f1, f2, ...). The model
is told to cite facts as [[f1]] instead of typing digits. Before an answer reaches
the user, `render` swaps each citation for the application's own formatting of the
stored value, and `violations` rejects any numeral the model typed itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

CITE_RE = re.compile(r"\[\[(f\d+)\]\]")
NUMBER_RE = re.compile(r"(?<![\w\-/.,:])\d[\d,]*(?:\.\d+)?%?")
NUMBER_WORDS = re.compile(
    r"\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|"
    r"thousand|million|dozen|half|double|twice|triple)\b", re.IGNORECASE)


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
        self.allowed_literals: set[str] = set()

    def add(self, label: str, value: float | int | None, unit: str) -> Fact:
        fact = Fact(f"f{len(self.facts) + 1}", label, value, unit)
        self.facts[fact.id] = fact
        return fact

    def allow(self, *literals: str) -> None:
        """Numerals the model may repeat verbatim: dates and numbers the user typed or passed to a tool."""
        for literal in literals:
            self.allowed_literals.update(NUMBER_RE.findall(str(literal)))
            self.allowed_literals.update(re.findall(r"\d+", str(literal)))

    def cited(self, text: str) -> list[str]:
        return CITE_RE.findall(text)

    def violations(self, text: str) -> list[str]:
        """Reasons this draft must not be shown. Empty list means it is grounded."""
        problems = []
        for fid in self.cited(text):
            if fid not in self.facts:
                problems.append(f"cites [[{fid}]], which does not exist")
        stripped = CITE_RE.sub(" ", text)
        for token in NUMBER_RE.findall(stripped):
            bare = token.rstrip("%")
            if bare in self.allowed_literals or bare.replace(",", "") in self.allowed_literals:
                continue
            problems.append(f"contains the number {token!r}, which did not come from a tool result")
        for word in NUMBER_WORDS.findall(stripped):
            problems.append(f"spells out the quantity {word!r}; cite a fact instead")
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
