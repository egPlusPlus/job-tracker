"""Fetch every posting from a company's public job board and normalize it.

Each fetcher returns a list of dicts with the same keys (see `job()`), or None when the
board could not be read. None matters: the scraper only marks jobs closed for boards it read.
"""
import datetime as dt
import html
import json
import re
import urllib.error
import urllib.request

UA = {"User-Agent": "job-hunt-tracker/0.1 (personal job search; hourly)"}


def http_get(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
            return json.load(r)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, ConnectionError):
        return None


def strip_html(s):
    s = html.unescape(s or "")
    s = re.sub(r"<(br|/p|/li|/h\d|/div)[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"[ \t\xa0]+", " ", re.sub(r"\n\s*\n+", "\n\n", s)).strip()


def iso(v):
    """ISO string from an ISO string or epoch milliseconds; None stays None."""
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return dt.datetime.fromtimestamp(v / 1000, dt.timezone.utc).isoformat(timespec="seconds")
    try:
        return dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    except ValueError:
        return None


def job(**kw):
    base = dict(job_id=None, title="", location="", url="", posted_at=None, updated_at=None, description="",
                pay_min=None, pay_max=None, pay_text="", deadline=None, workplace="")
    base.update(kw)
    base["job_id"] = str(base["job_id"])
    base["title"] = re.sub(r"\s+", " ", base["title"]).strip()
    return base


def greenhouse(slug, get=http_get):
    d = get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
    if not d or "jobs" not in d:
        return None
    out = []
    for j in d["jobs"]:
        loc = (j.get("location") or {}).get("name", "")
        offices = [o.get("name", "") for o in j.get("offices") or []]
        if offices and "," not in loc:  # some boards put only "Hybrid" in location; the cities are in offices
            loc = "; ".join([loc] + offices)
        out.append(job(job_id=j["id"], title=j.get("title", ""), location=loc, url=j.get("absolute_url", ""),
                       posted_at=iso(j.get("first_published") or j.get("updated_at")), updated_at=iso(j.get("updated_at")),
                       description=strip_html(j.get("content", "")), deadline=(j.get("application_deadline") or "")[:10] or None))
    return out


def ashby(slug, get=http_get):
    d = get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
    if not d or "jobs" not in d:
        return None
    out = []
    for j in d["jobs"]:
        if j.get("isListed") is False:
            continue
        locs = [j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        if j.get("isRemote"):
            locs.append("Remote")
        comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
        out.append(job(job_id=j["id"], title=j.get("title", ""), location="; ".join(l for l in locs if l), url=j.get("jobUrl", ""),
                       posted_at=iso(j.get("publishedAt")), updated_at=iso(j.get("publishedAt")),
                       description=j.get("descriptionPlain") or strip_html(j.get("descriptionHtml", "")),
                       pay_text=comp, workplace=(j.get("workplaceType") or "").lower()))
    return out


def lever(slug, get=http_get):
    d = get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if not isinstance(d, list):
        return None
    out = []
    for j in d:
        cat = j.get("categories") or {}
        sal = j.get("salaryRange") or {}
        pmin = pmax = None
        if sal.get("currency", "USD") == "USD" and "year" in (sal.get("interval") or "year"):
            pmin, pmax = sal.get("min"), sal.get("max")
        desc = "\n\n".join(filter(None, [j.get("openingPlain"), j.get("descriptionBodyPlain") or j.get("descriptionPlain"),
                                         "\n".join(l.get("text", "") + "\n" + strip_html(l.get("content", "")) for l in j.get("lists") or []),
                                         j.get("additionalPlain"), j.get("salaryDescriptionPlain")]))
        out.append(job(job_id=j["id"], title=j.get("text", ""), location=", ".join(cat.get("allLocations") or [cat.get("location", "")]),
                       url=j.get("hostedUrl", ""), posted_at=iso(j.get("createdAt")), updated_at=iso(j.get("createdAt")),
                       description=desc, pay_min=pmin, pay_max=pmax, workplace=(j.get("workplaceType") or "").lower()))
    return out


FETCHERS = {"greenhouse": greenhouse, "ashby": ashby, "lever": lever}
