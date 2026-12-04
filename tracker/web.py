"""The local job page. Python standard library only; listens on 127.0.0.1 so nothing outside this Mac can reach it.

Usage: python3 -m tracker.web      then open http://127.0.0.1:8777
"""
import datetime as dt
import html
import json
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from . import config, db
from .filters import LOC_OK, REGIONS, region

TABS = [
    ("next", "Next steps"), ("apply", "To apply"), ("new", "New"), ("applied", "Applied"),
    ("done", "Rejected & closed"), ("skipped", "Skipped"), ("all", "All open"),
]
COLS = "id, ats, company, tier, title, location, url, posted_at, first_seen_at, pay_min, pay_max, deadline, senior, score, reasons, gaps, " \
       "is_open, closed_at, status, status_at, next_action, next_deadline, gmail_thread, notes"


def tab_query(tab):
    """(where clause, params, order) for each tab. Kept in one place so tests and page agree."""
    c = config
    if tab == "next":
        return ("status IN ('next_step','interviewing','offer')", [],
                "CASE WHEN next_deadline IS NULL THEN 1 ELSE 0 END, next_deadline, status_at DESC")
    if tab == "apply":
        w = "is_open=1 AND ats!='tracked' AND status IN ('new','shortlisted') AND score>=?"
        p = [c.TO_APPLY_MIN_SCORE]
        if c.HIDE_SENIOR:
            w += " AND senior=0"
        w += " AND (pay_max IS NULL OR pay_max>=?)"
        p.append(c.PAY_FLOOR)
        if not c.SHOW_NO_PAY:
            w += " AND pay_max IS NOT NULL"
        return w, p, "posted_at IS NULL, posted_at DESC, score DESC"  # newest posting first
    if tab == "new":
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=c.NEW_WINDOW_HOURS)).isoformat(timespec="seconds")
        return "is_open=1 AND baseline=0 AND ats!='tracked' AND first_seen_at>=? AND status='new'", [since], "first_seen_at DESC, score DESC"
    if tab == "applied":
        return "status IN ('applied','next_step','interviewing','offer')", [], "status_at DESC"
    if tab == "done":
        return "status IN ('rejected','closed')", [], "status_at DESC"
    if tab == "skipped":
        return "status='skipped'", [], "status_at DESC"
    return "is_open=1 AND ats!='tracked' AND status IN ('new','shortlisted')", [], "score DESC, posted_at DESC"


APPLIED = ("applied", "next_step", "interviewing", "offer", "rejected", "closed")  # statuses that mean you applied
IN_APPLIED = "(" + ",".join(f"'{x}'" for x in APPLIED) + ")"
# When you applied to a job: its first status that means you applied (applications.csv logs the real applied date).
APPLIED_AT = f"(SELECT MIN(l.at) FROM status_log l WHERE l.job=jobs.id AND l.status IN {IN_APPLIED})"


def applied_history(conn):
    """{company (lowercase): (applications sent, date of the latest one)}."""
    return {r[0]: (r[1], r[2]) for r in conn.execute(
        f"SELECT lower(company), COUNT(*), MAX(COALESCE({APPLIED_AT}, status_at)) FROM jobs WHERE status IN {IN_APPLIED} GROUP BY lower(company)")}


def fetch(conn, tab, limit=5000):
    w, p, order = tab_query(tab)
    return [db.row_dict(r) for r in conn.execute(f"SELECT {COLS} FROM jobs WHERE {w} ORDER BY {order} LIMIT {int(limit)}", p)]


def counts(conn):
    out = {}
    for key, _ in TABS:
        w, p, _ = tab_query(key)
        out[key] = conn.execute(f"SELECT COUNT(*) FROM jobs WHERE {w}", p).fetchone()[0]
    return out


# --- rendering -------------------------------------------------------------------------------

e = html.escape


def ago(iso):
    if not iso:
        return ""
    try:
        t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso[:10]
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    s = (dt.datetime.now(dt.timezone.utc) - t).total_seconds()
    if s < 3600:
        return f"{max(1, int(s // 60))}m ago"
    if s < 86400:
        return f"{int(s // 3600)}h ago"
    return f"{int(s // 86400)}d ago"


def due(d):
    if not d:
        return ""
    days = (dt.date.fromisoformat(d[:10]) - dt.date.today()).days
    cls = "overdue" if days < 0 else "soon" if days <= 2 else ""
    label = f"{-days}d overdue" if days < 0 else "due today" if days == 0 else f"due in {days}d"
    return f'<span class="due {cls}" title="{e(d)}">{label} · {dt.date.fromisoformat(d[:10]):%b %-d}</span>'


def pay(j):
    lo, hi = j["pay_min"], j["pay_max"]
    if hi is None:
        return '<span class="muted">no pay listed</span>'
    cls = "low" if hi < config.PAY_FLOOR else ""
    return f'<span class="pay {cls}">${(lo or hi) // 1000}k–${hi // 1000}k</span>'


def short_loc(loc):
    parts = [p.strip() for p in re.split(r"[;|]", loc or "") if p.strip()]
    keep = [p for p in parts if LOC_OK.search(p)]
    keep = keep or parts
    more = len(parts) - len(keep)
    return e(", ".join(keep[:3])) + (f' <span class="muted">+{more}</span>' if more > 0 else "")


def posted_ms(iso):
    """Posting time in epoch ms for the date filter; empty when the board gives no date."""
    try:
        return int(dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000) if iso else ""
    except ValueError:
        return ""


def region_of(loc):
    return region(loc)[0]


REGION_OPTIONS = "".join(f'<option value="{e(label)}">{e(label)}</option>' for label, _, _ in REGIONS)

STATUS_LABEL = {"new": "New", "shortlisted": "Shortlisted", "applied": "Applied", "next_step": "Next step", "interviewing": "Interviewing",
                "offer": "Offer", "rejected": "Rejected", "closed": "Closed", "skipped": "Skipped"}


def short_date(iso):
    """'Nov 25' in this Mac's time zone (stored times are UTC)."""
    t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return f"{(t.astimezone() if t.tzinfo else t):%b %-d}"


def row(j, tab, rejected=None, history=None):
    gmail = f'<a href="https://mail.google.com/mail/u/0/#all/{e(j["gmail_thread"])}" target="_blank" rel="noopener">email</a>' if j["gmail_thread"] else ""
    title = f'<a href="{e(j["url"])}" target="_blank" rel="noopener">{e(j["title"])}</a>' if j["url"] else e(j["title"])
    chips = "".join(f'<span class="chip{" gap" if r.startswith("asks for") or r.startswith("below") else ""}">{e(r)}</span>'
                    for r in j["reasons"])
    closed = '<span class="chip gap">posting closed</span>' if not j["is_open"] and j["ats"] != "tracked" else ""
    when = (rejected or {}).get(j["company"].lower())
    sent, last = (history or {}).get(j["company"].lower(), (0, None))
    if sent and j["status"] in ("new", "shortlisted"):
        closed += (f'<span class="chip sent" title="applications you have sent to this company">applied {sent}×'
                   f'{" · last " + short_date(last) if last else ""}</span>')
    if when and j["status"] in ("new", "shortlisted"):
        closed += f'<span class="chip gap" title="another application here was rejected">rejected you {short_date(when)}</span>'
    nxt = ""
    if j["next_action"] and j["status"] in ("next_step", "interviewing", "offer", "shortlisted"):
        nxt = f'<div class="next">{e(j["next_action"])} {due(j["next_deadline"])}</div>'
    apply_deadline = due(j["deadline"]) if j["deadline"] and tab in ("apply", "new", "all") else ""
    options = "".join(f'<option value="{k}"{" selected" if k == j["status"] else ""}>{v}</option>' for k, v in STATUS_LABEL.items())
    quick = ""
    if j["status"] in ("new", "shortlisted"):
        quick = (('' if j["status"] == "shortlisted" else f'<button data-id="{j["id"]}" data-s="shortlisted">Shortlist</button>')
                 + f'<button data-id="{j["id"]}" data-s="applied">Applied</button><button data-id="{j["id"]}" data-s="skipped" class="ghost">Skip</button>')
    score = f'<div class="score s{min(9, j["score"] // 10)}" title="fit score">{j["score"]}</div>' if j["ats"] != "tracked" else '<div class="score tracked" title="from your applications">·</div>'
    search = e(f'{j["company"]} {j["title"]} {j["location"] or ""}'.lower())
    return f'''<article class="job" data-id="{j["id"]}" data-q="{search}" data-region="{e(region_of(j["location"] or ""))}" data-posted="{posted_ms(j["posted_at"])}" data-score="{j["score"] if j["ats"] != "tracked" else -1}">
  {score}
  <div class="main">
    <div class="top"><a class="company" href="/?company={quote(j["company"])}" title="All open positions at {e(j["company"])}">{e(j["company"])}</a><span class="muted">{e(j["tier"] or "")}</span><span class="status st-{j["status"]}">{STATUS_LABEL[j["status"]]}</span>{closed}</div>
    <div class="title">{title}</div>
    {nxt}
    <div class="meta"><span>{short_loc(j["location"])}</span>{pay(j) if j["ats"] != "tracked" else ""}<span class="muted">{"posted " + ago(j["posted_at"]) if j["posted_at"] else "since " + ago(j["status_at"])}</span>{apply_deadline}{gmail}</div>
    <div class="chips">{chips}</div>
    {f'<div class="notes">{e(j["notes"])}</div>' if j["notes"] else ""}
  </div>
  <div class="actions">{quick}<select data-id="{j["id"]}" aria-label="status">{options}</select></div>
</article>'''


CSS = """
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1f;--muted:#6e6e73;--line:#e5e5e2;--accent:#2457d6;--good:#1f8a4c;--warn:#b45309;--bad:#c0362c;--chip:#f0f0ed}
@media (prefers-color-scheme:dark){:root{--bg:#141416;--card:#1c1c1f;--ink:#ececef;--muted:#9a9aa1;--line:#2c2c31;--accent:#7aa2ff;--good:#4cc485;--warn:#f0a43a;--bad:#ff6b5e;--chip:#26262b}}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif;background:var(--bg);color:var(--ink)}
header{position:sticky;top:0;z-index:2;background:color-mix(in srgb,var(--bg) 88%,transparent);backdrop-filter:blur(12px);border-bottom:1px solid var(--line);padding:14px 24px 0}
h1{font-size:17px;margin:0 0 2px;font-weight:650}.bar{display:flex;justify-content:space-between;gap:16px;align-items:flex-start;flex-wrap:wrap}
#add{display:flex;gap:6px;align-items:center;flex-wrap:wrap}#add input{width:min(360px,60vw)}#add input,#add select,#add button{font:inherit;font-size:13px;padding:6px 9px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)}
#add button{background:var(--accent);border-color:var(--accent);color:#fff;cursor:pointer}#add button:disabled{opacity:.5}#add-msg{font-size:12px;max-width:340px}.err{color:var(--bad)}
.runs{display:flex;gap:6px;align-items:center;margin-top:6px;flex-wrap:wrap}.runs button{font:inherit;font-size:12px;padding:4px 9px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);cursor:pointer}.runs button:disabled{opacity:.55;cursor:default}#run-msg{font-size:12px}
.job.added{outline:2px solid var(--accent);outline-offset:2px}.health{font-size:12px;color:var(--muted)}.health .warn{color:var(--warn);font-weight:600}
nav{display:flex;gap:2px;margin-top:10px;overflow-x:auto}nav a{padding:8px 12px;color:var(--muted);text-decoration:none;border-bottom:2px solid transparent;white-space:nowrap}
nav a.on{color:var(--ink);border-color:var(--accent);font-weight:600}nav .n{display:inline-block;min-width:20px;margin-left:5px;padding:0 6px;border-radius:9px;background:var(--chip);font-size:11px;text-align:center}
nav a.hot .n{background:var(--accent);color:#fff}
.tools{display:flex;gap:8px;padding:12px 24px;max-width:1100px}.tools input,.tools select{font:inherit;padding:7px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)}.tools input{flex:1}
main{padding:0 24px 60px;max-width:1100px}.empty{color:var(--muted);padding:40px 0}
.job{display:grid;grid-template-columns:44px 1fr auto;gap:14px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin-bottom:10px}
.score{width:44px;height:44px;border-radius:10px;display:grid;place-items:center;font-weight:700;font-variant-numeric:tabular-nums;background:var(--chip)}
.s8,.s9{background:color-mix(in srgb,var(--good) 22%,var(--card));color:var(--good)}.s6,.s7{background:color-mix(in srgb,var(--accent) 16%,var(--card));color:var(--accent)}.tracked{color:var(--muted)}
.top{display:flex;gap:8px;align-items:center;flex-wrap:wrap;font-size:12px}.company{font-weight:650;font-size:13px;color:inherit;text-decoration:none}.company:hover{color:var(--accent);text-decoration:underline}.muted{color:var(--muted)}
.title{font-size:15px;font-weight:600;margin:2px 0 4px}.title a{color:var(--ink);text-decoration:none}.title a:hover{color:var(--accent);text-decoration:underline}
.meta{display:flex;gap:14px;flex-wrap:wrap;color:var(--ink);font-size:13px}.meta a{color:var(--accent)}.pay{font-variant-numeric:tabular-nums}.pay.low{color:var(--bad)}
.chips{display:flex;gap:5px;flex-wrap:wrap;margin-top:7px}.chip{font-size:11.5px;padding:2px 8px;border-radius:20px;background:var(--chip);color:var(--muted)}.chip.gap{color:var(--warn)}.chip.sent{color:var(--accent);background:color-mix(in srgb,var(--accent) 12%,transparent)}
.co{padding:18px 0 4px}.co h2{margin:6px 0 2px;font-size:22px}.co p{margin:0}.co a{text-decoration:none;font-size:12px}main h3{font-size:14px;margin:22px 0 8px}
.status{font-size:11px;padding:1px 7px;border-radius:5px;background:var(--chip)}.st-next_step,.st-interviewing,.st-offer{background:var(--accent);color:#fff}.st-rejected{color:var(--bad)}.st-shortlisted{color:var(--accent)}
.next{margin:4px 0 6px;font-weight:600}.due{font-size:12px;font-weight:600;color:var(--muted);margin-left:6px}.due.soon{color:var(--warn)}.due.overdue{color:var(--bad)}
.notes{font-size:12px;color:var(--muted);margin-top:6px}
.actions{display:flex;flex-direction:column;gap:6px;align-items:stretch;min-width:118px}
button,.actions select{font:inherit;font-size:12.5px;padding:6px 10px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--ink);cursor:pointer}
button:hover{border-color:var(--accent)}button:active{transform:translateY(1px)}button.ghost{color:var(--muted)}
.job.leaving{opacity:.35;transition:opacity .2s}
@media (max-width:700px){.job{grid-template-columns:36px 1fr}.actions{grid-column:1/-1;flex-direction:row;flex-wrap:wrap}.score{width:36px;height:36px}}
"""

JS = """
const q=document.getElementById('q'),rg=document.getElementById('region'),pd=document.getElementById('posted'),so=document.getElementById('sort');
const cards=[...document.querySelectorAll('.job')];
function sortCards(){const k=so.value,by={recent:a=>+a.dataset.posted||0,fit:a=>+a.dataset.score};
 const list=k?[...cards].sort((a,b)=>by[k](b)-by[k](a)||(+b.dataset.posted||0)-(+a.dataset.posted||0)):cards;list.forEach(a=>a.parentElement.appendChild(a))}
const KEEP='tracker-filters';
function filt(){const t=q.value.toLowerCase().trim(),r=rg.value,h=+pd.value,since=h?Date.now()-h*3600e3:0;let n=0;
 document.querySelectorAll('.job').forEach(a=>{const p=+a.dataset.posted;
  const ok=(!t||a.dataset.q.includes(t))&&(!r||a.dataset.region===r)&&(!since||(p&&p>=since));a.style.display=ok?'':'none';n+=ok});
 document.getElementById('shown').textContent=n;sessionStorage.setItem(KEEP,JSON.stringify({q:q.value,r:rg.value,p:pd.value,s:so.value}))}
try{const k=JSON.parse(sessionStorage.getItem(KEEP)||'{}');q.value=k.q||'';rg.value=k.r||'';pd.value=k.p||'';so.value=k.s||''}catch(e){}
q.addEventListener('input',filt);rg.addEventListener('change',filt);pd.addEventListener('change',filt);so.addEventListener('change',()=>{sortCards();filt()});sortCards();filt();
async function setStatus(id,s,el){const card=el.closest('.job');card.classList.add('leaving');
 const r=await fetch('/api/status',{method:'POST',headers:{'Content-Type':'application/json','X-Tracker':'1'},body:JSON.stringify({id:+id,status:s})});
 if(r.ok){setTimeout(()=>location.reload(),150)}else{card.classList.remove('leaving');alert('Could not save: '+await r.text())}}
document.getElementById('add').addEventListener('submit',async ev=>{ev.preventDefault();
 const f=ev.target,msg=document.getElementById('add-msg'),btn=f.querySelector('button');btn.disabled=true;msg.className='muted';msg.textContent='Reading the posting…';
 try{const r=await fetch('/api/add',{method:'POST',headers:{'Content-Type':'application/json','X-Tracker':'1'},
   body:JSON.stringify({url:document.getElementById('add-url').value,status:document.getElementById('add-status').value})});
  const d=await r.json().catch(()=>({error:'Something went wrong.'}));
  if(!r.ok){msg.className='err';msg.textContent=d.error;btn.disabled=false;return}
  location.href='/?company='+encodeURIComponent(d.company)+'&added='+d.id}catch(e){msg.className='err';msg.textContent='Could not reach the tracker.';btn.disabled=false}});
const added=new URLSearchParams(location.search).get('added');
if(added){const a=document.querySelector('.job[data-id="'+added+'"]');if(a){a.classList.add('added');a.scrollIntoView({block:'center'})}}
// Board check / Gmail sync buttons, and reload after every new run (hourly check, a button, or a sync)
const LABEL={boards:'Checking boards…',email:'Syncing email…'},runMsg=document.getElementById('run-msg');
const seen={s:+document.body.dataset.scrapeRun,m:+document.body.dataset.emailRun};let busy=false,lastErr={};
function idle(){const a=document.activeElement;return !(a&&a.matches('input,textarea')&&a.value)&&!document.getElementById('add-url').value}
function reload(){sessionStorage.setItem('tracker-scroll',scrollY);location.reload()}
async function poll(){try{const st=await (await fetch('/api/state',{cache:'no-store'})).json();
 busy=Object.values(st.tasks).some(t=>t.running);
 document.querySelectorAll('button[data-task]').forEach(b=>{const t=st.tasks[b.dataset.task];b.disabled=t.running});
 const run=Object.entries(st.tasks).find(([k,t])=>t.running),err=Object.entries(st.tasks).find(([k,t])=>t.error&&lastErr[k]!==t.error);
 if(run){runMsg.className='muted';runMsg.textContent=LABEL[run[0]]}
 else if(err){runMsg.className='err';runMsg.textContent=err[1].error;lastErr[err[0]]=err[1].error}
 else if(!runMsg.classList.contains('err'))runMsg.textContent='';
 if(((st.scrape_run||0)!==seen.s||(st.email_run||0)!==seen.m)&&!run&&idle())reload()}catch(e){}
 setTimeout(poll,busy?3000:60000)}
document.querySelectorAll('button[data-task]').forEach(b=>b.addEventListener('click',async()=>{b.disabled=true;runMsg.className='muted';runMsg.textContent=LABEL[b.dataset.task];
 await fetch('/api/run',{method:'POST',headers:{'Content-Type':'application/json','X-Tracker':'1'},body:JSON.stringify({task:b.dataset.task})});busy=true;setTimeout(poll,1500)}));
{const y=sessionStorage.getItem('tracker-scroll');if(y!==null){sessionStorage.removeItem('tracker-scroll');scrollTo(0,+y)}}
setTimeout(poll,5000);
document.addEventListener('click',ev=>{const b=ev.target.closest('button[data-s]');if(b)setStatus(b.dataset.id,b.dataset.s,b)});
document.addEventListener('change',ev=>{const s=ev.target.closest('select[data-id]');if(s)setStatus(s.dataset.id,s.value,s)});
"""

EMPTY = {"next": "Nothing waiting on you. Interview invites, assessments and questionnaires found in Gmail show up here, soonest deadline first.",
         "apply": "No open jobs above the fit-score bar right now.", "new": "No new postings in the last two days.",
         "applied": "No applications yet.", "done": "Nothing here.", "skipped": "Nothing skipped.", "all": "No open jobs."}


def health(conn):
    s = conn.execute("SELECT * FROM runs WHERE kind='scrape' AND finished_at IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    m = conn.execute("SELECT * FROM runs WHERE kind='email' AND coalesce(errors, '[]') = '[]' ORDER BY id DESC LIMIT 1").fetchone()
    parts = []
    if s:
        stale = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(s["finished_at"])).total_seconds() > 2.5 * 3600
        txt = f"Boards checked {ago(s['finished_at'])} ({s['ok']} read, {s['new_jobs']} new, {s['closed_jobs']} closed"
        txt += f", {s['failed']} failed)" if s["failed"] else ")"
        parts.append(f'<span class="warn">{txt} — hourly run may be stopped</span>' if stale else e(txt))
    else:
        parts.append('<span class="warn">Boards not checked yet</span>')
    parts.append(e(f"Gmail synced {ago(m['finished_at'])}") if m else '<span class="warn">Gmail not synced yet</span>')
    return " · ".join(parts)


def page(conn, tab):
    jobs = fetch(conn, tab)
    body = cards(conn, jobs, tab) or f'<p class="empty">{EMPTY[tab]}</p>'
    return layout(conn, tab, body, len(jobs))


def cards(conn, jobs, tab):
    rejected = {r[0].lower(): r[1] for r in conn.execute("SELECT company, MAX(status_at) FROM jobs WHERE status='rejected' GROUP BY company")}
    history = applied_history(conn)
    return "\n".join(row(j, tab, rejected, history) for j in jobs)


def company_page(conn, name):
    """Every open position at one company, then every application you sent there."""
    q = lambda w, order: [db.row_dict(r) for r in conn.execute(  # noqa: E731
        f"SELECT {COLS} FROM jobs WHERE lower(company)=lower(?) AND {w} ORDER BY {order}", (name,))]
    open_jobs = q("is_open=1 AND ats!='tracked'", "posted_at IS NULL, posted_at DESC, score DESC")
    apps = q(f"status IN {IN_APPLIED}", f"COALESCE({APPLIED_AT}, status_at) DESC")
    shown = (open_jobs or apps or [{"company": name}])[0]["company"]
    sent, last = applied_history(conn).get(name.lower(), (0, None))
    rejected = sum(j["status"] == "rejected" for j in apps)
    facts = [f"{len(open_jobs)} open position{'s' * (len(open_jobs) != 1)}"]
    facts.append(f"applied {sent}× · last {short_date(last)}" if sent else "never applied")
    if rejected:
        facts.append(f"{rejected} rejected")
    none_open = ('<p class="empty">No matching open positions on this company\'s job board. It may post only on its own career site, '
                 'or nothing matches your role and location filters.</p>')
    body = (f'<section class="co"><a href="javascript:history.back()" class="muted">← Back</a><h2>{e(shown)}</h2>'
            f'<p class="muted">{" · ".join(facts)}</p></section>'
            f'<h3>Open positions <span class="muted">{len(open_jobs)}</span></h3><div class="list">{cards(conn, open_jobs, "all") or none_open}</div>'
            + (f'<h3>Your applications <span class="muted">{len(apps)}</span></h3><div class="list">{cards(conn, apps, "applied")}</div>' if apps else ""))
    return layout(conn, None, body, len(open_jobs) + len(apps), title=shown)


def layout(conn, tab, body, shown, title=None):
    n = counts(conn)
    st = state(conn)
    nav = "".join(f'<a href="/?tab={k}" class="{"on" if k == tab else ""} {"hot" if k == "next" and n[k] else ""}">{v}<span class="n">{n[k]}</span></a>' for k, v in TABS)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title + " · ") if title else ""}Job tracker</title><style>{CSS}</style></head>
<body data-scrape-run="{st['scrape_run'] or 0}" data-email-run="{st['email_run'] or 0}">
<header><div class="bar"><div><h1>Job tracker</h1><div class="health">{health(conn)}</div>
<div class="runs"><button type="button" data-task="boards">Check boards now</button><button type="button" data-task="email">Sync email</button>
<span id="run-msg" class="muted" role="status"></span></div></div>
<form id="add"><input id="add-url" type="url" required placeholder="Paste a job link to add it" autocomplete="off">
<select id="add-status" aria-label="status for the added job"><option value="applied">Applied</option><option value="shortlisted">Shortlisted</option></select>
<button>Add</button><span id="add-msg" class="muted" role="status"></span></form></div><nav>{nav}</nav></header>
<div class="tools"><input id="q" type="search" placeholder="Filter by company, title or city" autocomplete="off">
<select id="region"><option value="">Any location</option>{REGION_OPTIONS}<option value="remote">Remote only</option></select>
<select id="posted" aria-label="date posted"><option value="">Posted any time</option><option value="24">Past 24 hours</option><option value="72">Past 3 days</option><option value="168">Past week</option><option value="336">Past 2 weeks</option><option value="720">Past month</option></select>
<select id="sort" aria-label="sort"><option value="">Default order</option><option value="recent">Newest posted</option><option value="fit">Best fit</option></select>
<span class="muted" style="align-self:center"><span id="shown">{shown}</span> shown</span></div>
<main>{body}</main><script>{JS}</script></body></html>"""


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TASKS = {"boards": ["-m", "tracker.scrape", "--force"], "email": ["-m", "tracker.gmail_sync"]}
TASK_STATE = {k: {"running": False, "error": None} for k in TASKS}
TASK_LOCK = threading.Lock()


def spawn(argv, env):
    """Run one task to completion; returns (exit code, last line of its error output)."""
    p = subprocess.run(argv, env=env, cwd=ROOT, capture_output=True, text=True, timeout=1800)
    err = [ln for ln in p.stderr.strip().splitlines() if ln.strip()]
    return p.returncode, (err[-1] if err else "")


def start_task(kind, db_path):
    """Start a board check or Gmail sync in the background. False if one of that kind is already running."""
    with TASK_LOCK:
        if TASK_STATE[kind]["running"]:
            return False
        TASK_STATE[kind].update(running=True, error=None)
    env = dict(os.environ, **({"TRACKER_DB": db_path} if db_path else {}))

    def work():
        try:
            code, err = (Handler.spawn or spawn)([sys.executable] + TASKS[kind], env)
            error = (err or f"exited with code {code}") if code else None
        except Exception as ex:  # noqa: BLE001 — shown on the page, never crashes the server
            error = str(ex)
        with TASK_LOCK:
            TASK_STATE[kind].update(running=False, error=error)
    threading.Thread(target=work, daemon=True).start()
    return True


def state(conn):
    scrape = conn.execute("SELECT MAX(id) FROM runs WHERE kind='scrape' AND finished_at IS NOT NULL").fetchone()[0]
    email = conn.execute("SELECT MAX(id) FROM runs WHERE kind='email' AND coalesce(errors, '[]') = '[]'").fetchone()[0]  # a failed sync isn't news
    with TASK_LOCK:
        tasks = {k: dict(v) for k, v in TASK_STATE.items()}
    return {"scrape_run": scrape, "email_run": email, "tasks": tasks}


class Handler(BaseHTTPRequestHandler):
    db_path = None
    add_link = None  # tests swap in an offline version
    spawn = None  # tests swap in a fake task runner

    def log_message(self, *a):
        pass

    def _host_ok(self):
        # Refuse DNS-rebinding tricks: only answer requests addressed to this machine.
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, "forbidden")
        u = urlparse(self.path)
        tab = parse_qs(u.query).get("tab", ["next"])[0]
        tab = tab if tab in dict(TABS) else "next"
        conn = db.connect(self.db_path)
        try:
            company = parse_qs(u.query).get("company", [""])[0].strip()
            if u.path == "/" and company:
                return self._send(200, company_page(conn, company))
            if u.path == "/":
                return self._send(200, page(conn, tab))
            if u.path == "/api/state":
                return self._send(200, json.dumps(state(conn)), "application/json")
            if u.path == "/api/jobs":
                return self._send(200, json.dumps({"tab": tab, "jobs": fetch(conn, tab), "counts": counts(conn)}), "application/json")
            return self._send(404, "not found")
        finally:
            conn.close()

    def do_POST(self):
        # The custom header can't be sent cross-site without a CORS preflight we never answer, so other websites can't change data.
        if not self._host_ok() or self.headers.get("X-Tracker") != "1":
            return self._send(403, "forbidden")
        path = urlparse(self.path).path
        if path == "/api/add":
            return self._add()
        if path == "/api/run":
            try:
                kind = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")["task"]
                if kind not in TASKS:
                    raise ValueError(kind)
            except (ValueError, KeyError, TypeError, json.JSONDecodeError):
                return self._send(400, '{"error":"task must be boards or email"}', "application/json")
            ok = start_task(kind, self.db_path)
            return self._send(202 if ok else 409, json.dumps({"started": ok}), "application/json")
        if path != "/api/status":
            return self._send(404, "not found")
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            job, status = int(body["id"]), body["status"]
            if status not in db.STATUSES:
                raise ValueError(status)
        except (ValueError, KeyError, json.JSONDecodeError) as ex:
            return self._send(400, f"bad request: {ex}")
        conn = db.connect(self.db_path)
        try:
            if not conn.execute("SELECT 1 FROM jobs WHERE id=?", (job,)).fetchone():
                return self._send(404, "no such job")
            db.set_status(conn, job, status, "page")
            conn.commit()
        finally:
            conn.close()
        return self._send(200, '{"ok":true}', "application/json")

    def _add(self):
        """Add a job from a pasted link (see tracker/link.py)."""
        from . import link
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            url, status = str(body["url"]), body.get("status", "applied")
            if status not in ("applied", "shortlisted"):
                raise ValueError("status must be applied or shortlisted")
        except (ValueError, KeyError, json.JSONDecodeError) as ex:
            return self._send(400, json.dumps({"error": f"bad request: {ex}"}), "application/json")
        conn = db.connect(self.db_path)
        try:
            out = Handler.add_link(conn, url, status) if Handler.add_link else link.add_link(conn, url, status)
        except ValueError as ex:
            return self._send(400, json.dumps({"error": str(ex)}), "application/json")
        finally:
            conn.close()
        return self._send(200, json.dumps(out), "application/json")


def serve(port=None, db_path=None):
    Handler.db_path = db_path
    srv = ThreadingHTTPServer(("127.0.0.1", port if port is not None else config.PORT), Handler)
    return srv


if __name__ == "__main__":
    s = serve()
    print(f"Job tracker on http://127.0.0.1:{s.server_address[1]}", file=sys.stderr)
    s.serve_forever()
