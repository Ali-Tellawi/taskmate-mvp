"""AI task breakdown for TaskMate (F2, BR-14).

The AI only SUGGESTS tasks, weights (1-10) and skill tags. It never assigns
owners (that is allocation.py) and never receives names or email addresses.

Providers:
  * Gemini  - used when the GEMINI_API_KEY environment variable is set.
  * Offline - a built-in rule-based planner, used when no key is set, so the
              app works with no account and no internet. It is labelled
              honestly in the UI as "Sample planner".
"""
import json
import os
import re
import urllib.error
import urllib.request

# Work types that fit any major (not only software projects)
SKILLS = ["Research", "Writing", "Presentation", "Design & Visuals",
          "Data & Analysis", "Technical & Building", "Organization & Planning", "Review & Testing"]

TIMEOUT_SECONDS = 15
MIN_TASKS, MAX_TASKS = 5, 30


class PlannerError(Exception):
    pass


def provider_name():
    return "Gemini" if os.environ.get("GEMINI_API_KEY") else "Sample planner"


# ---------------------------------------------------------------- validation
def validate(items):
    """Check the AI output against the schema. Returns a clean list or raises."""
    if isinstance(items, dict) and "tasks" in items:
        items = items["tasks"]
    if not isinstance(items, list):
        raise PlannerError("AI answer is not a list of tasks")
    clean = []
    for it in items:
        if not isinstance(it, dict):
            raise PlannerError("AI task is not an object")
        title = str(it.get("title", "")).strip()[:120]
        skill = it.get("skill")
        try:
            weight = int(it.get("weight"))
        except (TypeError, ValueError):
            raise PlannerError("AI task has no numeric weight")
        if not title or skill not in SKILLS or not 1 <= weight <= 10:
            raise PlannerError("AI task failed the schema check")
        clean.append({"title": title, "weight": weight, "skill": skill,
                      "description": str(it.get("description", "")).strip()[:300]})
    if not MIN_TASKS <= len(clean) <= MAX_TASKS:
        raise PlannerError(f"AI returned {len(clean)} tasks; expected {MIN_TASKS}-{MAX_TASKS}")
    return clean


# ---------------------------------------------------------------- payload
def build_payload(brief, deliverables, skill_profiles):
    """Anonymous payload: no names, no emails (BR-14)."""
    members = [{"member": f"Member {chr(65 + i)}", "skills": p}
               for i, p in enumerate(skill_profiles)]
    return {"brief": brief, "deliverables": deliverables, "team": members}


PROMPT = """You help a university student team (any major) plan a group project.
Break the project into {lo}-{hi} concrete tasks. For each task give:
- "title": short, starts with a verb
- "description": one sentence
- "skill": exactly one of {skills}
- "weight": integer 1-10 = the task's share of the project's effort and grade
Do NOT assign tasks to people. Do NOT do the work. Return ONLY JSON:
{{"tasks": [{{"title": "...", "description": "...", "skill": "...", "weight": 5}}]}}

Project (team skills are anonymous):
{payload}"""


def _call_gemini(payload):
    return call_gemini(PROMPT.format(lo=MIN_TASKS, hi=min(MAX_TASKS, 20), skills=json.dumps(SKILLS),
                                     payload=json.dumps(payload, ensure_ascii=False)))


def call_gemini(prompt, json_mode=True, timeout=TIMEOUT_SECONDS, temperature=0.3):
    """One Gemini request. Returns text (or parsed JSON when json_mode). Raises PlannerError."""
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise PlannerError("No GEMINI_API_KEY set")
    model = os.environ.get("GEMINI_MODEL", "gemini-3.6-flash")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    cfg = {"temperature": temperature}
    if json_mode:
        cfg["responseMimeType"] = "application/json"
    body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": cfg}
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key.strip()})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode())
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text) if json_mode else text
    except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as e:
        raise PlannerError(f"The AI did not answer in time or sent an invalid answer ({type(e).__name__})")


# ---------------------------------------------------------------- offline planner
_RULES = [
    (r"test|qa|quality|proofread|review|validat|evaluat|audit|bug", "Review & Testing"),
    (r"present|slides|deck|demo|pitch|video|speech|defen[cs]e", "Presentation"),
    (r"design|wireframe|mockup|visual|graphic|logo|poster|layout|illustrat", "Design & Visuals"),
    (r"data|analy|metric|statistic|survey results|budget|financ|chart|model", "Data & Analysis"),
    (r"code|implement|build|develop|prototype|api|database|app|website|software|circuit|experiment setup", "Technical & Building"),
    (r"plan|schedule|coordinat|organi[sz]|logistic|event|timeline|manage", "Organization & Planning"),
    (r"report|document|write|essay|readme|proposal|spec|article|paper|summary", "Writing"),
    (r"research|literature|interview|source|case study|background|field", "Research"),
]


def _skill_for(text):
    t = text.lower()
    for pattern, skill in _RULES:
        if re.search(pattern, t):
            return skill
    return "Research"


_TEMPLATES = {
    "Research": [("Collect sources for {d}", 3), ("Summarize findings for {d}", 3)],
    "Writing": [("Draft {d}", 5), ("Edit and proofread {d}", 2)],
    "Presentation": [("Build slides for {d}", 4), ("Rehearse {d}", 2)],
    "Design & Visuals": [("Sketch first ideas for {d}", 3), ("Create final visuals for {d}", 5)],
    "Data & Analysis": [("Prepare data for {d}", 4), ("Analyze results for {d}", 5)],
    "Technical & Building": [("Build {d}", 7), ("Fix and finish {d}", 4)],
    "Organization & Planning": [("Plan the schedule for {d}", 3), ("Coordinate the team for {d}", 3)],
    "Review & Testing": [("Review and test {d}", 3), ("Check {d} against the requirements", 3)],
}


def offline_plan(deliverables, extras=True):
    lines = [l.strip(" -•\t") for l in deliverables.splitlines() if l.strip(" -•\t")]
    if not lines:
        raise PlannerError("Add at least one deliverable first")
    tasks = []
    for d in lines:
        skill = _skill_for(d)
        d = re.sub(r"^(implementation|implement|development|build|creation) of (an? |the )?", "", d, flags=re.I)
        for title, w in _TEMPLATES[skill]:
            tasks.append({"title": title.format(d=d)[:120], "weight": w, "skill": skill,
                          "description": f"Suggested step for the deliverable \"{d}\"."})
    if not extras:
        return validate(tasks[:MAX_TASKS]) if len(tasks) >= MIN_TASKS else validate(
            tasks + [{"title": "Review the new part together", "weight": 2, "skill": "Review & Testing",
                      "description": "Check the new deliverables fit the rest of the project."}][:MAX_TASKS])
    tasks.append({"title": "Review the full project before submission", "weight": 4,
                  "skill": "Review & Testing", "description": "Check every deliverable fits together."})
    tasks.append({"title": "Prepare the final presentation", "weight": 4,
                  "skill": "Presentation", "description": "Slides and demo for the final defense."})
    return validate(tasks[:MAX_TASKS])


# ---------------------------------------------------------------- entry point
def generate(brief, deliverables, skill_profiles, first_part=True):
    """Returns (tasks, provider). One automatic retry, then PlannerError."""
    if not os.environ.get("GEMINI_API_KEY"):
        return offline_plan(deliverables, extras=first_part), "Sample planner"
    payload = build_payload(brief, deliverables, skill_profiles)
    last = None
    for _attempt in range(2):  # first try + one retry
        try:
            return validate(_call_gemini(payload)), "Gemini"
        except PlannerError as e:
            last = e
    raise last
