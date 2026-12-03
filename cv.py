"""The CV is the profile (team decision, replaces D6).

The CV is read on the computer running TaskMate and turned into 8 work-type
ratings (1-5) that fit any major. The file is kept in the student's PRIVATE
folder (only the owner can open it) and is never sent to the AI.
"""
import io
import re
import zipfile

from services import SKILLS, RuleError

MAX_CV = 10 * 1024 * 1024

KEYWORDS = {
    "Research": ["research", "literature review", "survey", "interview", "thesis", "academic", "fieldwork",
                 "laboratory", "experiment", "case study", "seminar", "investigation"],
    "Writing": ["writing", "writer", "editor", "editing", "journalism", "blog", "article", "copywriting",
                "documentation", "publication", "content", "translation", "essay"],
    "Presentation": ["presentation", "public speaking", "pitch", "teaching", "tutor", "workshop", "conference",
                     "lecture", "debate", "mentor", "sales", "guide"],
    "Design & Visuals": ["design", "figma", "photoshop", "illustrator", "canva", "ux", "ui", "graphic",
                         "video editing", "photography", "autocad", "animation", "drawing"],
    "Data & Analysis": ["data", "excel", "statistics", "spss", "analysis", "analytics", "accounting", "finance",
                        "tableau", "power bi", "matlab", "budget", "economics"],
    "Technical & Building": ["programming", "software", "python", "java", "javascript", "c++", "c#", "sql", "html",
                             "engineering", "arduino", "electronics", "react", "prototype", "development"],
    "Organization & Planning": ["project management", "coordinator", "coordination", "planning", "scheduling",
                                "leadership", "team lead", "event", "logistics", "organized", "scrum", "agile",
                                "manager", "volunteer"],
    "Review & Testing": ["testing", "qa", "quality", "proofreading", "review", "audit", "compliance", "evaluation",
                         "inspection", "peer review", "validation"],
}


def extract_text(file_storage):
    name = (file_storage.filename or "").lower()
    data = file_storage.read()
    file_storage.data_bytes = data
    if not data:
        raise RuleError("The CV file is empty")
    if len(data) > MAX_CV:
        raise RuleError("The CV is larger than 10 MB")
    if name.endswith(".pdf"):
        try:
            from pypdf import PdfReader
        except ImportError:
            raise RuleError("Reading PDF needs the pypdf package (pip install -r requirements.txt). "
                            "Upload a DOCX instead.")
        try:
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join((p.extract_text() or "") for p in reader.pages)
        except Exception:
            raise RuleError("This PDF could not be read. Try a DOCX, or a PDF saved from Word or Google Docs.")
        if len(text.strip()) < 30:
            raise RuleError("No text found in this PDF (it may be a scanned image). Upload a DOCX or a text-based PDF.")
        return text
    if name.endswith(".docx"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                xml = z.read("word/document.xml").decode("utf8", "ignore")
        except (zipfile.BadZipFile, KeyError):
            raise RuleError("This DOCX could not be read")
        return re.sub(r"<[^>]+>", " ", xml.replace("</w:p>", "\n"))
    if name.endswith(".txt"):
        return data.decode("utf8", "ignore")
    raise RuleError("Upload your CV as PDF, DOCX or TXT")


def _count(text, word):
    # word boundaries that also work for c#, c++, .net, node.js
    pattern = r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])"
    return 1 if re.search(pattern, text) else 0


def suggest(text):
    """Returns ({skill: 1-5}, {skill: [matched keywords]})."""
    t = text.lower()
    ratings, found = {}, {}
    for skill in SKILLS:
        hits = [w for w in KEYWORDS[skill] if _count(t, w)]
        n = len(hits)
        ratings[skill] = 1 if n == 0 else 2 if n == 1 else 3 if n == 2 else 4 if n <= 4 else 5
        found[skill] = hits[:4]
    return ratings, found


def save_cv(con, pid, uid, file_storage):
    """Upload = profile. Stores the CV privately and sets the 8 work-type ratings."""
    import os
    import uuid
    import services as S
    from db import iso, log, now
    S.require_member(con, pid, uid)
    text = extract_text(file_storage)
    ratings, found = suggest(text)
    name = os.path.basename(file_storage.filename)
    ext = name.rsplit(".", 1)[-1].lower()
    folder = os.path.join(S.UPLOAD_DIR, str(pid), str(uid))
    os.makedirs(folder, exist_ok=True)
    stored = f"cv-{uuid.uuid4().hex}.{ext}"
    with open(os.path.join(folder, stored), "wb") as fh:
        fh.write(file_storage.data_bytes)
    con.execute("DELETE FROM files WHERE project_id=? AND owner_id=? AND kind='cv'", (pid, uid))
    con.execute("INSERT INTO files(project_id, owner_id, filename, stored_name, size, uploaded_at, kind) "
                "VALUES (?,?,?,?,?,?, 'cv')", (pid, uid, name, stored, len(file_storage.data_bytes), iso(now(con))))
    con.execute("UPDATE members SET skills=?, skill_evidence=? WHERE project_id=? AND user_id=?",
                (__import__("json").dumps(ratings), __import__("json").dumps(found), pid, uid))
    log(con, pid, uid, "cv_uploaded", after={"profile": ratings, "stored": "private", "sent_to_ai": False})
    con.commit()
    return ratings, found
