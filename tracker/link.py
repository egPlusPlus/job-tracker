"""Add a job from its link: read the posting, fill in company, title, location, pay and dates, and track it.

Usage: python3 -m tracker.link URL [--status applied|shortlisted|...]

Reads Greenhouse, Ashby, Lever, Workday and amazon.jobs postings through their public APIs, and other career pages through the
schema.org JobPosting data most of them embed. LinkedIn is never read. If the job is already in the database (from the
hourly check), that row is used; if an email-only application for the same role exists, it is merged into this one,
keeping its status history.
"""
import datetime as dt
import hashlib
import ipaddress
import json
import re
import socket
import sys
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlparse

from . import boards, db, scrape
from .boards import UA, iso, job, strip_html
from .scrape import words

MAX_BYTES = 3_000_000


def _open(url, accept):
    req = urllib.request.Request(url, headers=dict(UA, Accept=accept))
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read(MAX_BYTES).decode("utf-8", "replace")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ConnectionError, ValueError):
        return None


def http_json(url):
    text = _open(url, "application/json")
    try:
        return json.loads(text) if text else None
    except json.JSONDecodeError:
        return None


def http_text(url):
    return _open(url, "text/html,application/xhtml+xml")


def check_url(url, resolve=socket.getaddrinfo):
    """Only public http(s) addresses: the page runs on this Mac, so never let a link point it at the local network."""
    u = urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("That doesn't look like a web link (it should start with https://).")
    host = u.hostname.lower()
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        raise ValueError("LinkedIn links can't be read. Open the job on the company's site and paste that link instead.")
    try:
        addrs = {a[4][0] for a in resolve(host, None)}
    except OSError:
        raise ValueError(f"Couldn't find {host}. Check the link.")
    for a in addrs:
        ip = ipaddress.ip_address(a.split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("Links to this computer or the local network aren't allowed.")
    return url.strip()


# --- which board a link belongs to -------------------------------------------------------------

def parse_link(url, conn=None):
    """{ats, board, job_id, ...} for a posting link. ats is greenhouse, ashby, lever, workday or web."""
    u = urlparse(url)
    host, path, q = u.netloc.lower(), u.path, parse_qs(u.query)
    m = re.search(r"greenhouse\.io/(?:embed/job_app\?for=)?([\w.-]+)/jobs/(\d+)", host + path + ("?" + u.query if u.query else ""))
    if m:
        return {"ats": "greenhouse", "board": m.group(1), "job_id": m.group(2)}
    if "for" in q and "token" in q and "greenhouse" in host:  # embed/job_app?for=slug&token=id
        return {"ats": "greenhouse", "board": q["for"][0], "job_id": q["token"][0]}
    if "gh_jid" in q:  # a company's own careers page that wraps a Greenhouse posting
        jid = q["gh_jid"][0]
        board = (q.get("board") or q.get("for") or [None])[0]
        if not board and conn is not None:
            r = conn.execute("SELECT board FROM jobs WHERE ats='greenhouse' AND job_id=?", (jid,)).fetchone()
            board = r and r["board"]
        if board:
            return {"ats": "greenhouse", "board": board, "job_id": jid}
    m = re.match(r"/([\w.-]+)/([0-9a-f-]{36}|[\w-]+?)(?:/application|/apply)?/?$", path)
    if host == "jobs.ashbyhq.com" and m:
        return {"ats": "ashby", "board": m.group(1), "job_id": m.group(2)}
    if host in ("jobs.lever.co", "jobs.eu.lever.co") and m:
        return {"ats": "lever", "board": m.group(1), "job_id": m.group(2)}
    m = re.match(r"/(?:[a-z]{2}(?:-[a-z]{2})?/)?jobs/(\d+)", path)
    if host in ("amazon.jobs", "www.amazon.jobs") and m:
        return {"ats": "amazon", "board": "amazon", "job_id": m.group(1)}
    m = re.match(r"([\w-]+)\.(wd\d+)\.myworkdayjobs\.com$", host)
    p = re.match(r"(?:/[a-z]{2}-[A-Z]{2})?/([\w-]+)(/job/.+?)/?$", path)
    if m and p:
        req = re.search(r"_([A-Z]*-?\d[\w-]*)$", p.group(2))
        return {"ats": "workday", "board": m.group(1), "job_id": req.group(1) if req else p.group(2),
                "api": f"https://{host}/wday/cxs/{m.group(1)}/{p.group(1)}{p.group(2)}"}
    return {"ats": "web", "board": host.removeprefix("www."), "job_id": hashlib.sha1(url.encode()).hexdigest()[:16]}


# --- reading one posting --------------------------------------------------------------------------

def _greenhouse(info, get, get_text):
    d = get(f"https://boards-api.greenhouse.io/v1/boards/{info['board']}/jobs/{info['job_id']}?pay_transparency=true")
    if not d or "title" not in d:
        return None, None
    j = boards.greenhouse(info["board"], get=lambda _: {"jobs": [d]})[0]
    for r in d.get("pay_input_ranges") or []:
        if r.get("currency_type", "USD") == "USD" and r.get("max_cents"):
            j["pay_min"], j["pay_max"] = r["min_cents"] // 100, r["max_cents"] // 100
            break
    return j, d.get("company_name")


def _ashby(info, get, get_text):
    found = [j for j in boards.ashby(info["board"], get=get) or [] if j["job_id"] == info["job_id"]]
    page = get_text(f"https://jobs.ashbyhq.com/{info['board']}/{info['job_id']}")
    ld = json_ld(page)
    if found:
        return found[0], ((ld or {}).get("hiringOrganization") or {}).get("name")
    return from_json_ld(ld, info)


def _lever(info, get, get_text):
    d = get(f"https://api.lever.co/v0/postings/{info['board']}/{info['job_id']}")
    if not d or "text" not in d:
        return None, None
    j = boards.lever(info["board"], get=lambda _: [d])[0]
    page = get_text(j["url"] or f"https://jobs.lever.co/{info['board']}/{info['job_id']}") or ""
    t = re.search(r"<title>([^<]+?) - ", page)
    return j, t and t.group(1).strip()


def _workday(info, get, get_text):
    d = get(info["api"])
    i = (d or {}).get("jobPostingInfo")
    if not i:
        return None, None
    locs = [i.get("location") or ""] + list(i.get("additionalLocations") or [])
    if "remote" in (i.get("remoteType") or "").lower():
        locs.append("Remote")
    j = job(job_id=i.get("jobReqId") or info["job_id"], title=i.get("title", ""), location="; ".join(l for l in locs if l),
            url=i.get("externalUrl") or "", posted_at=iso(i.get("startDate")), description=strip_html(i.get("jobDescription", "")),
            deadline=(i.get("endDate") or "")[:10] or None, workplace=(i.get("remoteType") or "").lower())
    return j, None  # Workday's organization name is a legal entity ("... SpA"); the tenant name reads better


def _amazon(info, get, get_text):
    d = get(f"https://www.amazon.jobs/en/search.json?base_query={info['job_id']}&result_limit=10") or {}
    found = [j for j in d.get("jobs") or [] if str(j.get("id_icims")) == info["job_id"]]
    if not found:
        return None, None
    a = found[0]
    page = get_text(f"https://www.amazon.jobs{a['job_path']}") or ""
    ranges = [(float(lo.replace(",", "")), float(hi.replace(",", ""))) for lo, hi in
              re.findall(r"([\d,]{5,}(?:\.\d+)?) - ([\d,]{5,}(?:\.\d+)?) USD annually", page)]
    try:
        posted = dt.datetime.strptime(a.get("posted_date", ""), "%B %d, %Y").replace(tzinfo=dt.timezone.utc).isoformat(timespec="seconds")
    except ValueError:
        posted = None
    desc = "\n\n".join(strip_html(a.get(k) or "") for k in ("description", "basic_qualifications", "preferred_qualifications"))
    j = job(job_id=info["job_id"], title=a.get("title", ""), location=a.get("normalized_location") or a.get("location", ""),
            url=f"https://www.amazon.jobs{a['job_path']}", posted_at=posted, description=desc,
            pay_min=int(min(r[0] for r in ranges)) if ranges else None, pay_max=int(max(r[1] for r in ranges)) if ranges else None)
    return j, None  # named from the board: "amazon"


def json_ld(page):
    """The schema.org JobPosting embedded in a career page, if any."""
    for block in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page or "", re.S | re.I):
        try:
            data = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        for d in (data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []):
            if isinstance(d, dict) and d.get("@type") in ("JobPosting", ["JobPosting"]):
                return d
    return None


def _as_list(x):
    return x if isinstance(x, list) else [x] if x else []


def from_json_ld(d, info):
    if not d:
        return None, None
    locs = []
    for loc in _as_list(d.get("jobLocation")):
        a = (loc or {}).get("address") or {}
        a = a if isinstance(a, dict) else {"addressLocality": str(a)}
        locs.append(", ".join(x for x in (a.get("addressLocality"), a.get("addressRegion")) if x) or a.get("addressCountry", ""))
    if d.get("jobLocationType") == "TELECOMMUTE":
        locs.append("Remote")
    pay_min = pay_max = None
    sal = d.get("baseSalary") or {}
    v = sal.get("value") if isinstance(sal, dict) else None
    if isinstance(v, dict) and (sal.get("currency") or "USD") == "USD" and (v.get("unitText") or "YEAR").upper() == "YEAR":
        pay_min, pay_max = v.get("minValue") or v.get("value"), v.get("maxValue") or v.get("value")
        pay_min, pay_max = (int(float(pay_min)) if pay_min else None), (int(float(pay_max)) if pay_max else None)
    ident = d.get("identifier")
    jid = (ident.get("value") if isinstance(ident, dict) else ident) or info["job_id"]
    j = job(job_id=jid, title=d.get("title", ""), location="; ".join(l for l in locs if l), url=d.get("url") or info.get("url", ""),
            posted_at=iso(d.get("datePosted")), description=strip_html(d.get("description", "")), pay_min=pay_min, pay_max=pay_max,
            deadline=(str(d.get("validThrough") or ""))[:10] or None)
    org = d.get("hiringOrganization")
    return j, (org.get("name") if isinstance(org, dict) else org)


def _web(info, get, get_text):
    page = get_text(info["url"])
    j, company = from_json_ld(json_ld(page), info)
    if j:
        return j, company
    if not page:
        return None, None
    meta = lambda prop: re.search(rf'<meta[^>]+property=["\']og:{prop}["\'][^>]+content=["\']([^"\']+)', page)  # noqa: E731
    title = meta("title") or re.search(r"<title>([^<]+)</title>", page, re.I)
    site = meta("site_name")
    if not title:
        return None, None
    name = site and re.sub(r"(?i)\s*(careers?|jobs)\s*$|\.(jobs|com|io|co|ai)$", "", strip_html(site.group(1))).strip()
    return job(job_id=info["job_id"], title=strip_html(title.group(1))[:200], url=info["url"]), name


READERS = {"amazon": _amazon, "greenhouse": _greenhouse, "ashby": _ashby, "lever": _lever, "workday": _workday, "web": _web}


# --- saving --------------------------------------------------------------------------------------

def pretty(slug):
    s = re.sub(r"[-_]+", " ", slug.split(".")[0])
    return s if any(c.isupper() for c in s) else s.title()


def company_for(conn, info, hint):
    """Prefer the spelling the tracker already uses, so the company page and counts line up."""
    r = conn.execute("SELECT company, tier FROM jobs WHERE ats=? AND lower(board)=lower(?) LIMIT 1", (info["ats"], info["board"])).fetchone()
    if r:
        return r["company"], r["tier"]
    for w in scrape.watchlist():
        if w["ats"] == info["ats"] and w["board_slug"].lower() == info["board"].lower():
            return w["company"], w["tier"]
    name = (hint or "").strip() or pretty(info["board"])
    r = conn.execute("SELECT company, tier FROM jobs WHERE lower(company)=lower(?) LIMIT 1", (name,)).fetchone()
    return (r["company"], r["tier"]) if r else (name, None)


def merge_tracked(conn, job_id, company, title):
    """Fold an email-only application for this role into the job row, keeping its status history. Returns True if merged."""
    rows = conn.execute("SELECT * FROM jobs WHERE ats='tracked' AND lower(company)=lower(?) AND status!='new'", (company,)).fetchall()
    want = words(title)
    sim = lambda r: len(want & words(r["title"])) / max(1, len(want | words(r["title"])))  # noqa: E731
    best = max(rows, key=sim, default=None)
    if not best or sim(best) < 0.6:
        unknown = [r for r in rows if r["title"] == "(role unknown)"]
        best = unknown[0] if len(unknown) == 1 else None
    if not best:
        return False
    cur = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()["status"]
    if cur in ("new", "shortlisted"):
        conn.execute("UPDATE jobs SET status=?, status_at=?, next_action=?, next_deadline=?, gmail_thread=COALESCE(gmail_thread, ?), "
                     "notes=COALESCE(NULLIF(notes,''), ?) WHERE id=?",
                     (best["status"], best["status_at"], best["next_action"], best["next_deadline"], best["gmail_thread"], best["notes"], job_id))
    conn.execute("UPDATE status_log SET job=? WHERE job=?", (job_id, best["id"]))
    conn.execute("UPDATE emails SET job=? WHERE job=?", (job_id, best["id"]))
    conn.execute("DELETE FROM jobs WHERE id=?", (best["id"],))
    return True


def add_link(conn, url, status="applied", get=http_json, get_text=http_text, resolve=socket.getaddrinfo):
    """Read the posting at `url`, save it with its details, and set its status. Returns what was saved."""
    if status not in db.STATUSES:
        raise ValueError(f"unknown status {status}")
    url = check_url(url, resolve)
    info = dict(parse_link(url, conn), url=url)
    old = conn.execute("SELECT * FROM jobs WHERE ats=? AND lower(board)=lower(?) AND job_id=?", (info["ats"], info["board"], info["job_id"])).fetchone()
    if old:
        info["board"] = old["board"]  # keep the stored spelling so the hourly check keeps updating this row
    elif info["ats"] in ("greenhouse", "ashby", "lever"):
        info["board"] = info["board"].lower()
    j, hint = READERS[info["ats"]](info, get, get_text)
    details = bool(j and j["title"])
    if not details:
        j = job(job_id=info["job_id"], title=old["title"] if old else "(role unknown)", url=url)
    j["job_id"] = info["job_id"]
    j["url"] = j["url"] or url
    company, tier = company_for(conn, info, hint)
    ts = db.now()
    if details or not old:
        scrape.upsert(conn, {"company": company, "tier": tier, "ats": info["ats"], "board_slug": info["board"]}, j, ts, baseline=True)
    row = conn.execute("SELECT id FROM jobs WHERE ats=? AND board=? AND job_id=?", (info["ats"], info["board"], info["job_id"])).fetchone()
    merged = merge_tracked(conn, row["id"], company, j["title"])
    cur = conn.execute("SELECT status FROM jobs WHERE id=?", (row["id"],)).fetchone()["status"]
    rank = db.STATUSES.index
    if cur in ("new", "shortlisted", "skipped") and (cur == "skipped" or rank(status) > rank(cur)):
        db.set_status(conn, row["id"], status, "link")  # never undo a later step (an interview, a rejection)
    conn.commit()
    out = db.row_dict(conn.execute("SELECT id, company, title, location, pay_min, pay_max, posted_at, status, url FROM jobs WHERE id=?",
                                   (row["id"],)).fetchone())
    return dict(out, details=details, merged=merged, existed=bool(old))


def main(argv):
    if not argv or argv[0].startswith("-"):
        print(__doc__.strip().splitlines()[2])
        return 2
    status = argv[argv.index("--status") + 1] if "--status" in argv else "applied"
    conn = db.connect()
    try:
        print(json.dumps(add_link(conn, argv[0], status), indent=1))
    except ValueError as ex:
        print(ex, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
