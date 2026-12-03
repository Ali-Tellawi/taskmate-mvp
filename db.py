"""SQLite storage for TaskMate. One file: taskmate.db (delete it to reset)."""
import json
import os
import sqlite3
from datetime import datetime, timedelta

from flask import g

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("TASKMATE_DB", os.path.join(BASE, "taskmate.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL,
  pw_hash TEXT NOT NULL, color TEXT NOT NULL, created_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, brief TEXT NOT NULL,
  deliverables TEXT NOT NULL, deadline TEXT NOT NULL, creator_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft',          -- draft | locked
  join_token TEXT,                               -- one shareable team link
  part INTEGER NOT NULL DEFAULT 1, part_deliverables TEXT,
  draft_version INTEGER NOT NULL DEFAULT 1, planner TEXT, created_at TEXT NOT NULL,
  locked_at TEXT);

CREATE TABLE IF NOT EXISTS members (
  project_id INTEGER NOT NULL, user_id INTEGER NOT NULL, role TEXT NOT NULL,
  skills TEXT, skill_evidence TEXT, joined_at TEXT NOT NULL, PRIMARY KEY (project_id, user_id));

CREATE TABLE IF NOT EXISTS invites (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, email TEXT NOT NULL,
  token TEXT UNIQUE NOT NULL, accepted INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '', skill TEXT NOT NULL, weight INTEGER NOT NULL,
  due TEXT NOT NULL, owner_id INTEGER,
  stage TEXT NOT NULL DEFAULT 'todo',            -- todo | in_progress | submitted | done
  ai_suggested INTEGER NOT NULL DEFAULT 0, ai_title TEXT, ai_weight INTEGER,
  submitted_at TEXT, done_at TEXT, confirmed_by INTEGER, auto_confirmed INTEGER NOT NULL DEFAULT 0,
  sendback_comment TEXT, created_at TEXT NOT NULL,
  agreed INTEGER NOT NULL DEFAULT 0,             -- 1 = confirmed by the team, on the board
  part INTEGER NOT NULL DEFAULT 1,               -- which part of the project it belongs to
  ai_review TEXT, ai_confirmed INTEGER NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS confirmations (
  project_id INTEGER NOT NULL, user_id INTEGER NOT NULL, draft_version INTEGER NOT NULL,
  PRIMARY KEY (project_id, user_id));

CREATE TABLE IF NOT EXISTS weight_requests (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, task_id INTEGER NOT NULL,
  new_weight INTEGER NOT NULL, requester_id INTEGER NOT NULL, approvals TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, from_user INTEGER NOT NULL,
  to_user INTEGER NOT NULL, offered_task INTEGER NOT NULL, requested_task INTEGER,
  status TEXT NOT NULL DEFAULT 'pending',        -- pending | accepted | declined | expired
  created_at TEXT NOT NULL, resolved_at TEXT);

CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, owner_id INTEGER NOT NULL,
  task_id INTEGER, filename TEXT NOT NULL, stored_name TEXT NOT NULL, size INTEGER NOT NULL,
  uploaded_at TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'work');   -- work | cv (private)

CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, project_id INTEGER NOT NULL,
  message TEXT NOT NULL, link TEXT, created_at TEXT NOT NULL, is_read INTEGER NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, actor TEXT NOT NULL,
  task_id INTEGER, action TEXT NOT NULL, before TEXT, after TEXT, ts TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS chat_messages (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
  role TEXT NOT NULL, content TEXT NOT NULL, provider TEXT, ts TEXT NOT NULL);

-- BR-15: the audit log is append-only. The database itself refuses changes.
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'The audit log cannot be edited'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'The audit log cannot be deleted'); END;
"""


def connect(path=None):
    con = sqlite3.connect(path or DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def get_db():
    if "db" not in g:
        g.db = connect()
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(con):
    con.executescript(SCHEMA)
    cols = [r["name"] for r in con.execute("PRAGMA table_info(projects)")]
    if "join_token" not in cols:  # older databases
        con.execute("ALTER TABLE projects ADD COLUMN join_token TEXT")
    pcols = [r["name"] for r in con.execute("PRAGMA table_info(projects)")]
    if "part" not in pcols:
        con.execute("ALTER TABLE projects ADD COLUMN part INTEGER NOT NULL DEFAULT 1")
        con.execute("ALTER TABLE projects ADD COLUMN part_deliverables TEXT")
    tcols = [r["name"] for r in con.execute("PRAGMA table_info(tasks)")]
    if "agreed" not in tcols:
        con.execute("ALTER TABLE tasks ADD COLUMN agreed INTEGER NOT NULL DEFAULT 0")
        con.execute("ALTER TABLE tasks ADD COLUMN part INTEGER NOT NULL DEFAULT 1")
        con.execute("ALTER TABLE tasks ADD COLUMN ai_review TEXT")
        con.execute("ALTER TABLE tasks ADD COLUMN ai_confirmed INTEGER NOT NULL DEFAULT 0")
        con.execute("UPDATE tasks SET agreed=1 WHERE project_id IN (SELECT id FROM projects WHERE status='locked')")
    if "kind" not in [r["name"] for r in con.execute("PRAGMA table_info(files)")]:
        con.execute("ALTER TABLE files ADD COLUMN kind TEXT NOT NULL DEFAULT 'work'")
    if "skill_evidence" not in [r["name"] for r in con.execute("PRAGMA table_info(members)")]:
        con.execute("ALTER TABLE members ADD COLUMN skill_evidence TEXT")
    # databases from the first version: old software-only skill names -> work types for any major
    old = {"Frontend": "Technical & Building", "Backend": "Technical & Building", "UI/UX Design": "Design & Visuals",
           "Data Analysis": "Data & Analysis", "Testing/QA": "Review & Testing"}
    for a, b in old.items():
        con.execute("UPDATE tasks SET skill=? WHERE skill=?", (b, a))
    con.execute("UPDATE members SET skills=NULL WHERE skills IS NOT NULL AND skills NOT LIKE '%Design & Visuals%'")
    for r in con.execute("SELECT id FROM projects WHERE join_token IS NULL").fetchall():
        import secrets
        con.execute("UPDATE projects SET join_token=? WHERE id=?", (secrets.token_urlsafe(9), r["id"]))
    con.commit()


# ---------------------------------------------------------------- demo clock
def clock_offset_hours(con):
    row = con.execute("SELECT value FROM meta WHERE key='clock_offset'").fetchone()
    return float(row["value"]) if row else 0.0


def now(con=None):
    """Current time = real time + the demo clock offset (lets the class see 12 h / 24 h / 48 h rules)."""
    con = con or get_db()
    return datetime.now().replace(microsecond=0) + timedelta(hours=clock_offset_hours(con))


def set_clock_offset(con, hours):
    con.execute("INSERT INTO meta(key, value) VALUES('clock_offset', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(hours),))
    con.commit()


def iso(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def parse(ts):
    return datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")


def due_end(due_date):
    """A task due on a date is due at 23:59 that day."""
    return datetime.strptime(due_date, "%Y-%m-%d").replace(hour=23, minute=59)


# ---------------------------------------------------------------- audit
def log(con, project_id, actor, action, task_id=None, before=None, after=None, ts=None):
    con.execute(
        "INSERT INTO audit(project_id, actor, task_id, action, before, after, ts) VALUES (?,?,?,?,?,?,?)",
        (project_id, str(actor), task_id, action,
         json.dumps(before) if before is not None else None,
         json.dumps(after) if after is not None else None,
         ts or iso(now(con))))


def notify(con, user_id, project_id, message, link=None):
    con.execute("INSERT INTO notifications(user_id, project_id, message, link, created_at) VALUES (?,?,?,?,?)",
                (user_id, project_id, message, link, iso(now(con))))
