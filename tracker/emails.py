"""Turn job-search emails into statuses, next steps and deadlines.

Usage: python3 -m tracker.emails messages.json
       python3 -m tracker.emails --last              (date of the newest email already ingested)
       python3 -m tracker.emails --unseen id1,id2    (which message ids are new)
       python3 -m tracker.emails --windows [SINCE]   (Gmail date windows to search, one per line)
messages.json is a list of {message_id, thread_id, date (ISO), sender, sender_name, subject, body}.
The Gmail read happens elsewhere (ops/email_sync_prompt.md); this file only classifies and applies, so it can be tested.
Re-running with the same messages changes nothing.
"""
import datetime as dt
import json
import re
import sys

from . import db
from .boards import iso
from .scrape import tracked_row, words

R = lambda *p: re.compile("|".join(p), re.I)  # noqa: E731

REJECTED = R(r"not to move forward", r"(?:decision|decided) (?:not to|to not) move forward", r"not be moving forward", r"won'?t be (?:moving|progressing)", r"will not be (?:moving|progressing)",
             r"(?:pursue|move forward with|moved forward with|moving forward with|proceed with|decided to go with) (?:other|another) candidate",
             r"move forward with candidates whose", r"going in a direction", r"unable to offer you", r"not (?:been )?selected",
             r"regret to inform", r"decided not to proceed", r"not a match")
CLOSED = R(r"(?:position|role|job|requisition) (?:is|has (?:now )?been) (?:no longer available|closed|filled|cancell?ed)", r"no longer available",
           r"assessments? (?:have|has) expired", r"application is no longer active", r"no longer (?:open|accepting)")
ASSESSMENT = R(r"\bassessments?\b.{0,120}\b(?:invit|complete|expire|access)", r"\b(?:invit|complete)\w*\b.{0,120}\b(?:assessment|hackerrank|codesignal|codility|coding challenge|take[- ]home|talent intake)",
               r"online (?:talent )?intake", r"hackerrank|codesignal|codility")
NEXT_STEP = R(r"\b(?:schedule|book|grab|pick|select|find)\b (?:a |your |some )?(?:time|call|interview|slot|chat)", r"set up an? (?:\d+[- ]min(?:ute)? )?(?:call|chat|interview)",
              r"invite you to (?:an? |the )?(?:\w+ )?(?:interview|call|chat|phone screen|conversation)", r"\b(?:1st|first|2nd|second|next|final) round\b",
              r"call confirmed", r"reminder: (?:call|interview)", r"interview (?:with|confirmation|scheduled|invitation)", r"phone screen",
              r"your availability", r"onsite interview|virtual onsite",
              r"complete (?:the |a |this |our )?(?:brief |short |candidate )?(?:questionnaire|form)\b", r"(?:need|collecting|request) (?:some )?additional information")
INCOMPLETE = R(r"haven'?t (?:yet )?completed", r"complete your (?:\w+ )?(?:job )?application", r"finish your application", r"started your application")
APPLIED = R(r"thank(?:s| you) for (?:your )?(?:applying|application|submitting)", r"received your application", r"application (?:has been )?received",
            r"officially applied", r"by applying", r"^your application for ", r"time you took to apply", r"reviewing (?:each|your) application", r"we'?ve received", r"application (?:was )?submitted", r"we received your application")
IGNORE = R(r"demographic survey", r"job alert", r"new jobs? (?:for you|matching)", r"talent (?:network|community) newsletter")

ORDER = [("ignore", IGNORE), ("rejected", REJECTED), ("closed", CLOSED), ("assessment", ASSESSMENT), ("next_step", NEXT_STEP),
         ("incomplete", INCOMPLETE), ("applied", APPLIED)]


def clean(s):
    s = re.sub(r"https?://\S+", "", s or "")
    s = re.sub(r"&nbsp;|\xa0", " ", s)
    return re.sub(r"\s+", " ", s)


def classify(msg):
    """Label for one message: rejected, closed, assessment, next_step, incomplete, applied or ignore."""
    subj, body = clean(msg.get("subject")), clean(msg.get("body"))[:4000]
    text = subj + " \n " + body
    if IGNORE.search(subj):
        return "ignore"  # decided on the subject only: footers mention "job alerts" too
    for label, pat in ORDER[1:]:
        # Confirmations often say "next steps" or "interview" in passing; rejections and closures are decided on the body.
        if pat.search(text):
            if label == "next_step" and APPLIED.search(subj) and not NEXT_STEP.search(subj):
                continue
            return label
    return "ignore"


MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
DATE = re.compile(rf"\b((?:{MONTHS})[a-z]*\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}})", re.I)
NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "fourteen": 14}
REL = re.compile(r"(?:within|in|next)\s+(\d+|" + "|".join(NUM) + r")\s+(?:calendar |business )?days", re.I)
DEADLINE_CUE = re.compile(r"expire|due|deadline|complete|by |before|until|no later than", re.I)


def deadline(msg):
    """ISO date by which you must act, if the email states one."""
    body = clean(msg.get("subject")) + " " + clean(msg.get("body"))
    for m in DATE.finditer(body):
        if DEADLINE_CUE.search(body[max(0, m.start() - 120):m.start()]):
            raw = re.sub(r"(st|nd|rd|th),?", "", m.group(1).replace(".", ""), count=1).replace(",", "")
            raw = re.sub(r"^(\w{3})\w*", r"\1", raw)
            try:
                return dt.datetime.strptime(raw.title(), "%b %d %Y").date().isoformat()
            except ValueError:
                pass
    for m in REL.finditer(body):
        if DEADLINE_CUE.search(body[max(0, m.start() - 120):m.end() + 40]):
            n = int(m.group(1)) if m.group(1).isdigit() else NUM[m.group(1).lower()]
            return (dt.date.fromisoformat(msg["date"][:10]) + dt.timedelta(days=n)).isoformat()
    return None


# --- which company and job an email is about -----------------------------------------------

GENERIC_DOMAINS = {"ashbyhq", "greenhouse", "greenhouse-mail", "lever", "myworkday", "workday", "icims", "gem", "workablemail", "hrapply",
                   "gmail", "smartrecruiters", "jobvite", "rippling", "ats", "talent", "hire", "mail", "email", "jobalerts", "jobs",
                   "candidates", "recruiting", "us", "notification", "noreply", "no-reply"}
SUBJECT_CO = [re.compile(p, re.I) for p in (
    r"^([A-Z][\w.&' ]{1,40}?)\s*(?:\||:)\s",                                   # "Acme | Update..." / "Globex Health: Thank you"
    r"(?:applying|application|apply|applied)\s+(?:to|at|with)\s+([A-Z][\w.&' ]{1,40}?)(?:[!,.|:]|\s+-|\s+for\b|\s*$)",
    r"^([A-Z][\w.&' ]{1,30}?) (?:application update|recruiting|hiring)",
    r"(?:application|applying) for ([A-Z][\w.&]*(?: [A-Z][\w.&]*)?)['’]s ",
    r"(?:role|position) at ([A-Z][\w.&' ]{1,40}?)(?:[!,.]|\s*$)",
    r" at ([A-Z][\w.&' ]{1,40}?)\s*[!.]?\s*$",
)]
ROLE_PATTERNS = [re.compile(p, re.I) for p in (
    r"application to (.+?) at ",
    r"\bfor (?:the|our) (.+?) (?:role|position|opening)\b",
    r"interest in (?:the|our) (.+?) (?:role|position|opening)\b",
    r"(?:apply|applying|applied) to (?:the )?(.+?) (?:role|position|opening)\b",
    r"application to (?:the )?(.+?)(?: - J?R-\d+| Position| role|$)",
    r"applying to [^-]+ - (.+)$",
    r"(?:applied|apply|applying) for (?:the )?(.+?) (?:role|position|opening)",
    r"application for (?:the )?(.+?)(?: - R-\d+| Position| role| received\b|$)",
    r"application to (.+?) at ",
    r"\| (?:initial intake instructions \| )?(.+)$",
)]


def company_of(msg, known):
    subj = clean(msg.get("subject"))
    name = (msg.get("sender_name") or "")
    hay = [subj, re.sub(r"\b(hiring|recruiting|talent|careers?|team|assessment|acquisition)\b", "", name, flags=re.I)]
    for h in hay:  # longest known name first, so "Acme Robotics" beats "Acme"
        for k in sorted(known, key=len, reverse=True):
            if re.search(rf"(?<![\w]){re.escape(k)}(?![\w])", h, re.I):
                return known[k.lower()] if k.lower() in known else k
    local, _, domain = (msg.get("sender") or "").lower().partition("@")
    parts = [p for p in [local] + domain.split(".")[:-1] if p and p not in GENERIC_DOMAINS and len(p) > 2]
    for part in parts:
        part = re.sub(r"[^a-z0-9]", "", part)
        for k, v in known.items():
            kk = re.sub(r"[^a-z0-9]", "", k)
            if kk == part or (len(part) >= 4 and kk.startswith(part)):
                return v
    ats_sender = any(d in domain for d in ("ashbyhq", "greenhouse", "lever.co", "myworkday", "icims", "gem.com", "workable", "hrapply", "rippling"))
    team = re.sub(r"\b(hiring|recruiting|recruitment|talent|careers?|team|assessments?|acquisition|jobs)\b", "", name, flags=re.I).strip(" -|")
    if ats_sender and team and "[" not in team:  # "Acme Recruiting Team" via Ashby -> Acme
        return team
    body = clean(msg.get("body"))[:600]
    tenant = re.sub(r"(recruiting|recruitment|talent|careers?|jobs|hiring|hr)$", "", re.sub(r"[^a-z0-9]", "", local))
    if ats_sender and len(tenant) > 2 and tenant not in GENERIC_DOMAINS and not re.match(r"no-?reply|notifications?|donotreply", local):
        # Workday/iCIMS send as <company>@myworkday.com: find how the body spells it ("vandelayindustries" -> "Vandelay Industries")
        for m in re.finditer(r"[A-Z][\w&.'-]*(?: [A-Z][\w&.'-]*){0,3}", body):
            words_ = [w.strip(".'-") for w in m.group(0).split()]
            for n in range(len(words_), 0, -1):
                if re.sub(r"[^a-z0-9]", "", " ".join(words_[:n]).lower()) == tenant:
                    return " ".join(words_[:n])
        return tenant.capitalize()
    for p in SUBJECT_CO:
        m = p.search(subj)
        if m:
            co = re.sub(r"\s+(today|now|soon|team)$", "", m.group(1).strip(" .!"), flags=re.I)
            if re.search(r"\b(engineer|developer|software|position|role)\b", co, re.I):
                continue  # that's the job title, not the company
            return co.removesuffix(", Inc").removesuffix(" Inc")
    for k in sorted(known, key=len, reverse=True):
        if len(k) > 3 and re.search(rf"\b(?:at|to|with|join) {re.escape(k)}\b", body, re.I):
            return known[k]
    if parts:  # last resort: the sender's own domain, e.g. pat@initech.xyz -> Initech
        return parts[-1].capitalize()
    return None


def role_of(msg):
    for text in (clean(msg.get("subject")), clean(msg.get("body"))[:800]):
        for p in ROLE_PATTERNS:
            m = p.search(text)
            if m:
                role = m.group(1).strip(" .!'\"’")
                role = re.sub(r"^(?:our|the)\s+", "", role, flags=re.I)
                role = re.sub(r"^[A-Z][\w.&]*(?: [A-Z][\w.&]*)?['’]s\s+", "", role)   # "Acme’s Senior ..." -> "Senior ..."
                role = re.sub(r"\s+at\s+[A-Z][\w.&' ]+$", "", role)
                role = re.sub(r"^application (?:received|submitted)\s*-\s*", "", role, flags=re.I)
                role = re.sub(r"\s+(?:role|position|opening)$", "", role, flags=re.I)
                role = role.split(" | ")[-1]  # "Acme! | Software Engineer" -> "Software Engineer"
                if 4 <= len(role) <= 90 and re.search(r"engineer|developer|sde|swe|software", role, re.I):
                    return role
    return None


def match_job(conn, company, role, label=None):
    """The job row an email is about, or None if this looks like a new application."""
    rows = conn.execute("SELECT id, title, status, status_at FROM jobs WHERE lower(company)=lower(?)", (company,)).fetchall()
    tracked = [r for r in rows if r["status"] != "new"]
    if role:
        want = words(role)
        scored = sorted(((len(want & words(r["title"])) / max(1, len(want | words(r["title"]))), r["status"] != "new", r["id"]) for r in rows), reverse=True)
        if scored and scored[0][0] >= 0.6:
            return scored[0][2]
        unknown = [r for r in tracked if r["title"] == "(role unknown)"]
        if len(unknown) == 1:  # the confirmation didn't name the role; this email does
            conn.execute("UPDATE jobs SET title=? WHERE id=?", (role, unknown[0]["id"]))
            return unknown[0]["id"]
        return None
    if tracked:
        active = [r for r in tracked if r["status"] in db.ACTIVE]
        if label == "applied" and not active and not any(r["title"] == "(role unknown)" for r in tracked):
            return None  # a fresh confirmation after every earlier application ended is a new application
        return max(active or tracked, key=lambda r: r["status_at"] or "")["id"]
    return None


NEXT_ACTION = {"assessment": "Complete the assessment", "next_step": "Reply to them", "incomplete": "Finish the application"}
ACTION_HINTS = [(r"questionnaire|additional information|form\b", "Fill out their questionnaire"),
                (r"call confirmed|reminder: (?:call|interview)", "Attend the scheduled call"),
                (r"schedule|grab a time|book|pick a time|set up a", "Schedule the call"),
                (r"intake", "Complete the online intake"), (r"interview", "Prepare for the interview")]


def next_action(label, msg):
    if label == "next_step":
        text = clean(msg.get("subject")) + " " + clean(msg.get("body"))[:1500]
        for pat, hint in ACTION_HINTS:
            if re.search(pat, text, re.I):
                return hint
    return NEXT_ACTION.get(label)
APPLY_STATUS = {"applied": "applied", "rejected": "rejected", "closed": "closed", "assessment": "next_step", "next_step": "next_step",
                "incomplete": "shortlisted"}


def ingest(conn, messages):
    """Classify and apply messages oldest first. Returns a summary of what changed."""
    known = {r[0].lower(): r[0] for r in conn.execute("SELECT DISTINCT company FROM jobs")}
    changes, skipped = [], 0
    for m in messages:
        m["date"] = iso(m["date"])
    for m in sorted(messages, key=lambda m: m["date"]):
        if conn.execute("SELECT 1 FROM emails WHERE message_id=?", (m["message_id"],)).fetchone():
            skipped += 1
            continue
        label = classify(m)
        due = deadline(m) if label in ("assessment", "next_step", "incomplete") else None
        company = company_of(m, known) if label != "ignore" else None
        job = None
        if company:
            known.setdefault(company.lower(), company)
            role = role_of(m)
            job = match_job(conn, company, role, label)
            if job is None and label in ("applied", "incomplete", "next_step", "assessment", "rejected"):
                job, _ = tracked_row(conn, company, role, m["date"], notes="Found in Gmail")
        conn.execute("INSERT INTO emails VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (m["message_id"], m.get("thread_id"), m["date"], m.get("sender"), m.get("subject"), label, due, company, job,
                      clean(m.get("body"))[:300]))
        if job is None or label == "ignore":
            continue
        cur = conn.execute("SELECT status, status_at FROM jobs WHERE id=?", (job,)).fetchone()
        new = APPLY_STATUS[label]
        if cur["status_at"] and m["date"] < cur["status_at"]:
            continue  # an older email never overrides a newer status
        if label == "applied" and cur["status"] not in ("new", "shortlisted"):
            continue  # a confirmation doesn't undo a later step
        if label == "incomplete" and cur["status"] not in ("new", "shortlisted"):
            continue
        db.set_status(conn, job, new, "gmail", at=m["date"], next_action=next_action(label, m), next_deadline=due, thread=m.get("thread_id"))
        changes.append({"company": company, "job": job, "label": label, "status": new, "deadline": due, "subject": m.get("subject")})
    conn.commit()
    return {"processed": len(messages) - skipped, "already_seen": skipped, "changes": changes}


def windows(since, until=None, days=7):
    """Date windows (after, before) for Gmail, starting two days before `since` and ending with today included.

    The Gmail connector returns at most 50 threads per search and no next page, so one wide search silently
    drops older emails. Short windows keep each search under the cap.
    """
    start = dt.date.fromisoformat(since[:10]) - dt.timedelta(days=2)
    end = dt.date.fromisoformat((until or dt.date.today().isoformat())[:10]) + dt.timedelta(days=1)
    out, a = [], start
    while a < end:
        b = min(a + dt.timedelta(days=days), end)
        out.append((a.strftime("%Y/%m/%d"), b.strftime("%Y/%m/%d")))
        a = b
    return out


def main(argv):
    conn = db.connect()
    if argv and argv[0] == "--last":  # newest email already ingested, for the next Gmail query
        print(conn.execute("SELECT MAX(date) FROM emails").fetchone()[0] or "2026-10-01")
        return 0
    if argv and argv[0] == "--windows":  # one "after before" pair per line, newest last
        since = argv[1] if len(argv) > 1 else conn.execute("SELECT MAX(date) FROM emails").fetchone()[0] or "2026-10-01"
        print("\n".join(f"{a} {b}" for a, b in windows(since)))
        return 0
    if argv and argv[0] == "--unseen":  # which of these message ids still need reading
        ids = [i for i in argv[1].split(",") if i]
        seen = {r[0] for r in conn.execute(f"SELECT message_id FROM emails WHERE message_id IN ({','.join('?' * len(ids))})", ids)} if ids else set()
        print(",".join(i for i in ids if i not in seen))
        return 0
    with open(argv[0]) as f:
        msgs = json.load(f)
    t = db.now()
    res = ingest(conn, msgs)
    conn.execute("INSERT INTO runs (kind, started_at, finished_at, ok, new_jobs) VALUES ('email', ?, ?, ?, ?)",
                 (t, db.now(), res["processed"], len(res["changes"])))
    conn.commit()
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
