"""Creates realistic SYNTHETIC demo data by running the real business rules
with the demo clock moved back in time, so the audit log is genuine.

    python seed.py        (wipes taskmate.db and uploads/, then seeds)

All people, emails and projects are fictional. Password for every demo account: demo1234
"""
import io
import json
import os
import shutil
from datetime import timedelta

from werkzeug.security import generate_password_hash

import cv
import db
import services as S

PASSWORD = "demo1234"

USERS = [  # name, email, colour, CV text (fictional students from different majors)
    ("Noa Ben-David", "noa@taskmate.demo", "#5B74D6",
     "Noa Ben-David - Software Engineering student. Skills: Python, Java, SQL, React, JavaScript. "
     "Built a web app prototype in a hackathon (team lead). Sprint planning and scheduling with Scrum."),
    ("Omar Haddad", "omar@taskmate.demo", "#3FA79B",
     "Omar Haddad - Industrial Design student. Figma, Photoshop, Illustrator, Canva, graphic design, UX. "
     "Photography club. Presentation of my portfolio at a design conference."),
    ("Lior Katz", "lior@taskmate.demo", "#8E6CC9",
     "Lior Katz - Economics student. Excel, SPSS, statistics, data analysis, Power BI, budget planning. "
     "Quality assurance intern: audit, review and validation of reports, software testing."),
    ("Yael Mizrahi", "yael@taskmate.demo", "#C9567A",
     "Yael Mizrahi - Communications student. Editor of the student newspaper (journalism), blog and article "
     "writing, content. Research assistant: literature review, interviews, survey. Public speaking, debate."),
]

GLOWSYNC_TASKS = [  # title, skill, weight, due offset (days from today)
    ("Interview 5 users about lighting habits", "Research", 4, -6),
    ("Write the requirements summary", "Writing", 3, -4),
    ("Design the app wireframes", "Design & Visuals", 5, -2),
    ("Build the REST API for scenes and lamps", "Technical & Building", 8, 0),
    ("Set up the database schema", "Technical & Building", 4, 1),
    ("Build the Scenes screen", "Technical & Building", 6, 4),
    ("Design the Schedule screen", "Design & Visuals", 4, 9),
    ("Analyze energy-use sample data", "Data & Analysis", 5, 6),
    ("Test the API with sample scenes", "Review & Testing", 4, 12),
    ("Run usability test with 3 users", "Review & Testing", 3, 16),
    ("Write the final project report", "Writing", 3, 22),
    ("Create charts for the report", "Design & Visuals", 3, 20),
    ("Proofread the final report", "Review & Testing", 3, 24),
    ("Prepare the final presentation", "Presentation", 4, 26),
]

DS_DELIVERABLES = """Literature review on hash table collision strategies
Implementation of a hash map
Performance analysis with charts
Review and testing of the code
Final presentation"""


class FakeUpload:
    def __init__(self, name, text):
        self.filename = name
        self._data = text.encode()

    def read(self):
        return self._data


def at(con, hours_ago):
    db.set_clock_offset(con, -hours_ago)


def main():
    if os.path.exists(db.DB_PATH):
        os.remove(db.DB_PATH)
    shutil.rmtree(S.UPLOAD_DIR, ignore_errors=True)
    con = db.connect()
    db.init_db(con)
    at(con, 24 * 12)
    ids = []
    for name, email, color, _cv in USERS:
        cur = con.execute("INSERT INTO users(name, email, pw_hash, color, created_at) VALUES (?,?,?,?,?)",
                          (name, email, generate_password_hash(PASSWORD), color, db.iso(db.now(con))))
        ids.append(cur.lastrowid)
    con.commit()
    noa, omar, lior, yael = ids
    cvs = {uid: (u[0].split()[0].lower() + "-cv.txt", u[3]) for uid, u in zip(ids, USERS)}
    today = (db.now(con) + timedelta(hours=24 * 12)).date()

    # ---------------- Project 1: GlowSync (part 1 agreed, part 2 added later, work in progress)
    pid = S.create_project(con, noa, "Software Intensive Systems \u2014 GlowSync",
                           "Smart-home lighting app prototype: users create lighting scenes and schedules.",
                           "User research\nRequirements\nApp design\nBackend API\nApp screens\n"
                           "Data analysis\nTesting",
                           (today + timedelta(days=21)).isoformat())
    for uid in (omar, lior, yael):
        S.accept_invite(con, S.project(con, pid)["join_token"], uid)
    for uid in ids:
        cv.save_cv(con, pid, uid, FakeUpload(*cvs[uid]))

    def insert_ai_tasks(rows, part):
        t = db.iso(db.now(con))
        for title, skill, w, d in rows:
            con.execute("INSERT INTO tasks(project_id, title, skill, weight, due, ai_suggested, ai_title, ai_weight, "
                        "created_at, agreed, part) VALUES (?,?,?,?,?,1,?,?,?,0,?)",
                        (pid, title, skill, w, (today + timedelta(days=d)).isoformat(), title, w, t, part))
        con.execute("UPDATE projects SET planner='Sample planner' WHERE id=?", (pid,))
        db.log(con, pid, noa, "plan_generated", after={"provider": "Sample planner", "tasks": len(rows), "part": part})
        con.commit()

    part1 = [r for r in GLOWSYNC_TASKS if r[0] not in ("Write the final project report", "Create charts for the report",
                                                         "Proofread the final report", "Prepare the final presentation")]
    part2 = [r for r in GLOWSYNC_TASKS if r not in part1]
    insert_ai_tasks(part1, 1)
    at(con, 24 * 11.8)
    S.run_assignment(con, pid, noa)
    for uid in ids:
        S.confirm_weights(con, pid, uid)  # the last confirmation agrees part 1 automatically
    # part 2 arrives a week later: the professor adds the final report and presentation, deadline moves
    at(con, 24 * 5)
    S.next_part(con, pid, lior, "Final report with charts\nFinal presentation", (today + timedelta(days=30)).isoformat())
    insert_ai_tasks(part2, 2)
    tid = {r["title"]: r["id"] for r in con.execute("SELECT id, title FROM tasks WHERE project_id=?", (pid,))}
    S.edit_draft_task(con, pid, yael, tid["Write the final project report"], "Write the final project report",
                      "Writing", 4, (today + timedelta(days=22)).isoformat())
    S.run_assignment(con, pid, yael)
    for uid in ids:
        S.confirm_weights(con, pid, uid)
    own = {r["id"]: r["owner_id"] for r in con.execute("SELECT id, owner_id FROM tasks WHERE project_id=?", (pid,))}

    def owner(title):
        return own[tid[title]]

    def teammate(title):
        return next(u for u in ids if u != owner(title))

    words = ("We interviewed five users about their lighting habits at home. Most users dim the lights in the "
             "evening and want scenes for reading, cooking and movies. Two users asked for schedules that follow "
             "sunset. Users complained that current apps need too many taps. ")
    # finished work, reviewed by the AI when uploaded (basic check, no key)
    at(con, 24 * 7.5 + 30)
    S.start_task(con, pid, owner("Interview 5 users about lighting habits"), tid["Interview 5 users about lighting habits"])
    at(con, 24 * 7.5)
    S.upload(con, pid, owner("Interview 5 users about lighting habits"),
             FakeUpload("interview-notes.txt", words * 3), tid["Interview 5 users about lighting habits"])
    at(con, 24 * 5.5 + 20)
    S.start_task(con, pid, owner("Write the requirements summary"), tid["Write the requirements summary"])
    at(con, 24 * 5.5)
    S.upload(con, pid, owner("Write the requirements summary"),
             FakeUpload("requirements.txt", "Requirements summary for GlowSync. " + words * 2 +
                        "The requirements cover scenes, schedules and lamps."), tid["Write the requirements summary"])
    at(con, 24 * 3.2 + 30)
    S.start_task(con, pid, owner("Design the app wireframes"), tid["Design the app wireframes"])
    at(con, 24 * 3.2)
    S.upload(con, pid, owner("Design the app wireframes"), FakeUpload("wireframes.png", "\x89PNG fake image bytes"),
             tid["Design the app wireframes"])
    # the AI confirms a thin file (not enough info), a teammate overrules it
    t_sb = "Set up the database schema"
    at(con, 70)
    S.start_task(con, pid, owner(t_sb), tid[t_sb])
    at(con, 40)
    S.upload(con, pid, owner(t_sb), FakeUpload("schema-draft.txt", "tables: lamps, scenes"), tid[t_sb])
    at(con, 30)
    S.send_back(con, pid, teammate(t_sb), tid[t_sb], "The schedules table is missing")
    # in progress work
    for title, ago in [("Build the REST API for scenes and lamps", 50), ("Build the Scenes screen", 26),
                       ("Analyze energy-use sample data", 20)]:
        at(con, ago)
        S.start_task(con, pid, owner(title), tid[title])
    # a submission the AI flags: the file does not match the task
    t_sub = "Analyze energy-use sample data"
    at(con, 10)
    S.upload(con, pid, owner(t_sub), FakeUpload("notes.txt", "Meeting notes from Sunday. " + "We talked about the "
             "presentation order, who brings the laptop, and the colour theme of the slides. " * 6), tid[t_sub])
    # a pending trade, proposed 3 h ago (expires in 21 h)
    b = "Run usability test with 3 users"
    open_tasks = [r for r in con.execute("SELECT * FROM tasks WHERE project_id=? AND stage='todo' ORDER BY id", (pid,))]
    a = next((r["title"] for r in open_tasks if r["owner_id"] != owner(b) and r["title"] != b), None)
    if a:
        at(con, 3)
        S.propose_trade(con, pid, owner(b), tid[b], owner(a), tid[a])
    con.execute("UPDATE notifications SET is_read=1 WHERE created_at < ?", (db.iso(db.now(con) - timedelta(hours=12)),))
    con.commit()

    # ---------------- Project 2: Data Structures (draft, ready to generate a plan in class)
    at(con, 2)
    pid2 = S.create_project(con, noa, "Data Structures — Final Project",
                            "Compare hash table collision strategies and present the results.",
                            DS_DELIVERABLES, (today + timedelta(days=35)).isoformat())
    for uid in (omar, lior, yael):
        S.accept_invite(con, S.project(con, pid2)["join_token"], uid)
    for uid in ids:
        cv.save_cv(con, pid2, uid, FakeUpload(*cvs[uid]))
    db.set_clock_offset(con, 0)
    con.commit()
    con.close()
    print("Demo data created. Sign in with noa@taskmate.demo / demo1234 (or omar, lior, yael).")


if __name__ == "__main__":
    main()
