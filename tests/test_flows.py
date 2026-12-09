"""End-to-end checks of the acceptance criteria (AC-1 .. AC-8) through the real
web routes and API, using a fresh temporary database with the demo data.

Run:  python -m unittest discover tests -v
"""
import io
import os
import sqlite3
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_tmp = tempfile.mkdtemp()
os.environ["TASKMATE_DB"] = os.path.join(_tmp, "test.db")
os.environ["TASKMATE_TESTING"] = "1"
os.environ.pop("GEMINI_API_KEY", None)

import db  # noqa: E402
import services as S  # noqa: E402

S.UPLOAD_DIR = os.path.join(_tmp, "uploads")
import app as webapp  # noqa: E402  (auto-seeds the demo data into the temp DB)

NOA, OMAR, LIOR, YAEL = 1, 2, 3, 4
GLOW, DS = 1, 2


class Flow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import seed
        seed.main()  # fresh demo data for this test class
        cls.c = webapp.app.test_client()

    def as_user(self, uid):
        with self.c.session_transaction() as s:
            s.clear()
            s["uid"] = uid

    def act(self, pid, action, **data):
        r = self.c.post(f"/api/p/{pid}/act", data={"action": action, **data},
                        content_type="multipart/form-data")
        return r.status_code, r.get_json()

    def con(self):
        return db.connect()

    def task(self, tid):
        con = self.con()
        t = con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        con.close()
        return t

    def clock(self, step):
        self.c.post("/demo/clock", data={"step": step, "next": "/"})


class T1_Setup(Flow):
    def test_signup_project_invite_join(self):  # AC-1 a, b
        self.c.get("/logout")
        r = self.c.post("/signup", data={"name": "Test Student", "email": "t@example.com", "password": "secret1"})
        self.assertEqual(r.status_code, 302)
        r = self.c.post("/projects/new", data={"title": "Test project", "brief": "b", "deliverables": "Report\nDemo",
                                               "deadline": "2099-01-01"})
        self.assertEqual(r.status_code, 302)
        con = self.con()
        pid, token = con.execute("SELECT id, join_token FROM projects WHERE title='Test project'").fetchone()
        con.close()
        self.assertIn(f"/join/{token}".encode(), self.c.get(f"/p/{pid}/plan").data, "share card shows the team link")
        self.c.get("/logout")
        r = self.c.get(f"/join/{token}")
        self.assertIn("/signup", r.headers["Location"])
        self.c.post("/signup", data={"name": "Friend", "email": "friend@example.com", "password": "secret1",
                                     "invite": token})
        r = self.c.get(f"/join/{token}")
        con = self.con()
        self.assertEqual(con.execute("SELECT COUNT(*) FROM members WHERE project_id=?", (pid,)).fetchone()[0], 2)
        con.close()

    def test_cv_upload_is_the_profile(self):  # AC-1 c (team change: CV instead of form)
        self.as_user(YAEL)
        cv_text = b"Nursing student. Patient education workshop, public speaking. Excel and statistics. Literature review."
        r = self.c.post(f"/p/{DS}/skills/cv", data={"cv": (io.BytesIO(cv_text), "yael-nursing.txt")},
                        content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"What TaskMate found", r.data)
        con = self.con()
        m = con.execute("SELECT skills FROM members WHERE project_id=? AND user_id=?", (DS, YAEL)).fetchone()
        prof = __import__("json").loads(m["skills"])
        self.assertGreater(prof["Presentation"], 1)
        self.assertGreater(prof["Data & Analysis"], 1)
        f = con.execute("SELECT * FROM files WHERE project_id=? AND owner_id=? AND kind='cv'", (DS, YAEL)).fetchone()
        con.close()
        self.assertEqual(self.c.get(f"/files/{f['id']}").status_code, 200, "owner can open own CV")
        self.as_user(NOA)
        self.assertEqual(self.c.get(f"/files/{f['id']}").status_code, 403, "teammates cannot open a CV")
        # empty or unsupported CVs are refused
        self.as_user(YAEL)
        r = self.c.post(f"/p/{DS}/skills/cv", data={"cv": (io.BytesIO(b""), "cv.pdf")},
                        content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"empty", r.data)
        r = self.c.post(f"/p/{DS}/skills/cv", data={"cv": (io.BytesIO(b"x"), "cv.exe")},
                        content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"PDF, DOCX or TXT", r.data)

    def test_cv_pdf_and_docx(self):
        import cv
        from reportlab.pdfgen import canvas
        buf = io.BytesIO()
        c = canvas.Canvas(buf)
        c.drawString(72, 720, "Law student. Legal research, writing briefs, debate and public speaking, editor.")
        c.save()

        class F:
            def __init__(self, name, data):
                self.filename, self._d = name, data

            def read(self):
                return self._d
        text = cv.extract_text(F("cv.pdf", buf.getvalue()))
        self.assertIn("Law student", text)
        import docx
        d = docx.Document()
        d.add_paragraph("Marketing student. Canva, graphic design, event planning, project management.")
        b2 = io.BytesIO()
        d.save(b2)
        ratings, _ = cv.suggest(cv.extract_text(F("cv.docx", b2.getvalue())))
        self.assertGreater(ratings["Design & Visuals"], 1)
        self.assertGreater(ratings["Organization & Planning"], 1)


class T2_Plan(Flow):
    def setUp(self):
        self._demo_enabled = webapp.app.config["DEMO"]
        webapp.app.config["DEMO"] = False

    def tearDown(self):
        webapp.app.config["DEMO"] = self._demo_enabled

    def test_generate_confirm_lock(self):  # AC-2 a/d, AC-3 a/b/d
        self.as_user(OMAR)
        code, j = self.act(DS, "generate")
        self.assertTrue(j["ok"], "any member with a CV can generate (C4)")
        self.as_user(NOA)
        code, j = self.act(DS, "generate")
        self.assertTrue(j["ok"], "and regenerate")
        con = self.con()
        ts = con.execute("SELECT * FROM tasks WHERE project_id=?", (DS,)).fetchall()
        con.close()
        self.assertTrue(5 <= len(ts) <= 30)
        self.assertTrue(all(1 <= t["weight"] <= 10 and t["skill"] in S.SKILLS for t in ts))
        owners_1 = {t["id"]: t["owner_id"] for t in ts}
        self.act(DS, "assign")
        con = self.con()
        owners_2 = {t["id"]: t["owner_id"] for t in con.execute("SELECT * FROM tasks WHERE project_id=?", (DS,))}
        con.close()
        self.assertEqual(owners_1, owners_2, "same draft -> same assignment")
        # lock disabled until all confirm
        code, j = self.act(DS, "lock")
        self.assertEqual(code, 403)
        for uid in (NOA, OMAR, LIOR):
            self.as_user(uid)
            self.assertTrue(self.act(DS, "confirm_weights")[1]["ok"])
        # an edit resets confirmations (BR-5)
        self.as_user(YAEL)
        t0 = ts[0]
        self.act(DS, "edit_draft", task=t0["id"], title=t0["title"], skill=t0["skill"],
                 weight=str(t0["weight"] % 10 + 1), due=t0["due"])
        con = self.con()
        self.assertEqual(len(S.confirmed_ids(con, DS)), 0)
        con.close()
        self.act(DS, "assign")
        for uid in (NOA, OMAR, LIOR, YAEL):
            self.as_user(uid)
            self.act(DS, "confirm_weights")
        con = self.con()
        p = S.project(con, DS)
        self.assertEqual(p["status"], "locked", "the last confirmation agrees the part automatically (C6)")
        self.assertEqual(con.execute("SELECT COUNT(*) FROM tasks WHERE project_id=? AND agreed=0", (DS,)).fetchone()[0], 0)
        con.close()
        # AC-3 e: after lock, weights change only with everyone
        code, j = self.act(DS, "edit_draft", task=t0["id"], title="x", skill=t0["skill"], weight="2", due=t0["due"])
        self.assertEqual(code, 403)

    def test_manual_mode_and_ai_privacy(self):  # AC-2 b/c
        import ai_planner
        payload = ai_planner.build_payload("brief", "Report", [{"Research": 3}])
        text = str(payload)
        for name in ("Noa", "noa@", "Omar", "Lior", "Yael"):
            self.assertNotIn(name, text)
        os.environ["GEMINI_API_KEY"] = "invalid-key-for-test"
        try:
            self.as_user(NOA)
            con = self.con()
            pid = S.create_project(con, NOA, "AI fail test", "b", "Report", "2099-01-01")
            S.save_skills(con, pid, NOA, {s: 3 for s in S.SKILLS})
            con.close()
            code, j = self.act(pid, "generate")
            self.assertFalse(j["ok"])
            self.assertTrue(j.get("ai_failed"))
            con = self.con()
            p = con.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
            con.close()
            self.assertEqual(p["deliverables"], "Report", "brief and deliverables kept")
            code, j = self.act(pid, "add_task", title="Manual task", skill="Writing", weight="4", due="2098-12-01")
            self.assertTrue(j["ok"], "manual mode works")
        finally:
            os.environ.pop("GEMINI_API_KEY", None)

    def test_schema_validation(self):
        import ai_planner
        with self.assertRaises(ai_planner.PlannerError):
            ai_planner.validate([{"title": "x", "weight": 11, "skill": "Writing"}] * 6)
        with self.assertRaises(ai_planner.PlannerError):
            ai_planner.validate([{"title": "x", "weight": 3, "skill": "Writing"}] * 3)


class T3_Work(Flow):
    def test_board_rules(self):  # AC-4, AC-6
        con = self.con()
        todo = con.execute("SELECT * FROM tasks WHERE project_id=? AND stage='todo' AND owner_id=?",
                           (GLOW, OMAR)).fetchone()
        con.close()
        # AC-4 b: nobody changes a teammate's task, even through the API
        self.as_user(NOA)
        for action in ("start", "reject", "edit_own"):
            code, j = self.act(GLOW, action, task=todo["id"], title="hack", description="", due=todo["due"])
            self.assertEqual(code, 403, action)
        # owner starts
        self.as_user(OMAR)
        self.assertTrue(self.act(GLOW, "start", task=todo["id"])[1]["ok"])
        # AC-6 b: empty, wrong type and oversized files refused
        for name, data, msg in [("a.pdf", b"", "empty"), ("a.exe", b"x", "Unsupported"),
                                ("big.pdf", b"x" * (10 * 1024 * 1024 + 1), "10 MB")]:
            r = self.c.post(f"/api/p/{GLOW}/act", data={"action": "upload", "task": str(todo["id"]),
                                                        "file": (io.BytesIO(data), name)},
                            content_type="multipart/form-data")
            self.assertFalse(r.get_json()["ok"])
            self.assertIn(msg, r.get_json()["error"])
        # C7: a thin file -> the AI has not enough information -> confirmed because not empty
        r = self.c.post(f"/api/p/{GLOW}/act", data={"action": "upload", "task": str(todo["id"]),
                                                    "file": (io.BytesIO(b"real work"), "screen.txt")},
                        content_type="multipart/form-data")
        j = r.get_json()
        self.assertTrue(j["ok"])
        self.assertFalse(j["review"]["enough_info"])
        self.assertEqual(self.task(todo["id"])["stage"], "done")
        self.assertEqual(self.task(todo["id"])["ai_confirmed"], 1)
        # owner cannot overrule their own task; a teammate can, with a comment
        self.assertEqual(self.act(GLOW, "send_back", task=todo["id"], comment="no")[0], 403)
        self.as_user(LIOR)
        self.assertEqual(self.act(GLOW, "send_back", task=todo["id"], comment="")[0], 403)
        self.assertTrue(self.act(GLOW, "send_back", task=todo["id"], comment="Add the error states")[1]["ok"])
        self.assertEqual(self.task(todo["id"])["stage"], "in_progress")
        # a long file that is not about the task -> the AI flags it, stays Submitted
        self.as_user(OMAR)
        off_topic = ("Meeting notes about the colour of the slides and who brings the laptop. " * 12).encode()
        r = self.c.post(f"/api/p/{GLOW}/act", data={"action": "upload", "task": str(todo["id"]),
                                                    "file": (io.BytesIO(off_topic), "notes.txt")},
                        content_type="multipart/form-data")
        self.assertEqual(r.get_json()["review"]["decision"], "needs_work")
        self.assertEqual(self.task(todo["id"])["stage"], "submitted")
        # AC-6 c: owner cannot confirm own task; a teammate can overrule the AI and confirm
        self.assertEqual(self.act(GLOW, "confirm_task", task=todo["id"])[0], 403)
        self.as_user(YAEL)
        self.assertTrue(self.act(GLOW, "confirm_task", task=todo["id"])[1]["ok"])
        self.assertEqual(self.task(todo["id"])["stage"], "done")

    def test_file_permissions(self):  # AC-6 f
        self.as_user(NOA)
        con = self.con()
        f = con.execute("SELECT * FROM files WHERE owner_id=? AND kind='work'", (OMAR,)).fetchone()
        con.close()
        self.assertEqual(self.c.get(f"/files/{f['id']}").status_code, 200, "teammate can view")
        self.c.get("/logout")
        r = self.c.post("/signup", data={"name": "Outsider", "email": "out@example.com", "password": "secret1"})
        self.assertEqual(self.c.get(f"/files/{f['id']}").status_code, 403, "non-member cannot")

    def test_reject_and_claim(self):  # AC-4 a
        con = self.con()
        t = con.execute("SELECT * FROM tasks WHERE project_id=? AND stage='todo' AND owner_id=?",
                        (GLOW, YAEL)).fetchone()
        con.close()
        self.as_user(YAEL)
        self.assertTrue(self.act(GLOW, "reject", task=t["id"])[1]["ok"])
        self.assertIsNone(self.task(t["id"])["owner_id"])
        self.as_user(LIOR)
        self.assertTrue(self.act(GLOW, "claim", task=t["id"])[1]["ok"])
        self.assertEqual(self.task(t["id"])["owner_id"], LIOR)


class T4_TradesAndTime(Flow):
    def test_trade_accept_and_expiry(self):  # AC-4 c/d, AC-6 e, AC-8 a
        con = self.con()
        tr = con.execute("SELECT * FROM trades WHERE status='pending'").fetchone()
        con.close()
        off_owner = self.task(tr["offered_task"])["owner_id"]
        self.as_user(tr["from_user"])
        self.assertEqual(self.act(GLOW, "accept_trade", trade=tr["id"])[0], 403, "only the receiver answers")
        self.assertEqual(self.task(tr["offered_task"])["owner_id"], off_owner, "nothing changes before accept")
        self.as_user(tr["to_user"])
        self.assertTrue(self.act(GLOW, "accept_trade", trade=tr["id"])[1]["ok"])
        self.assertEqual(self.task(tr["offered_task"])["owner_id"], tr["to_user"])
        self.assertEqual(self.task(tr["requested_task"])["owner_id"], tr["from_user"])
        # new trade, then 24 h pass -> expired, owners unchanged
        con = self.con()
        mine = con.execute("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND stage IN ('todo','in_progress')",
                           (GLOW, YAEL)).fetchone()
        con.close()
        self.as_user(YAEL)
        self.assertTrue(self.act(GLOW, "propose_trade", task=mine["id"], to_user=str(NOA))[1]["ok"])
        self.clock("24")
        self.c.get(f"/p/{GLOW}/tasks")
        con = self.con()
        st = con.execute("SELECT status FROM trades ORDER BY id DESC").fetchone()["status"]
        con.close()
        self.assertEqual(st, "expired")
        self.assertEqual(self.task(mine["id"])["owner_id"], YAEL)
        # 48 h after submission -> auto-confirmed
        con = self.con()
        sub = con.execute("SELECT * FROM tasks WHERE stage='submitted' AND project_id=?", (GLOW,)).fetchone()
        con.close()
        self.clock("48")
        self.c.get(f"/p/{GLOW}/tasks")
        t = self.task(sub["id"])
        self.assertEqual((t["stage"], t["auto_confirmed"]), ("done", 1))
        self.clock("reset")

    def test_reminders(self):  # AC-8 a
        con = self.con()
        rem = S.reminders(con, GLOW, NOA)
        con.close()
        self.assertTrue(any(r["level"] == "12h" for r in rem))


class T5_RecordsAndReport(Flow):
    def test_audit_log_cannot_change(self):  # AC-5 b
        con = self.con()
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute("UPDATE audit SET action='x' WHERE id=1")
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute("DELETE FROM audit")
        con.close()

    def test_every_action_logged(self):  # AC-5 a
        con = self.con()
        actions = {r["action"] for r in con.execute("SELECT action FROM audit")}
        con.close()
        for a in ("plan_locked", "weights_confirmed", "stage_changed", "ai_confirmed", "ai_needs_work", "task_sent_back",
                  "trade_proposed", "file_uploaded", "owners_assigned"):
            self.assertIn(a, actions)

    def test_weight_change_needs_everyone(self):  # AC-3 e
        con = self.con()
        t = con.execute("SELECT * FROM tasks WHERE project_id=? AND stage!='done'", (GLOW,)).fetchone()
        con.close()
        self.as_user(NOA)
        self.assertTrue(self.act(GLOW, "request_weight", task=t["id"], weight=str(t["weight"] + 1))[1]["ok"])
        con = self.con()
        req = con.execute("SELECT id FROM weight_requests ORDER BY id DESC").fetchone()["id"]
        con.close()
        for uid in (OMAR, LIOR):
            self.as_user(uid)
            self.act(GLOW, "approve_weight", request=req)
            self.assertEqual(self.task(t["id"])["weight"], t["weight"], "not yet applied")
        self.as_user(YAEL)
        self.act(GLOW, "approve_weight", request=req)
        self.assertEqual(self.task(t["id"])["weight"], t["weight"] + 1)

    def test_pages_render(self):  # AC-7, AC-8 b/c
        self.as_user(NOA)
        for url in ("/p/1/dashboard", "/p/1/plan", "/p/1/tasks", "/p/1/calendar", "/p/1/team", "/p/1/report",
                    "/p/2/plan", "/p/1/skills", "/projects/new"):
            r = self.c.get(url)
            self.assertEqual(r.status_code, 200, url)
        html = self.c.get("/p/1/report").data.decode()
        self.assertIn("Contribution Report", html)
        self.assertIn("On-time rate", html)
        self.assertIn("Audit log", html)
        self.assertIn("data-meter", self.c.get("/p/1/tasks").data.decode())
        con = self.con()
        deadline = con.execute("SELECT deadline FROM projects WHERE id=1").fetchone()["deadline"]
        con.close()
        self.assertIn("Project deadline", self.c.get(f"/p/1/calendar?m={deadline[:7]}").data.decode())

    def test_calendar_highlights_my_tasks_and_keeps_status(self):
        self.as_user(NOA)
        con = self.con()
        own_task = next(t for t in S.tasks(con, GLOW) if t["owner_id"] == NOA)
        con.close()

        html = self.c.get(f"/p/{GLOW}/calendar?m={own_task['due'][:7]}").get_data(as_text=True)
        self.assertIn(f'class="ev chip {own_task["stage"]} mine"', html)
        self.assertIn('<span class="mine-label">Mine</span>', html)

    def test_non_member_blocked(self):
        self.c.get("/logout")
        self.c.post("/signup", data={"name": "Stranger", "email": "s@example.com", "password": "secret1"})
        self.assertEqual(self.c.get("/p/1/tasks").status_code, 404)
        code, j = self.act(1, "start", task="4")
        self.assertEqual(code, 403)


class T6_LivingPlanAndAI(Flow):
    def setUp(self):
        self._demo_enabled = webapp.app.config["DEMO"]
        webapp.app.config["DEMO"] = False

    def tearDown(self):
        webapp.app.config["DEMO"] = self._demo_enabled

    def _agree_all(self):
        con = self.con()
        draft = S.project(con, GLOW)["status"] == "draft"
        con.close()
        if draft:
            for uid in (NOA, OMAR, LIOR, YAEL):
                self.as_user(uid)
                self.act(GLOW, "confirm_weights")

    def test_next_part_keeps_agreed_work_and_balances_totals(self):  # C5, C6
        self._agree_all()
        con = self.con()
        before = {r["id"]: (r["owner_id"], r["weight"]) for r in
                  con.execute("SELECT * FROM tasks WHERE project_id=? AND agreed=1", (GLOW,))}
        con.close()
        self.as_user(OMAR)
        self.assertEqual(self.act(GLOW, "generate")[0], 403, "nothing to plan until a part is added")
        code, j = self.act(GLOW, "next_part", deliverables="Marketing poster\nUser manual", deadline="")
        self.assertTrue(j["ok"], j)
        code, j = self.act(GLOW, "generate")
        self.assertTrue(j["ok"], j)
        con = self.con()
        after = {r["id"]: (r["owner_id"], r["weight"]) for r in
                 con.execute("SELECT * FROM tasks WHERE project_id=? AND agreed=1", (GLOW,))}
        new = con.execute("SELECT * FROM tasks WHERE project_id=? AND agreed=0", (GLOW,)).fetchall()
        con.close()
        self.assertEqual(before, after, "agreed tasks are untouched")
        con = self.con()
        part = S.project(con, GLOW)["part"]
        con.close()
        self.assertTrue(new and all(t["part"] == part for t in new))
        # agreed tasks cannot be edited as draft rows
        aid = next(iter(after))
        t = self.task(aid)
        self.assertEqual(self.act(GLOW, "edit_draft", task=aid, title="x", skill=t["skill"], weight="1",
                                  due=t["due"])[0], 403)
        # board keeps working on agreed tasks while the new part is planned
        self.assertEqual(self.c.get("/p/1/tasks").status_code, 200)
        for uid in (NOA, OMAR, LIOR, YAEL):
            self.as_user(uid)
            self.act(GLOW, "confirm_weights")
        con = self.con()
        self.assertEqual(S.project(con, GLOW)["status"], "locked")
        con.close()


    def test_adding_a_task_after_agreement_opens_a_part(self):
        self._agree_all()
        self.as_user(YAEL)
        con = self.con()
        p = S.project(con, GLOW)
        con.close()
        code, j = self.act(GLOW, "add_task", title="Extra survey", skill="Research", weight="2", due=p["deadline"])
        self.assertTrue(j["ok"], j)
        con = self.con()
        self.assertEqual(S.project(con, GLOW)["status"], "draft")
        con.close()

    def test_split(self):
        con = self.con()
        t = con.execute("SELECT * FROM tasks WHERE project_id=? AND agreed=1 AND stage='todo' AND weight>=3 "
                        "AND owner_id IS NOT NULL", (GLOW,)).fetchone()
        total = con.execute("SELECT SUM(weight) FROM tasks WHERE owner_id=? AND project_id=?",
                            (t["owner_id"], GLOW)).fetchone()[0]
        con.close()
        self.as_user(t["owner_id"])
        self.assertEqual(self.act(GLOW, "split", task=t["id"], title="Part two", weight=str(t["weight"]))[0], 403)
        self.assertTrue(self.act(GLOW, "split", task=t["id"], title="Part two", weight="1")[1]["ok"])
        con = self.con()
        self.assertEqual(con.execute("SELECT SUM(weight) FROM tasks WHERE owner_id=? AND project_id=?",
                                     (t["owner_id"], GLOW)).fetchone()[0], total, "total weight unchanged")
        con.close()
        other = next(u for u in (NOA, OMAR, LIOR, YAEL) if u != t["owner_id"])
        self.as_user(other)
        self.assertEqual(self.act(GLOW, "split", task=t["id"], title="x", weight="1")[0], 403)

    def test_assistant_offline_answers(self):  # C8
        self.as_user(NOA)
        r = self.c.post(f"/api/p/{GLOW}/chat", data={"q": "What did Omar do?"}).get_json()
        self.assertTrue(r["ok"])
        self.assertIn("Omar", r["answer"])
        self.assertIn("task", r["answer"])
        r = self.c.post(f"/api/p/{GLOW}/chat", data={"q": "Did I finish all my tasks?"}).get_json()
        self.assertIn("You have", r["answer"])
        r = self.c.post(f"/api/p/{GLOW}/chat",
                        data={"q": "I don't know if I can do it all, maybe I need to separate it"}).get_json()
        self.assertIn("Split", r["answer"])
        r = self.c.post(f"/api/p/{GLOW}/chat", data={"q": "How do I manage the REST API task?"}).get_json()
        self.assertIn("REST API", r["answer"])
        hist = self.c.get(f"/api/p/{GLOW}/chat").get_json()["messages"]
        self.assertEqual(len(hist), 8)
        self.as_user(OMAR)
        self.assertEqual(len(self.c.get(f"/api/p/{GLOW}/chat").get_json()["messages"]), 0, "chats are private")

    def test_assistant_pseudonymises_names(self):
        import assistant
        con = self.con()
        f = assistant.facts(con, GLOW, NOA)
        con.close()
        alias = assistant._aliases(f)
        ctx = assistant.context_json(f, alias) + assistant._pseudonymise("What did Omar Haddad and lior do?", f, alias)
        for name in ("Noa", "Omar", "Lior", "Yael", "Haddad", "lior"):
            self.assertNotIn(name, ctx)
        self.assertEqual(assistant._restore(f"{alias[OMAR]} finished.", f, alias), "Omar finished.")

    def test_reviewer_reads_office_files(self):
        import reviewer
        import docx
        d = docx.Document()
        d.add_paragraph("Usability test with three users of the lighting scenes. " * 15)
        b = io.BytesIO()
        d.save(b)
        task = {"title": "Run usability test with 3 users", "description": "", "weight": 3}
        r = reviewer.review(task, "usability.docx", b.getvalue())
        self.assertEqual((r["decision"], r["enough_info"]), ("done", True))
        r = reviewer.review(task, "photo.png", b"\x89PNG....")
        self.assertEqual((r["decision"], r["enough_info"]), ("done", False))


class T7_GeminiAgent(Flow):
    def test_agent_tool_loop_creates_assigned_draft_task(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from google.genai import errors, types

        import taskmate_agent

        con = self.con()
        _, active_aliases, _, _ = taskmate_agent.project_state(con, DS, NOA)
        assignee = next(alias for alias, uid in active_aliases.items() if uid == OMAR)
        args = {"title": "Interview students", "user_id": OMAR}
        call_part = types.Part.from_function_call(name="create_task", args=args)
        function_call = call_part.function_call

        class FakeModels:
            def __init__(self):
                self.turn = 0
                self.models = []
                self.configs = []

            def generate_content(self, **kwargs):
                self.turn += 1
                self.models.append(kwargs["model"])
                self.configs.append(kwargs["config"])
                if self.turn == 1:
                    raise errors.ServerError(
                        503, {"status": "UNAVAILABLE", "message": "try again"})
                return SimpleNamespace(
                    function_calls=[function_call],
                    candidates=[SimpleNamespace(content=types.Content(role="model", parts=[call_part]))],
                    text=None,
                )

        class FakeClient:
            def __init__(self):
                self.models = FakeModels()

            def close(self):
                pass

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            os.environ.pop("GEMINI_MODEL", None)
            with patch("taskmate_agent.genai.Client", return_value=FakeClient()) as make_client:
                client = make_client.return_value
                answer, state, changed = taskmate_agent.run_agent(
                    con, DS, NOA, "Create an interview task for Omar")
        self.assertEqual(client.models.models, [
            "gemini-3.5-flash-lite", "gemini-3.8-flash",
        ])
        http_options = make_client.call_args.kwargs["http_options"]
        self.assertEqual(http_options.timeout, 15000)
        self.assertEqual(http_options.retry_options.attempts, 1)
        self.assertIsNone(client.models.configs[-1].thinking_config)
        self.assertIn("Draft task #", answer)
        self.assertIn("must confirm the new plan", answer)
        self.assertIn("Omar", answer)
        self.assertTrue(changed)
        self.assertTrue(any(t["title"] == "Interview students" and t["assignee"] == assignee
                            and t["status"] == "planning" for t in state["tasks"]))
        task = con.execute("SELECT * FROM tasks WHERE project_id=? AND title=?",
                           (DS, "Interview students")).fetchone()
        self.assertEqual(task["owner_id"], OMAR)
        self.assertEqual(task["agreed"], 0)
        self.assertEqual(task["weight"], 1)
        self.assertIn(task["skill"], S.SKILLS)
        self.assertEqual(task["due"], S.project(con, DS)["deadline"])
        con.close()

    def test_agent_injects_compact_snapshot_for_read_only_reply(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import patch

        import taskmate_agent

        con = self.con()
        state, active_aliases, _, _ = taskmate_agent.project_state(con, DS, NOA)
        if not state["tasks"]:
            _, owner_id = next(iter(active_aliases.items()))
            S.add_task(con, DS, NOA, "Prepare demo research", "Research", 2,
                       state["project"]["deadline"], owner_id=owner_id)

        class FakeModels:
            def __init__(self):
                self.calls = []

            def generate_content(self, **kwargs):
                self.calls.append(kwargs)
                return SimpleNamespace(function_calls=[], text="You have tasks due soon.")

        class FakeClient:
            def __init__(self):
                self.models = FakeModels()

            def close(self):
                pass

        client = FakeClient()
        with patch("taskmate_agent.assistant.history",
                   wraps=taskmate_agent.assistant.history) as history:
            with patch.dict(os.environ):
                os.environ.pop("GEMINI_MODEL", None)
                answer, _, changed = taskmate_agent.run_agent(
                    con, DS, NOA, "What do I have to do today?", client=client)

        history.assert_called_once_with(con, DS, NOA, limit=8)
        self.assertEqual(len(client.models.calls), 1)
        config = client.models.calls[0]["config"]
        snapshot_text = config.system_instruction.split(
            "PROJECT SNAPSHOT (current read-only JSON):\n", 1)[1]
        snapshot = json.loads(snapshot_text)
        self.assertTrue(snapshot["tasks"])
        self.assertTrue(all({"title", "assignee", "status", "due"} <= set(task)
                            for task in snapshot["tasks"]))
        self.assertIsNone(config.thinking_config)
        self.assertEqual(answer, "You have tasks due soon.")
        self.assertFalse(changed)
        con.close()

    def test_agent_returns_update_confirmation_without_followup_call(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from google.genai import types

        import taskmate_agent

        con = self.con()
        state, active_aliases, _, _ = taskmate_agent.project_state(con, DS, NOA)
        original_assignee, owner_id = next(iter(active_aliases.items()))
        task_title = "Clickable mobile-first interface prototype"
        task_id = S.add_task(con, DS, NOA, task_title, "Research", 2,
                             state["project"]["deadline"], owner_id=owner_id)
        new_assignee = next(alias for alias in active_aliases if alias != original_assignee)
        new_member_id = active_aliases[new_assignee]
        member_name = next(member["name"].split()[0].upper() for member in S.members(con, DS)
                           if member["id"] == new_member_id)
        call_part = types.Part.from_function_call(
            name="update_or_reassign_task",
            args={
                "task_title": "Fix and finish {} this one".format(task_title),
                "assignee": member_name,
            },
        )

        class FakeModels:
            def __init__(self):
                self.calls = 0

            def generate_content(self, **kwargs):
                self.calls += 1
                return SimpleNamespace(
                    function_calls=[call_part.function_call],
                    candidates=[SimpleNamespace(content=types.Content(role="model", parts=[call_part]))],
                    text=None,
                )

        class FakeClient:
            def __init__(self):
                self.models = FakeModels()

            def close(self):
                pass

        client = FakeClient()
        with patch.dict(os.environ):
            os.environ.pop("GEMINI_MODEL", None)
            answer, _, changed = taskmate_agent.run_agent(
                con, DS, NOA, "Reassign this task", client=client)

        self.assertEqual(client.models.calls, 1)
        self.assertIn(task_title, answer)
        self.assertIn("Draft task", answer)
        self.assertTrue(changed)
        numeric_update = taskmate_agent.execute_tool(
            con, DS, NOA, active_aliases, "update_or_reassign_task",
            {"task_id": task_id, "assignee": original_assignee.swapcase()})
        self.assertTrue(numeric_update["ok"])
        self.assertTrue(numeric_update["changed"])
        verify_con = self.con()
        stored_owner = verify_con.execute("SELECT owner_id FROM tasks WHERE id=?", (task_id,)).fetchone()[0]
        self.assertEqual(stored_owner, active_aliases[original_assignee])
        verify_con.close()
        con.close()

    def test_agent_falls_back_on_post_tool_generation(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from google.genai import errors, types

        import taskmate_agent

        con = self.con()
        call_part = types.Part.from_function_call(name="get_project_state", args={})

        class FakeModels:
            def __init__(self):
                self.models = []
                self.content_roles = []

            def generate_content(self, **kwargs):
                self.models.append(kwargs["model"])
                self.content_roles.append([content.role for content in kwargs["contents"]])
                if len(self.models) == 1:
                    return SimpleNamespace(
                        function_calls=[call_part.function_call],
                        candidates=[SimpleNamespace(content=types.Content(role="model", parts=[call_part]))],
                        text=None,
                    )
                if len(self.models) == 2:
                    raise errors.ClientError(
                        429, {"status": "RESOURCE_EXHAUSTED", "message": "rate limited"})
                return SimpleNamespace(function_calls=[], text="Here is the current project state.")

        class FakeClient:
            def __init__(self):
                self.models = FakeModels()

            def close(self):
                pass

        client = FakeClient()
        with patch.dict(os.environ):
            os.environ.pop("GEMINI_MODEL", None)
            answer, _, _ = taskmate_agent.run_agent(
                con, DS, NOA, "Show the project state", client=client)
        self.assertEqual(client.models.models, [
            "gemini-3.5-flash-lite", "gemini-3.5-flash-lite", "gemini-3.8-flash",
        ])
        self.assertEqual(client.models.content_roles, [
            ["user"], ["user", "model", "user"], ["user", "model", "user"],
        ])
        self.assertEqual(answer, "Here is the current project state.")
        con.close()

    def test_agent_split_tool_uses_defaults_and_commits_without_followup(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from google.genai import types

        import taskmate_agent

        con = self.con()
        owner_id = S.active_members(con, GLOW)[0]["id"]
        deadline = S.project(con, GLOW)["deadline"]
        task_title = "Clickable mobile-first interface prototype for splitting"
        task_id = S.add_task(con, GLOW, owner_id, task_title, S.SKILLS[0], 2,
                             deadline, owner_id=owner_id)
        for member in S.active_members(con, GLOW):
            S.confirm_weights(con, GLOW, member["id"])
        call_part = types.Part.from_function_call(
            name="split_task",
            args={
                "task_title": "Break this one: {}".format(task_title),
                "new_title": "Prototype interaction screens",
            },
        )

        class FakeModels:
            def __init__(self):
                self.calls = 0

            def generate_content(self, **kwargs):
                self.calls += 1
                return SimpleNamespace(
                    function_calls=[call_part.function_call],
                    candidates=[SimpleNamespace(content=types.Content(role="model", parts=[call_part]))],
                    text=None,
                )

        class FakeClient:
            def __init__(self):
                self.models = FakeModels()

            def close(self):
                pass

        client = FakeClient()
        with patch.dict(os.environ):
            os.environ.pop("GEMINI_MODEL", None)
            answer, _, changed = taskmate_agent.run_agent(
                con, GLOW, owner_id, "Break this task into a part", client=client)

        self.assertEqual(client.models.calls, 1)
        self.assertIn("Split '{}' into 'Prototype interaction screens' (weight 1)".format(task_title),
                      answer)
        self.assertTrue(changed)
        verify_con = self.con()
        original = verify_con.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        split = verify_con.execute(
            "SELECT * FROM tasks WHERE project_id=? AND title=?",
            (GLOW, "Prototype interaction screens")).fetchone()
        self.assertEqual(original["weight"], 1)
        self.assertEqual(split["weight"], 1)
        self.assertEqual(split["project_id"], GLOW)
        self.assertEqual(split["owner_id"], owner_id)
        self.assertEqual(split["stage"], "todo")
        verify_con.close()
        con.close()

    def test_agent_updates_project_plan_without_followup_call(self):
        from datetime import datetime, timedelta
        from types import SimpleNamespace
        from unittest.mock import patch

        from google.genai import types

        import taskmate_agent

        con = self.con()
        project = S.project(con, DS)
        deadline = (datetime.strptime(project["deadline"], "%Y-%m-%d") +
                    timedelta(days=1)).date().isoformat()
        call_part = types.Part.from_function_call(
            name="update_project_plan",
            args={
                "brief": "Updated project brief",
                "deliverables": "Updated project deliverables",
                "deadline": deadline,
            },
        )

        class FakeModels:
            def __init__(self):
                self.calls = 0

            def generate_content(self, **kwargs):
                self.calls += 1
                return SimpleNamespace(
                    function_calls=[call_part.function_call],
                    candidates=[SimpleNamespace(content=types.Content(role="model", parts=[call_part]))],
                    text=None,
                )

        class FakeClient:
            def __init__(self):
                self.models = FakeModels()

            def close(self):
                pass

        client = FakeClient()
        with patch.dict(os.environ):
            os.environ.pop("GEMINI_MODEL", None)
            answer, state, changed = taskmate_agent.run_agent(
                con, DS, NOA, "Update the project brief, plan, and deadline", client=client)

        self.assertEqual(client.models.calls, 1)
        self.assertTrue(changed)
        self.assertIn("project brief", answer)
        self.assertIn("deliverables", answer)
        self.assertEqual(state["project"]["brief"], "Updated project brief")
        self.assertEqual(state["project"]["deliverables"], "Updated project deliverables")
        self.assertEqual(state["project"]["deadline"], deadline)
        con.close()

    def test_locked_project_plan_update_opens_a_new_part(self):
        from datetime import timedelta

        con = self.con()
        deadline = (db.now(con).date() + timedelta(days=30)).isoformat()
        pid = S.create_project(
            con, NOA, "Agent plan lifecycle test", "Initial brief",
            "Initial deliverable", deadline)
        con.execute("UPDATE projects SET status='locked' WHERE id=?", (pid,))
        con.commit()

        result = S.update_project_plan(
            con, pid, NOA, deliverables="New part deliverables")
        project = S.project(con, pid)

        self.assertTrue(result["changed"])
        self.assertEqual(result["part"], 2)
        self.assertEqual(project["status"], "draft")
        self.assertEqual(project["part"], 2)
        self.assertEqual(project["part_deliverables"], "New part deliverables")
        con.close()

    def test_agent_reschedules_calendar_task_without_followup_call(self):
        from datetime import datetime, timedelta
        from types import SimpleNamespace
        from unittest.mock import patch

        from google.genai import types

        import taskmate_agent

        con = self.con()
        state, active_aliases, _, _ = taskmate_agent.project_state(con, DS, NOA)
        owner_id = next(iter(active_aliases.values()))
        deadline = state["project"]["deadline"]
        task_title = "Task scheduled through the calendar"
        task_id = S.add_task(con, DS, NOA, task_title, S.SKILLS[0], 1,
                             deadline, owner_id=owner_id)
        new_due = (datetime.strptime(deadline, "%Y-%m-%d") -
                   timedelta(days=1)).date().isoformat()
        call_part = types.Part.from_function_call(
            name="reschedule_calendar_item",
            args={"task_id": task_id, "due": new_due},
        )

        class FakeModels:
            def __init__(self):
                self.calls = 0

            def generate_content(self, **kwargs):
                self.calls += 1
                return SimpleNamespace(
                    function_calls=[call_part.function_call],
                    candidates=[SimpleNamespace(content=types.Content(role="model", parts=[call_part]))],
                    text=None,
                )

        class FakeClient:
            def __init__(self):
                self.models = FakeModels()

            def close(self):
                pass

        client = FakeClient()
        with patch.dict(os.environ):
            os.environ.pop("GEMINI_MODEL", None)
            answer, _, changed = taskmate_agent.run_agent(
                con, DS, NOA, "Move this calendar task earlier", client=client)

        self.assertEqual(client.models.calls, 1)
        self.assertTrue(changed)
        self.assertIn(new_due, answer)
        self.assertEqual(S.task(con, task_id, DS)["due"], new_due)
        con.close()

    def test_agent_history_uses_nonempty_genai_roles(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        import taskmate_agent

        con = self.con()

        class FakeModels:
            def __init__(self):
                self.contents = None

            def generate_content(self, **kwargs):
                self.contents = kwargs["contents"]
                return SimpleNamespace(function_calls=[], text="Okay.")

        class FakeClient:
            def __init__(self):
                self.models = FakeModels()

            def close(self):
                pass

        client = FakeClient()
        history = [
            {"role": "user", "content": "Old question"},
            {"role": "assistant", "content": "Old answer"},
            {"role": "user", "content": "Failed request"},
            {"role": "assistant", "content": "ClientError: 400 INVALID_ARGUMENT"},
            {"role": "user", "content": "Recovered question"},
            {"role": "assistant", "content": "Recovered answer"},
            {"role": "user", "content": "Unfinished prior question"},
            {"role": "assistant", "content": "  "},
            {"role": "system", "content": "Ignore this unsupported role."},
        ]
        with patch("taskmate_agent.assistant.history", return_value=history):
            taskmate_agent.run_agent(con, DS, NOA, "The interface prototype.", client=client)

        self.assertEqual([content.role for content in client.models.contents],
                         ["user", "model", "user"])
        for content in client.models.contents:
            self.assertTrue(content.parts)
            self.assertTrue(all(part.text and part.text.strip() for part in content.parts))
        combined = "\n".join(part.text for content in client.models.contents for part in content.parts)
        self.assertIn("Recovered question", combined)
        self.assertIn("Recovered answer", combined)
        self.assertIn("Unfinished prior question\nThe interface prototype.", combined)
        self.assertNotIn("Old question", combined)
        self.assertNotIn("Failed request", combined)
        self.assertNotIn("INVALID_ARGUMENT", combined)
        con.close()

    def test_agent_tool_schemas_use_simple_types_and_no_empty_enums(self):
        import taskmate_agent

        declarations = taskmate_agent._tools({}).function_declarations
        self.assertTrue(all(declaration.description for declaration in declarations))
        create_task = next(declaration for declaration in declarations
                           if declaration.name == "create_task")
        self.assertNotIn("enum", create_task.parameters_json_schema["properties"]["assignee"])
        allowed_types = {"string", "integer", "number", "boolean", "array", "object"}
        for declaration in declarations:
            schema = declaration.parameters_json_schema
            self.assertEqual(schema["type"], "object")
            for parameter in schema.get("properties", {}).values():
                self.assertIn(parameter["type"], allowed_types)

    def test_agent_endpoint_explains_missing_api_key(self):
        from unittest.mock import patch

        self.as_user(NOA)
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            response = self.c.post(f"/api/p/{DS}/agent", data={"q": "Summarize my project"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("GEMINI_API_KEY", response.get_json()["error"])

    def test_agent_failure_logs_the_chained_sdk_error(self):
        from unittest.mock import patch

        import taskmate_agent

        self.as_user(NOA)
        error = taskmate_agent.AgentError("Gemini request failed")
        error.__cause__ = RuntimeError("Google GenAI test failure")
        with patch("taskmate_agent.ask", side_effect=error):
            with self.assertLogs(webapp.app.logger, level="ERROR") as captured:
                response = self.c.post(f"/api/p/{DS}/agent", data={"q": "Summarize my project"})
        self.assertEqual(response.status_code, 502)
        self.assertIn("Google GenAI test failure", "\n".join(captured.output))
        self.assertEqual(response.get_json()["error"], "RuntimeError: Google GenAI test failure")

    def test_agent_endpoint_logs_gemini_api_error_category(self):
        from unittest.mock import patch

        import taskmate_agent

        self.as_user(NOA)
        from google.genai import errors

        cause = errors.ClientError(
            400, {"status": "INVALID_ARGUMENT", "message": "invalid history contents"})
        error = taskmate_agent.GeminiAPIError(
            "Gemini API error (ClientError; code 400): invalid history contents")
        error.__cause__ = cause
        with patch("taskmate_agent.ask", side_effect=error):
            with self.assertLogs(webapp.app.logger, level="ERROR") as captured:
                response = self.c.post(f"/api/p/{DS}/agent", data={"q": "Continue our chat"})
        self.assertEqual(response.status_code, 502)
        logged = "\n".join(captured.output)
        self.assertIn("Gemini API failure", logged)
        self.assertIn("ClientError", logged)
        self.assertIn("invalid history contents", logged)
        self.assertTrue(response.get_json()["error"].startswith("ClientError:"))
        self.assertIn("invalid history contents", response.get_json()["error"])

    def test_agent_logs_gemini_api_exception_details(self):
        from google.genai import errors

        import taskmate_agent

        con = self.con()
        sdk_error = errors.ClientError(
            400, {"status": "INVALID_ARGUMENT", "message": "invalid history contents"})

        class FakeModels:
            def generate_content(self, **kwargs):
                raise sdk_error

        class FakeClient:
            models = FakeModels()

            def close(self):
                pass

        with self.assertLogs("taskmate_agent", level="ERROR") as captured:
            with self.assertRaises(taskmate_agent.GeminiAPIError) as raised:
                taskmate_agent.run_agent(
                    con, DS, NOA, "Continue our trade discussion.", client=FakeClient())
        self.assertIn("ClientError", str(raised.exception))
        self.assertIn("invalid history contents", str(raised.exception))
        self.assertIn("ClientError", "\n".join(captured.output))
        self.assertIn("invalid history contents", "\n".join(captured.output))
        con.close()

    def test_agent_endpoint_logs_unexpected_tool_or_database_error(self):
        import sqlite3
        from unittest.mock import patch

        import taskmate_agent

        self.as_user(NOA)
        with patch("taskmate_agent.ask",
                   side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertLogs(webapp.app.logger, level="ERROR") as captured:
                response = self.c.post(f"/api/p/{DS}/agent", data={"q": "Summarize my project"})
        self.assertEqual(response.status_code, 500)
        logged = "\n".join(captured.output)
        self.assertIn("OperationalError", logged)
        self.assertIn("database is locked", logged)

    def test_agent_retries_temporary_model_errors_with_fallback(self):
        from google.genai import errors

        import taskmate_agent

        class FakeModels:
            def __init__(self, error):
                self.error = error
                self.models = []

            def generate_content(self, model, contents, config):
                self.models.append(model)
                if self.error:
                    error, self.error = self.error, None
                    raise error
                return "response"

        cases = (
            errors.ServerError(503, {"status": "UNAVAILABLE", "message": "try again"}),
            errors.ClientError(429, {"status": "RESOURCE_EXHAUSTED", "message": "rate limited"}),
        )
        for error in cases:
            with self.subTest(error=type(error).__name__):
                client = type("FakeClient", (), {"models": FakeModels(error)})()
                response, model = taskmate_agent._generate_with_fallback(
                    client, ["gemini-3.5-flash-lite", "gemini-3.8-flash"], [], {})
                self.assertEqual(response, "response")
                self.assertEqual(model, "gemini-3.8-flash")
                self.assertEqual(client.models.models, ["gemini-3.5-flash-lite", "gemini-3.8-flash"])

    def test_agent_does_not_fallback_for_non_temporary_errors(self):
        from google.genai import errors

        import taskmate_agent

        class FakeModels:
            def __init__(self):
                self.models = []

            def generate_content(self, model, contents, config):
                self.models.append(model)
                raise errors.ClientError(400, {"message": "bad request"})

        client = type("FakeClient", (), {"models": FakeModels()})()
        with self.assertRaises(errors.ClientError):
            taskmate_agent._generate_with_fallback(
                client, ["gemini-3.5-flash-lite", "gemini-3.8-flash"], [], {})
        self.assertEqual(client.models.models, ["gemini-3.5-flash-lite"])


class T8_DemoConfirmations(Flow):
    def test_only_demo_bots_auto_confirm_and_real_members_confirm_each_draft(self):
        from datetime import timedelta

        old_demo = webapp.app.config["DEMO"]
        webapp.app.config["DEMO"] = True
        try:
            con = self.con()
            deadline = (db.now(con).date() + timedelta(days=30)).isoformat()
            sima_id = con.execute(
                "INSERT INTO users(name, email, pw_hash, color, created_at) VALUES (?,?,?,?,?)",
                ("Sima Dokhan", "sima@example.test", "unused", "#4A90C2", db.iso(db.now(con))),
            ).lastrowid
            pid = S.create_project(
                con, sima_id, "Demo auto-confirm test", "Brief", "Deliverable", deadline)
            for uid in (NOA, OMAR, LIOR, YAEL):
                source = con.execute(
                    "SELECT skills, skill_evidence FROM members WHERE project_id=? AND user_id=?",
                    (DS, uid)).fetchone()
                con.execute("INSERT INTO members(project_id, user_id, role, skills, skill_evidence, joined_at) "
                            "VALUES (?,?, 'member', ?,?,?)",
                            (pid, uid, source["skills"], source["skill_evidence"], db.iso(db.now(con))))
            source = con.execute(
                "SELECT skills, skill_evidence FROM members WHERE project_id=? AND user_id=?",
                (DS, NOA)).fetchone()
            con.execute("UPDATE members SET skills=?, skill_evidence=? "
                        "WHERE project_id=? AND user_id=?",
                        (source["skills"], source["skill_evidence"], pid, sima_id))
            ali_id = con.execute(
                "INSERT INTO users(name, email, pw_hash, color, created_at) VALUES (?,?,?,?,?)",
                ("Ali", "ali@example.test", "unused", "#4A90C2", db.iso(db.now(con))),
            ).lastrowid
            con.execute("INSERT INTO members(project_id, user_id, role, skills, skill_evidence, joined_at) "
                        "VALUES (?,?, 'member', ?,?,?)",
                        (pid, ali_id, source["skills"], source["skill_evidence"], db.iso(db.now(con))))
            con.commit()
            S.add_task(con, pid, NOA, "Demo task", S.SKILLS[0], 1,
                       deadline, owner_id=NOA)
            con.close()

            bot_ids = {NOA, OMAR, LIOR, YAEL}
            real_ids = {sima_id, ali_id}
            self.as_user(sima_id)
            page = self.c.get("/p/{}/plan".format(pid))
            self.assertEqual(page.status_code, 200)
            page_html = page.get_data(as_text=True)
            self.assertEqual(page_html.count('class="chip done"'), 4)
            self.assertEqual(page_html.count('class="chip gray"'), 2)
            con = self.con()
            self.assertEqual(S.confirmed_ids(con, pid), bot_ids)
            con.close()

            response = self.c.post("/api/p/{}/act".format(pid), data={"action": "confirm_weights"})
            self.assertTrue(response.get_json()["ok"])
            con = self.con()
            self.assertEqual(S.project(con, pid)["status"], "draft")
            self.assertEqual(S.confirmed_ids(con, pid), bot_ids | {sima_id})
            con.close()

            self.as_user(ali_id)
            response = self.c.post("/api/p/{}/act".format(pid), data={"action": "confirm_weights"})
            self.assertTrue(response.get_json()["ok"])
            con = self.con()
            self.assertEqual(S.project(con, pid)["status"], "locked")
            self.assertEqual(S.confirmed_ids(con, pid), bot_ids | real_ids)

            self.as_user(sima_id)
            response = self.act(pid, "add_task", title="Follow-up demo task",
                                skill=S.SKILLS[0], weight="1", due=deadline)
            self.assertTrue(response[1]["ok"])
            self.assertEqual(S.project(con, pid)["status"], "draft")
            self.assertEqual(S.confirmed_ids(con, pid), bot_ids)
            follow_up = next(task for task in S.tasks(con, pid) if task["title"] == "Follow-up demo task")
            response = self.act(pid, "edit_draft", task=follow_up["id"], title="Revised follow-up demo task",
                                skill=follow_up["skill"], weight=str(follow_up["weight"]), due=deadline)
            self.assertTrue(response[1]["ok"])
            self.assertEqual(S.confirmed_ids(con, pid), bot_ids)
            self.assertEqual(S.project(con, pid)["status"], "draft")
            con.close()

            self.as_user(sima_id)
            self.assertTrue(self.act(pid, "confirm_weights")[1]["ok"])
            con = self.con()
            self.assertEqual(S.project(con, pid)["status"], "draft")
            self.assertEqual(S.confirmed_ids(con, pid), bot_ids | {sima_id})
            con.close()
            self.as_user(ali_id)
            self.assertTrue(self.act(pid, "confirm_weights")[1]["ok"])
            con = self.con()
            self.assertEqual(S.project(con, pid)["status"], "locked")
            self.assertEqual(S.confirmed_ids(con, pid), bot_ids | real_ids)
            self.assertEqual(con.execute(
                "SELECT COUNT(*) FROM audit WHERE project_id=? AND action='demo_auto_confirmed'",
                (pid,)).fetchone()[0], 12)
            con.close()
        finally:
            webapp.app.config["DEMO"] = old_demo


if __name__ == "__main__":
    unittest.main()
