"""AI review of a submitted deliverable (team change C7).

  * Not enough information (no readable text, images, ZIP, very short file):
    the task is confirmed because the file is not empty, and the student is told so.
  * Enough information: the reviewer gives feedback. Complete -> Done (AI-confirmed).
    Gaps -> stays Submitted with the feedback; a teammate can still confirm or send back.

With GEMINI_API_KEY the feedback comes from Gemini. Without a key a basic, honest
offline check is used (length + whether the file is about the task's topic).
The reviewer never rewrites or completes the student's work.
"""
import io
import re
import zipfile

import ai_planner

MIN_WORDS = 60
STOP = {"with", "from", "that", "this", "the", "and", "for", "into", "about", "your", "their", "build", "write",
        "create", "prepare", "design", "test", "review", "analyze", "analyse", "draft", "final", "project", "check",
        "make", "finish", "first", "plan", "summarize", "collect", "edit", "sample", "users", "user"}


def text_from_bytes(filename, data):
    name = filename.lower()
    try:
        if name.endswith(".txt"):
            return data.decode("utf8", "ignore")
        if name.endswith(".pdf"):
            from pypdf import PdfReader
            return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
        if name.endswith((".docx", ".pptx", ".xlsx")):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if name.endswith(".docx"):
                    parts = ["word/document.xml"]
                elif name.endswith(".pptx"):
                    parts = sorted(n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml", n))
                else:
                    parts = [n for n in z.namelist() if n in ("xl/sharedStrings.xml",)]
                xml = " ".join(z.read(p).decode("utf8", "ignore") for p in parts)
            return re.sub(r"<[^>]+>", " ", xml)
    except Exception:
        return ""
    return ""  # images, ZIP: no readable text


def _topics(task):
    words = re.findall(r"[A-Za-z][A-Za-z\-]{3,}", f"{task['title']} {task['description'] or ''}")
    out = []
    for w in words:
        w = w.lower()
        if w not in STOP and w not in out:
            out.append(w)
    return out[:8]


def _not_enough(provider, why):
    return {"decision": "done", "enough_info": False, "provider": provider,
            "headline": "Not enough information to judge this file",
            "feedback": f"{why} I'm confirming the task because the file is not empty. "
                        "A teammate can still open it and send it back if something is wrong.",
            "missing": []}


def offline_review(task, text):
    words = text.split()
    if len(words) < MIN_WORDS:
        return _not_enough("Basic check", "I could read only a little text in this file (images, slides with "
                                          "few words, or a ZIP).")
    low = text.lower()
    topics = _topics(task)
    hits = [w for w in topics if w[:6] in low]
    if topics and not hits:
        return {"decision": "needs_work", "enough_info": True, "provider": "Basic check",
                "headline": "This file may not match the task",
                "feedback": f"The file has {len(words)} words but does not mention the task's topic "
                            f"({', '.join(topics[:4])}). Did you upload the right file? "
                            "A teammate can still confirm it.",
                "missing": topics[:4]}
    return {"decision": "done", "enough_info": True, "provider": "Basic check",
            "headline": "Looks related to the task",
            "feedback": f"The file has {len(words)} words and covers: {', '.join(hits[:5]) or 'the task'}. "
                        "This is a basic check only; with the AI turned on (Gemini key) you get feedback on quality.",
            "missing": []}


PROMPT = """You review a university student's submitted deliverable for a group-project task.
Task: {title}
Task notes: {description}
Weight (share of the project, 1-10): {weight}

Submitted file text (may be cut):
\"\"\"{text}\"\"\"

Rules: do NOT rewrite or complete the work. Be kind, specific and short.
Return ONLY JSON:
{{"enough_information": true/false,  // false if the text is too short or unclear to judge
  "complete": true/false,            // does it reasonably fulfil the task?
  "feedback": "2-4 sentences of constructive feedback",
  "missing": ["short item", "..."]}}"""


def review(task, filename, data):
    text = text_from_bytes(filename, data)
    if not ai_planner.os.environ.get("GEMINI_API_KEY"):
        return offline_review(task, text)
    if len(text.split()) < 20:
        return _not_enough("Gemini", "I could not read enough text in this file to judge it.")
    prompt = PROMPT.format(title=task["title"], description=task["description"] or "-", weight=task["weight"],
                           text=text[:8000])
    last = None
    for _ in range(2):
        try:
            out = ai_planner.call_gemini(prompt)
            if not out.get("enough_information"):
                return _not_enough("Gemini", "The AI said it does not have enough information to judge this file.")
            ok = bool(out.get("complete"))
            return {"decision": "done" if ok else "needs_work", "enough_info": True, "provider": "Gemini",
                    "headline": "Looks complete" if ok else "Needs a bit more work",
                    "feedback": str(out.get("feedback", ""))[:800],
                    "missing": [str(m)[:120] for m in (out.get("missing") or [])][:5]}
        except (ai_planner.PlannerError, AttributeError) as e:
            last = e
    r = offline_review(task, text)
    r["feedback"] = "(The AI did not answer, so a basic check was used.) " + r["feedback"]
    return r
