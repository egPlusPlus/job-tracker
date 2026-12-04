import datetime as dt
"""Pass-bar checks for the tracker. Run: python3 -m unittest -v   (offline; no network, no real database)"""
import copy
import json
import os
import re
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from tests import PRIVATE_DIR
from tracker import config, db, emails, scrape, web
from tracker.score import parse_pay, score

HERE = os.path.dirname(__file__)


def gh_job(i, title, loc="New York, NY", content="<p>Pay: $150,000 - $190,000. Kubernetes, Go, Java.</p>", deadline=None):
    return {"id": i, "title": title, "location": {"name": loc}, "absolute_url": f"https://example.com/{i}", "updated_at": "2026-12-01T10:00:00-05:00",
            "first_published": "2026-12-01T10:00:00-05:00", "content": content.replace("<", "&lt;").replace(">", "&gt;"), "offices": [],
            "application_deadline": deadline}


def ashby_job(i, title, loc="Austin, TX", comp="$140K – $200K"):
    return {"id": i, "title": title, "location": loc, "secondaryLocations": [], "isRemote": False, "isListed": True, "publishedAt": "2026-12-02T10:00:00Z",
            "jobUrl": f"https://jobs.ashbyhq.com/x/{i}", "descriptionPlain": "We use Python and AWS.", "compensation": {"compensationTierSummary": comp},
            "workplaceType": "Hybrid"}


def lever_job(i, title, loc="Remote - US"):
    return {"id": i, "text": title, "categories": {"location": loc, "allLocations": [loc]}, "createdAt": 1796000000000, "hostedUrl": f"https://jobs.lever.co/x/{i}",
            "descriptionPlain": "Terraform and C#.", "lists": [], "salaryRange": {"min": 120000, "max": 140000, "currency": "USD", "interval": "per-year-salary"}}


class FakeBoards:
    """Stands in for the network: a dict of board responses we can edit between runs."""

    def __init__(self):
        self.gh = {"jobs": [gh_job(1, "Software Engineer II, Backend"), gh_job(2, "Senior Software Engineer, Platform"),
                            gh_job(3, "Frontend Engineer"), gh_job(4, "Software Engineer", loc="London, UK"),
                            gh_job(5, "Security Engineer", deadline="2026-12-20")]}
        self.ashby = {"jobs": [ashby_job("a1", "Product Engineer"), ashby_job("a2", "Recruiter")]}
        self.lever = [lever_job("l1", "Full Stack Engineer")]
        self.fail = set()

    def __call__(self, url):
        if any(f in url for f in self.fail):
            return None
        if "greenhouse" in url:
            return copy.deepcopy(self.gh)
        if "ashbyhq" in url:
            return copy.deepcopy(self.ashby)
        if "lever" in url:
            return copy.deepcopy(self.lever)
        return None


ROWS = [{"company": "GhCo", "tier": "Startup", "ats": "greenhouse", "board_slug": "ghco"},
        {"company": "AshCo", "tier": "AI", "ats": "ashby", "board_slug": "ashco"},
        {"company": "LevCo", "tier": "Startup", "ats": "lever", "board_slug": "levco"}]


class TempDB(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "t.db")
        self.conn = db.connect(self.path)

    def tearDown(self):
        self.conn.close()
        self.dir.cleanup()


class ScrapeChecks(TempDB):
    def test_filters_and_coverage(self):
        """Coverage: every posting that passes the title+location filter is stored, nothing else."""
        fake = FakeBoards()
        r = scrape.run(self.conn, ROWS, get=fake, workers=1)
        titles = sorted(x[0] for x in self.conn.execute("SELECT title FROM jobs"))
        self.assertEqual(titles, ["Full Stack Engineer", "Product Engineer", "Security Engineer", "Senior Software Engineer, Platform",
                                  "Software Engineer II, Backend"])
        self.assertEqual(r["boards_ok"], 3)
        self.assertTrue(r["baseline"])

    def test_second_run_adds_nothing(self):
        """Duplicates: 0 new rows on an identical second run."""
        fake = FakeBoards()
        scrape.run(self.conn, ROWS, get=fake, workers=1)
        n = self.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        r = scrape.run(self.conn, ROWS, get=fake, workers=1)
        self.assertEqual((r["new"], r["closed"]), (0, 0))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], n)

    def test_repost_with_new_title_updates_in_place(self):
        fake = FakeBoards()
        scrape.run(self.conn, ROWS, get=fake, workers=1)
        fake.gh["jobs"][0]["title"] = "Software Engineer II, Backend Services"
        r = scrape.run(self.conn, ROWS, get=fake, workers=1)
        self.assertEqual(r["new"], 0)
        self.assertEqual(self.conn.execute("SELECT title FROM jobs WHERE job_id='1'").fetchone()[0], "Software Engineer II, Backend Services")

    def test_vanished_job_closes_and_reopens(self):
        fake = FakeBoards()
        scrape.run(self.conn, ROWS, get=fake, workers=1)
        fake.gh["jobs"] = fake.gh["jobs"][1:]
        r = scrape.run(self.conn, ROWS, get=fake, workers=1)
        self.assertEqual(r["closed"], 1)
        self.assertEqual(self.conn.execute("SELECT is_open FROM jobs WHERE job_id='1'").fetchone()[0], 0)
        fake.gh["jobs"].insert(0, gh_job(1, "Software Engineer II, Backend"))
        scrape.run(self.conn, ROWS, get=fake, workers=1)
        self.assertEqual(self.conn.execute("SELECT is_open FROM jobs WHERE job_id='1'").fetchone()[0], 1)

    def test_failed_board_closes_nothing(self):
        fake = FakeBoards()
        scrape.run(self.conn, ROWS, get=fake, workers=1)
        fake.fail.add("greenhouse")
        r = scrape.run(self.conn, ROWS, get=fake, workers=1)
        self.assertEqual((r["boards_failed"], r["closed"]), (1, 0))
        self.assertIn("GhCo", r["errors"][0])

    def test_new_posting_shows_in_new_tab_after_one_run(self):
        """Freshness: a posting added between runs is in the New tab after the next run."""
        fake = FakeBoards()
        scrape.run(self.conn, ROWS, get=fake, workers=1)
        self.assertEqual(web.fetch(self.conn, "new"), [])  # the first run is the baseline, not "new"
        fake.gh["jobs"].append(gh_job(9, "Infrastructure Engineer"))
        r = scrape.run(self.conn, ROWS, get=fake, workers=1)
        self.assertEqual(r["new"], 1)
        self.assertEqual([j["title"] for j in web.fetch(self.conn, "new")], ["Infrastructure Engineer"])

    def test_to_apply_rules(self):
        fake = FakeBoards()
        scrape.run(self.conn, ROWS, get=fake, workers=1)
        got = {j["title"] for j in web.fetch(self.conn, "apply")}
        self.assertNotIn("Senior Software Engineer, Platform", got)  # senior hidden
        self.assertNotIn("Full Stack Engineer", got)                  # Lever max $140k < floor
        self.assertIn("Software Engineer II, Backend", got)

    def test_to_apply_newest_first(self):
        fake = FakeBoards()
        fake.gh["jobs"].append(dict(gh_job(7, "Backend Engineer II"), first_published="2026-12-03T09:00:00-05:00"))
        scrape.run(self.conn, ROWS, get=fake, workers=1)
        posted = [j["posted_at"] for j in web.fetch(self.conn, "apply")]
        self.assertEqual(posted, sorted(posted, reverse=True))
        self.assertEqual(web.fetch(self.conn, "apply")[0]["title"], "Backend Engineer II")


class PayAndScore(unittest.TestCase):
    def test_parse_pay(self):
        self.assertEqual(parse_pay("The range is $150,000 - $190,000 USD"), (150000, 190000))
        self.assertEqual(parse_pay("$100K – $130K • Offers Equity"), (100000, 130000))
        self.assertEqual(parse_pay("NYC: $180,000—$220,000; Austin: $160,000—$200,000"), (160000, 220000))
        self.assertEqual(parse_pay("$45 - $60 per hour"), (None, None))
        self.assertEqual(parse_pay("no numbers"), (None, None))

    def test_score_reasons(self):
        s, reasons, gaps = score({"title": "Software Engineer II, Backend", "location": "New York, NY", "pay_max": 190000,
                                  "description": "Kubernetes and Python"})
        self.assertGreaterEqual(s, 80)
        self.assertIn("New York area", reasons)
        self.assertEqual(gaps, ["Python"])
        low, reasons, _ = score({"title": "Software Engineer", "location": "Remote", "pay_max": 120000, "description": ""})
        self.assertLess(low, config.TO_APPLY_MIN_SCORE)
        self.assertTrue(any("below" in r for r in reasons))


def load(path):
    with open(path) as f:
        return json.load(f)


SAMPLE = os.path.join(HERE, "fixtures", "emails_sample.json")
PRIVATE = lambda name: os.path.join(PRIVATE_DIR, "fixtures", name)  # noqa: E731
norm = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())  # noqa: E731


def evaluate(msgs, known):
    """(wrong, missed_action) for labeled messages: label, company and deadline must all match."""
    known = {k.lower(): k for k in known}
    wrong, missed_action = [], []
    for m in msgs:
        label = emails.classify(m)
        co = emails.company_of(m, known) if label != "ignore" else None
        dl = emails.deadline(m) if label in ("assessment", "next_step", "incomplete") else None
        exp = m["expect"]
        if (label, norm(co), dl) != (exp["label"], norm(exp["company"]), exp["deadline"]):
            wrong.append((m["subject"], label, co, dl))
        if exp["label"] in ("next_step", "assessment") and label not in ("next_step", "assessment"):
            missed_action.append(m["subject"])
    return wrong, missed_action


class EmailChecks(TempDB):
    """Made-up emails (committed) so the rules stay tested without anyone's inbox."""

    def test_search_windows_cover_every_day(self):
        # The Gmail connector returns at most 50 threads and no next page, so the sync searches short windows.
        w = emails.windows("2026-10-19T16:10:40+00:00", "2026-11-30", days=7)
        self.assertEqual(w[0][0], "2026/10/17")  # two days of overlap before the last ingested email
        self.assertEqual(w[-1][1], "2026/12/01")  # before: is exclusive, so the last window includes today
        for (a, b), (c, _) in zip(w, w[1:]):
            self.assertEqual(b, c)  # no gaps between windows
        for a, b in w:
            span = (dt.date(*map(int, b.split("/"))) - dt.date(*map(int, a.split("/")))).days
            self.assertTrue(1 <= span <= 7)
        self.assertEqual(emails.windows("2026-11-30", "2026-11-30"), [("2026/11/28", "2026/12/01")])

    def test_company_sender_confirmation(self):
        m = {"message_id": "c1", "thread_id": "c1", "date": "2026-11-25T23:45:07Z", "sender": "no-reply@brightpath.com",
             "sender_name": "", "subject": "Thank you for applying to Brightpath",
             "body": "Thank you for applying to Brightpath's Software Engineer, Data Platform position! We've received your application."}
        self.assertEqual(emails.classify(m), "applied")
        self.assertEqual(emails.company_of(m, {}), "Brightpath")

    def test_backfill_wordings(self):
        def msg(subject, body, sender="no-reply@us.greenhouse-mail.io"):
            return {"message_id": "w", "thread_id": "w", "date": "2026-11-10T00:00:00Z", "sender": sender,
                    "sender_name": "", "subject": subject, "body": body}
        cases = [
            ("rejected", msg("Important information about your application to Brightpath",
                             "after careful consideration, we've made the decision to not move forward with the interview process at this time.")),
            ("rejected", msg("Thanks for Considering Globex", "Thank you for your interest in the Software Engineer (Req. 2024295). We regret to inform you "
                             "that we won't be moving forward with you. On your profile you can manage your Job Alerts.", "globex@myworkday.com")),
            ("closed", msg("Thank you for your interest in Initech Group", "Thank you for taking the time to apply for the Software Development "
                           "Engineer III role. We appreciate the effort you put into your application, but this role has now been closed.")),
            ("applied", msg("Your application for Software Engineer II, Ads at Brightpath", "We appreciate the time you took to apply for a role "
                            "with us. We are carefully reviewing each application.")),
        ]
        for want, m in cases:
            self.assertEqual(emails.classify(m), want, m["subject"])
        self.assertEqual(emails.role_of(msg("Application for Software Engineer II, Freight Technology received by Team Brightpath!", "")),
                         "Software Engineer II, Freight Technology")
        self.assertEqual(emails.role_of(msg("We've received your application to Brightpath! | Software Engineer", "")), "Software Engineer")

    def test_sample_emails(self):
        msgs = load(SAMPLE)
        wrong, missed = evaluate(msgs, {m["expect"]["company"] for m in msgs if m["expect"]["company"]})
        self.assertEqual((wrong, missed), ([], []))

    def test_sample_ingest(self):
        res = emails.ingest(self.conn, load(SAMPLE))
        st = {r["company"]: r["status"] for r in self.conn.execute("SELECT company, status FROM jobs")}
        self.assertEqual(st["Acme Robotics"], "rejected")       # the later rejection wins over the confirmation
        self.assertEqual(st["Globex"], "next_step")
        self.assertEqual(st["Hooli"], "next_step")              # an invite after the closure email reopens it
        nexts = {j["company"]: j["next_deadline"] for j in web.fetch(self.conn, "next")}
        self.assertEqual(nexts["Globex"], "2026-12-12")
        again = emails.ingest(self.conn, load(SAMPLE))
        self.assertEqual((again["changes"], again["processed"]), ([], 0))  # idempotent
        self.assertTrue(res["changes"])


    def test_workday_sender_names_the_company(self):
        m = {"sender": "vandelayindustries@myworkday.com", "sender_name": "",
             "subject": "Regarding your application to Senior Software Engineer - Platform - JR-2026123 Senior Software Engineer - Platform (Open)",
             "body": "Thank you for your application! If your skill set is a match, Vandelay Industries may contact you."}
        self.assertEqual(emails.company_of(m, {}), "Vandelay Industries")  # not the job title from the subject
        self.assertEqual(emails.role_of(m), "Senior Software Engineer - Platform")

    def test_new_application_after_old_one_closed(self):
        """A confirmation that only names the role in the body must not land on an earlier, finished application."""
        old, _ = scrape.tracked_row(self.conn, "Initech", "Backend Engineer", "2026-10-01T00:00:00+00:00")
        db.set_status(self.conn, old, "closed", "gmail", at="2026-11-01T00:00:00+00:00")
        emails.ingest(self.conn, [{"message_id": "n1", "thread_id": "n1", "date": "2026-12-01T00:00:00Z", "sender": "no-reply@initech.com",
                                   "sender_name": "", "subject": "Thank you for applying to Initech!",
                                   "body": "Thank you for your interest in the Senior Platform Engineer role at Initech."}])
        rows = {r["title"]: r["status"] for r in self.conn.execute("SELECT title, status FROM jobs WHERE company='Initech'")}
        self.assertEqual(rows, {"Backend Engineer": "closed", "Senior Platform Engineer": "applied"})


@unittest.skipUnless(os.path.exists(PRIVATE("expected_statuses.json")), "no private data folder")
class PrivateDataChecks(TempDB):
    """Your real (redacted) emails and the statuses you expect, read from the data folder, never from the repo."""

    def test_labeled_threads(self):
        """Email status: all but one right, and 0 missed next steps."""
        wrong, missed = evaluate(load(PRIVATE("emails_labeled.json")), load(PRIVATE("known_companies.json")))
        self.assertLessEqual(len(wrong), 1, wrong)
        self.assertEqual(missed, [])

    def test_holdout_threads(self):
        wrong, missed = evaluate(load(PRIVATE("emails_holdout.json")), load(PRIVATE("known_companies.json")))
        self.assertLessEqual(len(wrong), 1, wrong)
        self.assertEqual(missed, [])

    def test_deadlines_exact(self):
        for m in load(PRIVATE("emails_labeled.json")):
            if m["expect"]["deadline"]:
                self.assertEqual(emails.deadline(m), m["expect"]["deadline"], m["subject"])

    def test_seed_then_gmail(self):
        exp = load(PRIVATE("expected_statuses.json"))
        msgs = load(PRIVATE("emails_labeled.json")) + load(PRIVATE("emails_holdout.json"))
        scrape.seed_applications(self.conn, os.path.join(PRIVATE_DIR, "applications.csv"))
        res = emails.ingest(self.conn, msgs)
        st = lambda co: {r["title"]: r["status"] for r in self.conn.execute("SELECT title, status FROM jobs WHERE company=?", (co,))}  # noqa: E731
        for co, title, status in exp["statuses"]:
            self.assertEqual(st(co).get(title), status, (co, title))
        for co, status in exp["all_roles_status"]:
            self.assertEqual(set(st(co).values()), {status}, co)
        nexts = {j["company"] for j in web.fetch(self.conn, "next")}
        self.assertTrue(set(exp["next_tab_includes"]) <= nexts, nexts)
        applied = {j["company"] for j in web.fetch(self.conn, "applied")}
        self.assertTrue(set(exp["applied_tab_includes"]) <= applied, applied)
        again = emails.ingest(self.conn, msgs)
        self.assertEqual((again["changes"], again["processed"]), ([], 0))
        self.assertGreaterEqual(len(res["changes"]), exp["min_changes"])


class SeedChecks(TempDB):
    def test_seed_logs_applied_date(self):
        path = os.path.join(self.dir.name, "apps.csv")
        with open(path, "w") as f:
            f.write("company,role,job_id,applied,ats,status,status_date,gmail_thread,notes\nGlobex,Backend Engineer,,2026-10-17,Ashby,Rejected,2026-10-30,,\n")
        scrape.seed_applications(self.conn, path)
        scrape.seed_applications(self.conn, path)  # safe to repeat
        self.assertEqual(web.applied_history(self.conn)["globex"], (1, "2026-10-17T12:00:00+00:00"))


PUBLIC_DNS = lambda host, port: [(None, None, None, None, ("93.184.216.34", 0))]  # noqa: E731


class FakeWeb:
    """Network stand-in for tracker.link: JSON APIs and HTML pages by URL substring."""

    def __init__(self):
        self.json = {
            "boards-api.greenhouse.io/v1/boards/ghco/jobs/77": dict(gh_job(77, "Backend Engineer II", loc="New York, NY", content="<p>Go and Java.</p>"),
                                                                     company_name="GhCo Inc", pay_input_ranges=[{"min_cents": 16000000, "max_cents": 21000000, "currency_type": "USD"}]),
            "api.lever.co/v0/postings/levco/": lever_job("l1", "Full Stack Engineer"),
            "posting-api/job-board/ashco": {"jobs": [ashby_job("a1", "Product Engineer")]},
            "myworkdayjobs.com/wday/cxs/initech/External/job/Austin/Platform-Engineer_R123": {"jobPostingInfo": {
                "title": "Platform Engineer", "location": "Austin, TX", "startDate": "2026-12-01", "jobReqId": "R123",
                "externalUrl": "https://initech.wd5.myworkdayjobs.com/External/job/Austin/Platform-Engineer_R123",
                "jobDescription": "<p>Pay: $140,000 - $175,000 a year. Kubernetes.</p>", "remoteType": "Hybrid"}},
        }
        ld = {"@context": "https://schema.org", "@type": "JobPosting", "title": "Security Engineer", "datePosted": "2026-11-30",
              "hiringOrganization": {"@type": "Organization", "name": "Globex"}, "description": "<p>Detection and response.</p>",
              "jobLocation": {"@type": "Place", "address": {"addressLocality": "New York", "addressRegion": "NY"}},
              "baseSalary": {"@type": "MonetaryAmount", "currency": "USD", "value": {"minValue": 150000, "maxValue": 190000, "unitText": "YEAR"}}}
        self.html = {"careers.globex.example/jobs/9": f'<html><script type="application/ld+json">{json.dumps(ld)}</script></html>',
                     "jobs.lever.co/levco/": "<title>LevCo - Full Stack Engineer</title>",
                     "jobs.ashbyhq.com/ashco/a1": '<script type="application/ld+json">{"@type":"JobPosting","title":"Product Engineer","hiringOrganization":{"name":"AshCo"}}</script>'}

    def get(self, url):
        return next((copy.deepcopy(v) for k, v in self.json.items() if k in url), None)

    def get_text(self, url):
        return next((v for k, v in self.html.items() if k in url), None)


class LinkChecks(TempDB):
    def setUp(self):
        super().setUp()
        scrape.run(self.conn, ROWS, get=FakeBoards(), workers=1)
        self.web = FakeWeb()

    def add(self, url, status="applied"):
        from tracker import link
        return link.add_link(self.conn, url, status, get=self.web.get, get_text=self.web.get_text, resolve=PUBLIC_DNS)

    def test_greenhouse_link_fills_details(self):
        r = self.add("https://job-boards.greenhouse.io/ghco/jobs/77")
        self.assertEqual((r["company"], r["title"], r["location"], r["pay_min"], r["pay_max"], r["status"]),
                         ("GhCo", "Backend Engineer II", "New York, NY", 160000, 210000, "applied"))  # the tracker's spelling of the company
        self.assertEqual(web.applied_history(self.conn)["ghco"][0], 1)

    def test_known_job_is_updated_not_duplicated(self):
        n = self.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        r = self.add("https://jobs.lever.co/levco/l1", "shortlisted")
        self.assertTrue(r["existed"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], n)
        self.assertEqual((r["company"], r["status"], r["pay_max"]), ("LevCo", "shortlisted", 140000))

    def test_ashby_workday_and_career_page(self):
        self.assertEqual(self.add("https://jobs.ashbyhq.com/AshCo/a1")["company"], "AshCo")
        w = self.add("https://initech.wd5.myworkdayjobs.com/en-US/External/job/Austin/Platform-Engineer_R123")
        self.assertEqual((w["company"], w["title"], w["location"], w["pay_max"]), ("Initech", "Platform Engineer", "Austin, TX", 175000))
        g = self.add("https://careers.globex.example/jobs/9")
        self.assertEqual((g["company"], g["title"], g["location"], g["pay_min"], g["posted_at"][:10]),
                         ("Globex", "Security Engineer", "New York, NY", 150000, "2026-11-30"))

    def test_merges_email_only_application(self):
        """An application known only from email takes on the posting's details and keeps its history."""
        jid, _ = scrape.tracked_row(self.conn, "Globex", "Security Engineer", "2026-11-20T00:00:00+00:00")
        db.set_status(self.conn, jid, "next_step", "gmail", at="2026-11-29T00:00:00+00:00", next_action="Schedule the call")
        r = self.add("https://careers.globex.example/jobs/9")
        self.assertTrue(r["merged"])
        self.assertEqual(r["status"], "next_step")  # a later step is never undone
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM jobs WHERE ats='tracked'").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM status_log WHERE job=?", (r["id"],)).fetchone()[0], 1)

    def test_refuses_linkedin_and_local_addresses(self):
        from tracker import link
        with self.assertRaises(ValueError):
            self.add("https://www.linkedin.com/jobs/view/123")
        with self.assertRaises(ValueError):
            link.add_link(self.conn, "http://router.lan/x", get=self.web.get, get_text=self.web.get_text,
                          resolve=lambda h, p: [(None, None, None, None, ("192.168.1.1", 0))])
        with self.assertRaises(ValueError):
            self.add("file:///etc/passwd")

    def test_unreadable_posting_still_saved(self):
        r = self.add("https://careers.unknown.example/job/5")
        self.assertEqual((r["details"], r["title"], r["status"]), (False, "(role unknown)", "applied"))


class GmailSyncChecks(TempDB):
    def test_claude_gets_only_read_tools(self):
        from tracker import gmail_sync as g
        argv = g.claude_argv("x")
        self.assertNotIn("--tools", argv)  # `--tools ""` also hides the Gmail connector
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")  # anything not allowed below is refused
        allowed = argv[argv.index("--allowedTools") + 1].split(",")
        self.assertEqual(sorted(allowed), sorted(["ToolSearch", g.PREFIX + "get_thread", g.PREFIX + "search_threads"]))
        denied = argv[argv.index("--disallowedTools") + 1].split(",")
        for t in ("Bash", "Read", "Write", "Edit", "WebFetch", "WebSearch", "Task", "Agent"):
            self.assertIn(t, denied)  # no shell, no files, no web, no subagents
        for t in ("send_message", "reply", "forward", "create_draft", "trash_thread", "label_message", "update_message_labels"):
            self.assertIn(g.PREFIX + t, denied)

    def test_retries_when_gmail_tools_not_loaded_yet(self):
        from tracker import gmail_sync as g
        answers = [g.NO_TOOLS, '<invoke name="ToolSearch">\n<parameter name="query">gmail</parameter>\n</invoke>', '<json>["m1"]</json>']
        self.assertEqual(list(g.list_ids([("2026/12/01", "2026/12/05")], lambda p: answers.pop(0))), ["m1"])
        with self.assertRaises(g.SyncError) as ctx:
            g.list_ids([("2026/12/01", "2026/12/05")], lambda p: g.NO_TOOLS)
        self.assertIn("couldn't reach Gmail", str(ctx.exception))

    def test_sync_reads_only_unseen_messages(self):
        from tracker import gmail_sync as g
        emails.ingest(self.conn, [{"message_id": "old", "thread_id": "old", "date": "2026-11-20T00:00:00Z", "sender": "a@b.com",
                                   "sender_name": "", "subject": "hello", "body": ""}])
        asked = []

        def ask(prompt):
            asked.append(prompt)
            if "search_threads" in prompt and "Windows" in prompt:
                return 'Done. <json>["old", "n1"]</json>'
            return ('<json>[{"message_id": "n1", "thread_id": "n1", "date": "2026-11-25T23:45:07Z", "sender": "no-reply@brightpath.com", '
                    '"sender_name": "", "subject": "Thank you for applying to Brightpath", "body": "Thank you for applying to '
                    'Brightpath\'s Data Engineer position!"}, {"message_id": "not-asked", "subject": "x"}]</json>')
        res = g.sync(self.conn, ask=ask)
        self.assertEqual((res["found"], res["new"], res["processed"]), (2, 1, 1))
        self.assertIn("n1", asked[1])
        self.assertNotIn("\nold", asked[1])  # already-ingested messages are never read again
        self.assertEqual(self.conn.execute("SELECT label FROM emails WHERE message_id='n1'").fetchone()[0], "applied")
        self.assertIsNone(self.conn.execute("SELECT 1 FROM emails WHERE message_id='not-asked'").fetchone())

    def test_reads_threads_by_thread_id_and_drops_unreadable(self):
        from tracker import gmail_sync as g
        asked = []

        def ask(prompt):
            asked.append(prompt)
            if "Windows" in prompt:
                return '<json>[["m2", "t1"], ["m3", "m3"]]</json>'
            return ('<json>[{"message_id": "m2", "thread_id": "t1", "date": "2026-12-01T10:00:00Z", "sender": "no-reply@initech.com", '
                    '"sender_name": "", "subject": "Thank you for applying to Initech", "body": ""}, '
                    '{"message_id": "m3", "thread_id": "m3", "date": null, "sender": null, "subject": null, "body": null}]</json>')
        res = g.sync(self.conn, ask=ask, since="2026-11-30")
        self.assertIn("m2 t1", asked[1])  # the thread is opened by its own id, not the message id
        self.assertEqual((res["found"], res["new"], res["processed"]), (2, 2, 1))
        self.assertIsNone(self.conn.execute("SELECT 1 FROM emails WHERE message_id='m3'").fetchone())  # retried next sync

    def test_not_signed_in_is_explained(self):
        from tracker import gmail_sync as g
        with self.assertRaises(g.SyncError):
            g.extract_json("no json here")


class RepoChecks(unittest.TestCase):
    def test_guard_blocks_data_files_and_terms(self):
        from tools.check_private import check
        bad = check([("applications.csv", "x"), ("sub/tracker.db", ""), ("README.md", "Hi from Jane Doe at Initech")], {"Jane Doe", "Initech"})
        self.assertEqual(len(bad), 4, bad)
        self.assertEqual(check([("example/prefs.json", "{}"), ("a.py", "initech-sdk and Initechs")], {"Initech"}), [])

    def test_allow_list_exempts_common_words(self):
        from tools import check_private
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "private_terms.txt"), "w") as f:
                f.write("Initech\nCompose\n")
            with open(os.path.join(d, "private_allow.txt"), "w") as f:
                f.write("# tool names\nCompose\n")
            self.assertEqual(check_private.private_terms(d), {"Initech"})

    def test_repo_has_no_personal_data(self):
        """Nothing tracked by git names you or a company you applied to (terms come from your data folder)."""
        from tools import check_private
        terms = check_private.private_terms(PRIVATE_DIR)
        if not terms:
            self.skipTest("no private data folder")
        self.assertEqual(check_private.check(check_private.files(False), terms), [])


class WebChecks(TempDB):
    def setUp(self):
        super().setUp()
        scrape.run(self.conn, ROWS, get=FakeBoards(), workers=1)
        self.srv = web.serve(port=0, db_path=self.path)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def req(self, path, data=None, headers=None):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers or {})
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, resp.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_listens_on_localhost_only(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")

    def test_pages_render(self):
        for tab, _ in web.TABS:
            code, body = self.req(f"/?tab={tab}")
            self.assertEqual(code, 200, tab)
        body = self.req("/?tab=apply")[1]
        self.assertIn("Software Engineer II, Backend", body)
        self.assertIn('id="posted"', body)  # date-posted filter
        self.assertIn('<option value="recent">Newest posted</option>', body)
        self.assertRegex(body, r'data-posted="\d{13}" data-score="\d+"')  # every board job carries its posting time

    def test_status_change_needs_header(self):
        jid = self.conn.execute("SELECT id FROM jobs LIMIT 1").fetchone()[0]
        body = json.dumps({"id": jid, "status": "applied"}).encode()
        self.assertEqual(self.req("/api/status", body, {"Content-Type": "application/json"})[0], 403)
        self.assertEqual(self.req("/api/status", body, {"Content-Type": "application/json", "X-Tracker": "1"})[0], 200)
        self.assertEqual(db.connect(self.path).execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()[0], "applied")
        self.assertEqual(self.req("/api/status", json.dumps({"id": jid, "status": "bogus"}).encode(), {"X-Tracker": "1"})[0], 400)

    def test_run_buttons_start_background_tasks(self):
        started = []
        web.Handler.spawn = staticmethod(lambda argv, env: started.append(argv) or (0, ""))
        try:
            h = {"Content-Type": "application/json", "X-Tracker": "1"}
            self.assertEqual(self.req("/api/run", json.dumps({"task": "boards"}).encode(), {"Content-Type": "application/json"})[0], 403)
            self.assertEqual(self.req("/api/run", json.dumps({"task": "boards"}).encode(), h)[0], 202)
            self.assertEqual(self.req("/api/run", json.dumps({"task": "email"}).encode(), h)[0], 202)
            self.assertEqual(self.req("/api/run", json.dumps({"task": "rm -rf"}).encode(), h)[0], 400)
            for _ in range(50):
                if len(started) == 2:
                    break
                time.sleep(0.02)
            self.assertIn(["-m", "tracker.scrape", "--force"], [a[1:] for a in started])
            self.assertIn(["-m", "tracker.gmail_sync"], [a[1:] for a in started])
        finally:
            web.Handler.spawn = None
        body = self.req("/")[1]
        self.assertIn('data-task="boards"', body)
        self.assertIn('data-task="email"', body)

    def test_state_reports_latest_runs_for_auto_reload(self):
        code, body = self.req("/api/state")
        st = json.loads(body)
        last = self.conn.execute("SELECT MAX(id) FROM runs WHERE kind='scrape' AND finished_at IS NOT NULL").fetchone()[0]
        self.assertEqual((code, st["scrape_run"]), (200, last))
        self.assertIn(f'data-scrape-run="{last}"', self.req("/")[1])  # the page compares this with /api/state and reloads
        self.assertFalse(st["tasks"]["boards"]["running"])
        self.conn.execute("INSERT INTO runs (kind, started_at, finished_at) VALUES ('email', '2026-12-01', '2026-12-01')")
        ok_run = self.conn.execute("SELECT MAX(id) FROM runs").fetchone()[0]
        self.conn.execute("INSERT INTO runs (kind, started_at, finished_at, errors) VALUES ('email', '2026-12-02', '2026-12-02', 'not signed in')")
        self.conn.commit()
        self.assertEqual(json.loads(self.req("/api/state")[1])["email_run"], ok_run)  # a failed sync doesn't reload the page

    def mark(self, job_id, *steps):
        jid = self.conn.execute("SELECT id FROM jobs WHERE job_id=?", (job_id,)).fetchone()[0]
        for status, at in steps:
            db.set_status(self.conn, jid, status, "test", at=at)
        self.conn.commit()

    def test_applied_count_and_last_date(self):
        """Each application counts once, dated when you applied (not when it was rejected)."""
        self.mark("1", ("applied", "2026-11-20T10:00:00+00:00"))
        self.mark("5", ("applied", "2026-11-25T10:00:00+00:00"), ("rejected", "2026-11-28T10:00:00+00:00"))
        self.assertEqual(web.applied_history(self.conn)["ghco"], (2, "2026-11-25T10:00:00+00:00"))
        self.assertNotIn("ashco", web.applied_history(self.conn))
        body = self.req("/?tab=all")[1]
        self.assertIn("applied 2× · last Nov 25", body)        # on GhCo's other open job
        self.assertIn("rejected you Nov 28", body)

    def test_company_page(self):
        self.mark("1", ("applied", "2026-11-20T10:00:00+00:00"))
        self.assertIn('href="/?company=GhCo"', self.req("/?tab=apply")[1])
        code, body = self.req("/?company=ghco")                 # any capitalization
        self.assertEqual(code, 200)
        self.assertIn("<h2>GhCo</h2>", body)
        self.assertIn("3 open positions · applied 1× · last Nov 20", body)
        for t in ("Software Engineer II, Backend", "Senior Software Engineer, Platform", "Security Engineer"):
            self.assertIn(t, body)
        self.assertNotIn("Product Engineer", body)              # another company's job
        self.assertIn("Your applications", body)
        self.assertIn("No matching open positions", self.req("/?company=Nobody%20Inc")[1])

    def test_add_endpoint(self):
        web.Handler.add_link = lambda conn, url, status: {"id": 1, "company": "GhCo", "url": url, "status": status}
        try:
            body = json.dumps({"url": "https://x.example/1", "status": "applied"}).encode()
            self.assertEqual(self.req("/api/add", body, {"Content-Type": "application/json"})[0], 403)  # needs the page's header
            code, out = self.req("/api/add", body, {"Content-Type": "application/json", "X-Tracker": "1"})
            self.assertEqual((code, json.loads(out)["company"]), (200, "GhCo"))
            self.assertEqual(self.req("/api/add", json.dumps({"url": "x", "status": "offer"}).encode(), {"X-Tracker": "1"})[0], 400)
        finally:
            web.Handler.add_link = None
        self.assertIn('id="add-url"', self.req("/?tab=apply")[1])

    def test_rejects_foreign_host_header(self):
        self.assertEqual(self.req("/", headers={"Host": "evil.example:8765"})[0], 403)

    def test_page_fast_with_5000_jobs(self):
        """Speed: the To apply page renders in under 500 ms with 5,000 jobs stored."""
        rows = [("greenhouse", "big", str(10000 + i), f"Co{i % 300}", "Startup", f"Software Engineer II, Backend {i}", "New York, NY",
                 "https://example.com", "2026-12-01T00:00:00+00:00", 160000, 200000, 70 + i % 30, '["backend/infra","New York area"]', "[]",
                 "2026-12-01T00:00:00+00:00", "2026-12-01T00:00:00+00:00") for i in range(5000)]
        self.conn.executemany("INSERT INTO jobs (ats, board, job_id, company, tier, title, location, url, posted_at, pay_min, pay_max, score, reasons, gaps, "
                              "first_seen_at, last_seen_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        self.conn.commit()
        self.req("/?tab=apply")
        t = time.perf_counter()
        code, _ = self.req("/?tab=apply")
        ms = (time.perf_counter() - t) * 1000
        self.assertEqual(code, 200)
        self.assertLess(ms, 500, f"{ms:.0f} ms")


if __name__ == "__main__":
    unittest.main()
