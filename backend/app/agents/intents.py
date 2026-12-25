"""Intent detection + field extraction for the deterministic mock agent."""

from __future__ import annotations

import re

INTENTS = (
    "greeting",
    "pricing",
    "book_meeting",
    "qualification",
    "handoff",
    "faq",
    "goodbye",
    "unknown",
)


_HANDOFF = re.compile(
    r"\b(human agent|human specialist|real human|real person|handoff|representative|"
    r"(speak|talk|chat|connect me) (to|with) (a |an |some |the |your )?(real |live |human )?"
    r"(human|agent|person|someone|somebody|advisor|consultant|specialist|salesperson)|"
    r"parler (a|à|avec) (un |une |quelqu)[\w'’ ]*(humain|conseiller|agent|personne|commercial|un)?)\b",
    re.I,
)


def detect_intent(message: str) -> str:
    """Return the main intent. A greeting never hides the request that follows it."""
    text = message.lower().strip()
    if not text:
        return "unknown"
    if _HANDOFF.search(text):
        return "handoff"
    if re.search(r"\b(price|pricing|cost|how much|tarif|prix)\b", text) and not re.search(
        r"\bbudget\b", text
    ):
        return "pricing"
    if re.search(r"\b(book|meeting|call|schedule|calendar|rdv|rendez-vous)\b", text):
        return "book_meeting"
    if re.search(r"\b(bye|goodbye|thanks|thank you|merci|au revoir)\b", text):
        return "goodbye"
    if re.search(
        r"\b(leads?|automat\w*|crm|integrat\w*|budget|timeline|prospects?|pme|personnes?|"
        r"company|entreprise)\b",
        text,
    ):
        return "qualification"
    if re.search(r"\b(hi|hello|hey|bonjour|salut)\b", text):
        return "greeting"
    if re.search(r"\b(what|how|who|when|where|why|help|service|quoi|comment)\b", text):
        return "faq"
    return "unknown"


_NUMBER = r"\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_AMOUNT = re.compile(
    rf"[$€£]\s*(?P<a>{_NUMBER})\s*(?P<ak>k\b)?"
    rf"|(?P<b>{_NUMBER})\s*(?P<bk>k)?\s*(?:[$€£]|(?:euros?|eur|dollars?|usd)\b)"
    rf"|(?P<c>{_NUMBER})\s*k\b",
    re.I,
)
_BUDGET_NUMBER = re.compile(rf"\bbudget\b[^\d\n]{{0,25}}(?P<n>{_NUMBER})", re.I)


def _to_amount(raw: str) -> float:
    text = re.sub(r"[ \u00a0\u202f]", "", raw)
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", text):  # 5,000 / 5.000 / 12.500.000
        return float(re.sub(r"[.,]", "", text))
    decimals = re.search(r"[.,](\d{1,2})$", text)
    if decimals:
        return float(f"{re.sub(r'[.,]', '', text[: decimals.start()])}.{decimals.group(1)}")
    return float(re.sub(r"[.,]", "", text))


def parse_money(text: str, *, bare_numbers: bool = False) -> tuple[float | None, float | None]:
    """Extract an approximate budget as ``(min, max)`` from free text.

    Only amounts written as money count: "about 5 people" is not a budget.
    ``bare_numbers`` accepts a plain number, for an answer to the budget question.
    """
    amounts: list[float] = []
    for match in _AMOUNT.finditer(text):
        raw = match.group("a") or match.group("b") or match.group("c")
        thousands = bool(match.group("ak") or match.group("bk") or match.group("c"))
        amounts.append(_to_amount(raw) * (1000 if thousands else 1))
    if not amounts:
        plain = _BUDGET_NUMBER.search(text)
        if plain:
            amounts.append(_to_amount(plain.group("n")))
        elif bare_numbers:
            numbers = [_to_amount(m.group(0)) for m in re.finditer(_NUMBER, text)]
            amounts.extend(n for n in numbers if n >= 100)
    if not amounts:
        return None, None
    if len(amounts) > 1:
        return min(amounts), max(amounts)
    # A single figure is an approximate maximum, with a soft minimum
    return round(amounts[0] * 0.8, 2), amounts[0]


def parse_timeline(text: str) -> str | None:
    """Map free text to one of the timelines used by the scoring rules."""
    lower = text.lower()
    if re.search(r"\bimm[ée]diat|\basap\b|right away|as soon as possible|d[èe]s que possible", lower):
        return "Immediately"
    if re.search(r"(more than|over|after|plus de) (3|three|trois) (months?|mois)", lower):
        return "More than 3 months"
    if re.search(
        r"next month|within (a |1 |one )month|(sous|dans) un mois|\b30 (days|jours)\b"
        r"|(sous|within) 30\b",
        lower,
    ):
        return "Within 30 days"
    if re.search(r"(3|three) months|(3|trois) mois|within 3\b|next quarter", lower):
        return "Within 3 months"
    return None


def _parse_company_size(text: str) -> str | None:
    m = re.search(
        r"\b(\d{1,4})\s*[-–]?\s*(?:person|people|employees?|personnes?|collaborateurs?)\b",
        text,
        re.I,
    )
    if not m:
        m = re.search(r"\b(?:pme|company|entreprise)\s*(?:de|of)?\s*(\d{1,4})\b", text, re.I)
    if not m:
        return None
    n = int(m.group(1))
    if n <= 10:
        return "1–10"
    if n <= 50:
        return "11–50"
    if n <= 200:
        return "51–200"
    if n <= 500:
        return "201–500"
    return "500+"


def extract_fields(message: str) -> dict:
    text = message.lower()
    out: dict = {}

    email = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", message)
    if email:
        out["email"] = email.group(0)
    phone = re.search(r"\+?\d[\d\s().-]{7,}\d", message)
    if phone:
        out["phone"] = phone.group(0)

    timeline = parse_timeline(message)
    if timeline:
        out["timeline"] = timeline

    bmin, bmax = parse_money(message)
    if bmax is not None:
        out["budget_min"] = bmin
        out["budget_max"] = bmax
        out["estimated_value"] = bmax

    size = _parse_company_size(message)
    if size:
        out["company_size"] = size

    if re.search(r"ai lead|lead automation|automatiser?\s+(nos\s+)?prospects|ai automation", text):
        out["service_interest"] = "AI Automation"
    elif re.search(r"\bcrm\b", text):
        out["service_interest"] = "CRM Automation"

    if len(message.strip()) > 40 and "need_description" not in out:
        out["need_description"] = message.strip()[:2000]

    return out
