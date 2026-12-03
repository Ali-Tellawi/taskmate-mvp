"""TaskMate assistant: the side chat (team change C8).

Answers questions about the team's own project ("What did Omar do?", "Did I finish my
tasks?", "How do I manage this task?", "It's too much for me") and teaches project
management. It never does the assignment for the student.

Privacy: before anything is sent to Gemini, real names are replaced with "Member A/B..."
and put back in the answer. Without GEMINI_API_KEY a built-in offline assistant answers
from the same project data.
"""
import json
import re
from datetime import timedelta

import ai_planner
import services as S
from db import due_end, iso, now, parse


# ---------------------------------------------------------------- project facts
def facts(con, pid, uid):
    p = S.project(con, pid)
    ms = S.members(con, pid)
    ts = [t for t in S.tasks(con, pid) if t["agreed"]]
    draft = [t for t in S.tasks(con, pid) if not t["agreed"]]
    t_now = now(con)
    bal = S.balance(con, pid)
    by_member = {}
    for m in ms:
        mine = [t for t in ts if t["owner_id"] == m["id"]]
        by_member[m["id"]] = {
            "member": m, "tasks": mine,
            "done": [t for t in mine if t["stage"] == "done"],
            "submitted": [t for t in mine if t["stage"] == "submitted"],
            "open": [t for t in mine if t["stage"] in ("todo", "in_progress")],
            "overdue": [t for t in mine if t["stage"] in ("todo", "in_progress") and due_end(t["due"]) < t_now],
            "load": sum(t["weight"] for t in mine),
            "done_weight": sum(t["weight"] for t in mine if t["stage"] == "done"),
        }
    dev = {m["member_id"]: m["deviation"] for m in bal["members"]}
    return {"project": p, "members": ms, "tasks": ts, "draft": draft, "by": by_member, "now": t_now,
            "me": uid, "balance": bal, "dev": dev,
            "unassigned": [t for t in ts if t["owner_id"] is None]}


def _days_left(f, t):
    return (due_end(t["due"]) - f["now"]).total_seconds() / 86400


def _date(s):
    from datetime import datetime
    return datetime.strptime(s, "%Y-%m-%d").strftime("%b %d").replace(" 0", " ")


def _when(f, t):
    d = _days_left(f, t)
    if d < 0:
        return f"overdue since {_date(t['due'])}"
    if d < 1:
        return "due today"
    return f"due {_date(t['due'])}, in {int(d)} day{'s' if int(d) != 1 else ''}"


def _member_report(f, mid, you=False):
    b = f["by"][mid]
    name = "You" if you else b["member"]["name"].split()[0]
    have = "have" if you else "has"
    lines = [f"{name} {have} {len(b['tasks'])} task(s), weight {b['load']} "
             f"({f['dev'].get(mid, 0) * 100:+.0f}% vs the team average)."]
    if b["done"]:
        lines.append("Done: " + "; ".join(t["title"] for t in b["done"]) + ".")
    if b["submitted"]:
        lines.append("Waiting for review: " + "; ".join(t["title"] for t in b["submitted"]) + ".")
    if b["open"]:
        lines.append("Still open: " + "; ".join(f"{t['title']} ({_when(f, t)})" for t in b["open"]) + ".")
    if not b["open"] and not b["submitted"] and b["tasks"]:
        lines.append(f"{'You have' if you else name + ' has'} finished all assigned tasks so far.")
    if b["overdue"]:
        lines.append(f"⚠ Overdue: {', '.join(t['title'] for t in b['overdue'])}.")
    return "\n".join(lines)


# ---------------------------------------------------------------- offline assistant
def _find_member(f, q):
    ql = q.lower()
    for m in f["members"]:
        if m["id"] == f["me"]:
            continue
        first = m["name"].split()[0].lower()
        if re.search(rf"\b{re.escape(first)}\b", ql) or m["name"].lower() in ql:
            return m["id"]
    return None


_COMMON = {"with", "from", "that", "this", "task", "final", "users", "user", "part", "about", "into", "your",
           "their", "them", "have", "make", "want", "need", "help", "maybe", "someone", "think"}


def _find_task(f, q, only_mine=False):
    ql = q.lower()
    best, score = None, 0
    for t in f["tasks"] + f["draft"]:
        if only_mine and t["owner_id"] != f["me"]:
            continue
        words = [w for w in re.findall(r"[a-z]{4,}", t["title"].lower()) if w not in _COMMON]
        s = sum(1 for w in words if w in ql)
        if s > score:
            best, score = t, s
    return best if score else None


def _manage_steps(f, t):
    days = max(_days_left(f, t), 0)
    w = t["weight"]
    steps = ["1. Write down what “done” means for this task in one sentence (check the assignment).",
             "2. Break it into 3–4 small steps you can each finish in one sitting.",
             f"3. Put dates on them: aim to have a first draft at about the halfway point "
             f"({max(int(days / 2), 0)} day(s) from now) so a teammate can look at it early.",
             "4. Start with the step you are least sure about; ask for help early, not the night before.",
             "5. Upload the result on the board: the AI and your teammates will review it."]
    head = f"“{t['title']}” (weight {w}, {_when(f, t)})."
    if w >= 7:
        steps.append("This is a big task. If it feels like too much, use Split on the board and hand one part "
                     "to a teammate with Trade.")
    return head + "\n" + "\n".join(steps)


def offline_answer(f, q):
    ql = q.lower()
    me = f["me"]
    mine = f["by"][me]
    other = _find_member(f, q)
    if other and re.search(r"finish|done|complete|did|do|doing|work|progress|late|behind|contribut|status", ql):
        return _member_report(f, other)
    if re.search(r"too (much|big|hard)|can'?t|cannot|split|separate|share it|help me with|overwhelm|stuck|divide",
                 ql):
        t = _find_task(f, q, only_mine=True) or (max(mine["open"], key=lambda x: x["weight"]) if mine["open"] else None)
        if not t:
            return "You have no open tasks right now, so there is nothing to split. Check Unassigned on the board."
        others = sorted((b for k, b in f["by"].items() if k != me and b["member"]["skills"]),
                        key=lambda b: b["load"])
        who = others[0]["member"]["name"].split()[0] if others else "a teammate"
        return (f"Let's make “{t['title']}” (weight {t['weight']}) manageable:\n"
                f"1. On the board, click Split on the task and cut it into two parts, e.g. weights "
                f"{t['weight'] - t['weight'] // 2} + {t['weight'] // 2}. Your total stays the same.\n"
                f"2. Offer one part with Trade. {who} has the lowest workload right now ({others[0]['load'] if others else 0}),"
                f" so they are a fair person to ask.\n"
                "3. If you trade it for one of their smaller tasks, the balance stays fair; a hand-over moves weight to them.\n"
                "4. Agree in your group chat who does what, then keep the board updated.")
    if re.search(r"\b(i|my|me|mine)\b", ql) and re.search(r"finish|done|complete|left|remain|should|next|todo|to do|open",
                                                           ql):
        return _member_report(f, me, you=True)
    if re.search(r"how|manage|start|organi[sz]e|approach|plan this|tips?", ql):
        t = _find_task(f, q) or (min(mine["open"], key=lambda x: x["due"]) if mine["open"] else None)
        if t:
            return _manage_steps(f, t)
        return ("A simple way to manage any task: define “done”, split it into 3–4 steps, put a date "
                "on each step, share a first draft early, then upload the final file on the board.")
    if re.search(r"fair|balance|workload|equal|carry|free.?rid", ql):
        lines = [f"{b['member']['name'].split()[0]}: weight {b['load']} ({f['dev'].get(k, 0) * 100:+.0f}%)"
                 for k, b in f["by"].items() if b["member"]["skills"]]
        ok = f["balance"]["all_balanced"]
        return ("Workload right now (±10% of the average is fair):\n" + "\n".join(lines) +
                ("\nEveryone is within the fair band." if ok else
                 "\nSomeone is outside ±10%. Trades or a hand-over of a small task can fix it."))
    if re.search(r"deadline|due|this week|next|upcoming|soon|when", ql):
        upcoming = sorted([t for t in f["tasks"] if t["stage"] in ("todo", "in_progress")], key=lambda t: t["due"])[:6]
        if not upcoming:
            return f"No open tasks. The project deadline is {f['project']['deadline']}."
        names = {m["id"]: m["name"].split()[0] for m in f["members"]}
        return (f"Project deadline: {f['project']['deadline']}. Next open tasks:\n" +
                "\n".join(f"• {t['title']} – {names.get(t['owner_id'], 'Unassigned')}, {_when(f, t)}"
                          for t in upcoming))
    if re.search(r"team|everyone|overall|summary|who|status|progress", ql):
        return "\n\n".join(_member_report(f, k, you=(k == me)) for k, b in f["by"].items() if b["tasks"])
    if other:
        return _member_report(f, other)
    return ("I can help with your team project. Try:\n• “What did Omar do?” or “Did Lior finish "
            "his tasks?”\n• “Did I finish my tasks?”\n• “How do I manage my next "
            "task?”\n• “My task is too big, can I split it?”\n• “Is the workload "
            "fair?” or “What is due this week?”")


# ---------------------------------------------------------------- Gemini assistant (pseudonymised)
def _aliases(f):
    out = {}
    order = sorted(f["members"], key=lambda m: (m["id"] != f["me"], m["id"]))
    for i, m in enumerate(order):
        out[m["id"]] = f"Member {chr(65 + i)}"
    return out


def _pseudonymise(text, f, alias):
    for m in sorted(f["members"], key=lambda m: -len(m["name"])):
        a = alias[m["id"]]
        text = re.sub(re.escape(m["name"]), a, text, flags=re.I)
        text = re.sub(rf"\b{re.escape(m['name'].split()[0])}\b", a, text, flags=re.I)
    return text


def _restore(text, f, alias):
    for m in f["members"]:
        text = text.replace(alias[m["id"]], m["name"].split()[0])
    return text


def context_json(f, alias):
    return json.dumps({
        "today": iso(f["now"]), "project_deadline": f["project"]["deadline"],
        "you_are": alias[f["me"]],
        "members": [{"who": alias[k], "workload": b["load"], "vs_average_pct": round(f["dev"].get(k, 0) * 100),
                     "done_weight": b["done_weight"]} for k, b in f["by"].items()],
        "tasks": [{"title": t["title"], "owner": alias.get(t["owner_id"], "Unassigned"), "stage": t["stage"],
                   "weight": t["weight"], "due": t["due"], "work_type": t["skill"]} for t in f["tasks"]],
        "being_planned": [{"title": t["title"], "weight": t["weight"]} for t in f["draft"]],
    }, ensure_ascii=False)


SYSTEM = """You are TaskMate's assistant inside a student group-project app (students of any major).
You help the student manage the project and learn project-management habits: planning, splitting work,
timeboxing, asking for help early, fair workload. Answer ONLY from the project data below; if the data
does not say, say so. Never write, solve or complete the assignment itself; coach instead.
Point to app features when useful: Split and Trade on the board, Add the next part on the Plan page,
weight changes need everyone's approval. Be short (max ~120 words), friendly, use simple bullet points.
Members are pseudonymised as "Member A", "Member B"...; keep using those labels."""


def gemini_answer(f, q, history):
    alias = _aliases(f)
    convo = "\n".join(f"{'Student' if h['role'] == 'user' else 'Assistant'}: {_pseudonymise(h['content'], f, alias)}"
                      for h in history[-8:])
    prompt = (f"{SYSTEM}\n\nPROJECT DATA (JSON):\n{context_json(f, alias)}\n\nCONVERSATION SO FAR:\n{convo}\n\n"
              f"Student ({alias[f['me']]}): {_pseudonymise(q, f, alias)}\nAssistant:")
    text = ai_planner.call_gemini(prompt, json_mode=False, timeout=20, temperature=0.4)
    return _restore(text.strip(), f, alias)


# ---------------------------------------------------------------- entry points
def provider():
    return "Gemini" if ai_planner.os.environ.get("GEMINI_API_KEY") else "Offline assistant"


def ask(con, pid, uid, question):
    question = (question or "").strip()[:600]
    if not question:
        raise S.RuleError("Type a question")
    S.require_member(con, pid, uid)
    f = facts(con, pid, uid)
    hist = history(con, pid, uid)
    used = provider()
    if used == "Gemini":
        try:
            answer = gemini_answer(f, question, hist)
        except ai_planner.PlannerError:
            answer = "(The AI did not answer, here is what I can tell from the board.)\n" + offline_answer(f, question)
            used = "Offline assistant"
    else:
        answer = offline_answer(f, question)
    ts = iso(now(con))
    con.execute("INSERT INTO chat_messages(project_id, user_id, role, content, provider, ts) VALUES (?,?,?,?,?,?)",
                (pid, uid, "user", question, None, ts))
    con.execute("INSERT INTO chat_messages(project_id, user_id, role, content, provider, ts) VALUES (?,?,?,?,?,?)",
                (pid, uid, "assistant", answer, used, ts))
    con.commit()
    return answer, used


def history(con, pid, uid, limit=30):
    rows = con.execute("SELECT role, content, provider, ts FROM chat_messages WHERE project_id=? AND user_id=? "
                       "ORDER BY id DESC LIMIT ?", (pid, uid, limit)).fetchall()
    return [dict(r) for r in reversed(rows)]
