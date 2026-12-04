"""Pay parsing and the fit score shown on every job, with the reasons behind it."""
import datetime as dt
import re

from . import config
from .filters import is_senior, region

MONEY = r"\$\s?(\d{2,3}(?:,\d{3})+(?:\.\d+)?|\d{2,3}(?:\.\d+)?\s?[kK])"
RANGE = re.compile(MONEY + r"\s*(?:USD)?\s*(?:-|–|—|to)\s*(?:USD\s*)?" + MONEY)


def _amount(s):
    s = s.replace(",", "").replace(" ", "")
    return int(float(s[:-1]) * 1000) if s[-1] in "kK" else int(float(s))


def parse_pay(text):
    """(min, max) yearly USD from text like '$150,000 - $190,000' or '$100K – $130K'; hourly or tiny numbers ignored."""
    lows, highs = [], []
    for a, b in RANGE.findall(text or ""):
        lo, hi = _amount(a), _amount(b)
        if 30_000 <= lo <= hi <= 2_000_000:
            lows.append(lo)
            highs.append(hi)
    return (min(lows), max(highs)) if lows else (None, None)


def fill_pay(j):
    if j.get("pay_max") is None:
        lo, hi = parse_pay(j.get("pay_text") or "")
        if hi is None:
            lo, hi = parse_pay(j.get("description") or "")
        j["pay_min"], j["pay_max"] = lo, hi
    return j


P = config.PREFS
ROLE_POINTS = [(r["pattern"], r["points"], r["label"]) for r in P["roles"]]  # first match wins
STRENGTHS = P.get("strengths", {})  # +2 each in the description, up to +10
GAPS = P.get("gaps", {})            # -2 each


def score(j, now_iso=None):
    """Returns (score 0-100, reasons list, gaps list). Pure function of the job dict."""
    title, loc, desc = j["title"], j.get("location") or "", j.get("description") or ""
    reasons, pts = [], 0
    for pat, p, label in ROLE_POINTS:
        if re.search(pat, title, re.I):
            pts += p
            reasons.append(label)
            break
    label, p = region(loc)
    pts += p
    reasons.append(label)
    if is_senior(title):
        reasons.append("senior title")
    elif re.search(r"\b(ii|iii|2|3|mid)\b", title, re.I):
        pts += 15
        reasons.append("mid-level title")
    elif re.search(r"\b(i|1|junior|jr|associate|entry)\b", title, re.I):
        pts += 3
        reasons.append("junior title")
    else:
        pts += 10
    hi = j.get("pay_max")
    if hi is None:
        pts += 5
        reasons.append("no pay listed")
    elif hi >= config.PAY_FLOOR:
        pts += 20
        reasons.append(f"pay up to ${hi // 1000}k")
    else:
        pts -= 30
        reasons.append(f"below ${config.PAY_FLOOR // 1000}k floor (max ${hi // 1000}k)")
    posted = j.get("posted_at")
    if posted:
        age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(posted)).days
        if age <= 7:
            pts += 5
            reasons.append("posted this week")
        elif age > 60:
            pts -= 5
            reasons.append(f"posted {age}d ago")
    gaps = [k for k, pat in GAPS.items() if re.search(pat, desc, re.I)]
    strengths = [k for k, pat in STRENGTHS.items() if re.search(pat, desc, re.I)]
    pts += min(10, 2 * len(strengths)) - 2 * len(gaps)
    if strengths:
        reasons.append("uses " + ", ".join(strengths))
    if gaps:
        reasons.append("asks for " + ", ".join(gaps))
    return max(0, min(100, pts)), reasons, gaps
