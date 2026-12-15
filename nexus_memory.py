"""What NEXUS remembers about a project: conversations, knowledge and phases.

New tables in the task database, with no schema-version change: older builds ignore them and backups
include them.
"""
import json
import sqlite3
from pathlib import Path

from supervisor_core import timestamp
from supervisor_evidence import redact

KINDS = ("requirement", "decision", "plan", "feature", "defect", "failure", "verification",
         "security-restriction", "config-revision", "milestone", "release")

MOVES = {
    "not_started": ("planned",),
    "planned": ("authorized", "blocked"),
    "authorized": ("in_development", "blocked"),
    "in_development": ("awaiting_verification", "blocked"),
    "awaiting_verification": ("verified", "correction_required", "blocked"),
    "correction_required": ("in_development", "blocked", "completed"),
    "blocked": ("authorized", "correction_required", "completed"),
    "verified": ("awaiting_acceptance", "completed", "correction_required"),
    "awaiting_acceptance": ("completed", "correction_required"),
    "completed": (),
}
NEEDS_EVIDENCE = ("verified", "completed")


class Memory:
    def __init__(self, database):
        Path(database).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(database, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS messages(
             id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL, conversation TEXT NOT NULL,
             body TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS knowledge(
             id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL, kind TEXT NOT NULL,
             text TEXT NOT NULL, mission INTEGER, time TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS phases(
             id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL, goal TEXT NOT NULL,
             position INTEGER NOT NULL, title TEXT NOT NULL, instructions TEXT NOT NULL,
             acceptance TEXT NOT NULL, depends_on TEXT NOT NULL, state TEXT NOT NULL,
             mission INTEGER, evidence TEXT, updated TEXT NOT NULL);
        """)

    def close(self):
        self.db.close()

    def record(self, message):
        with self.db:
            self.db.execute("INSERT INTO messages(project,conversation,body) VALUES(?,?,?)",
                            (message["project"], message["conversation"],
                             json.dumps(message, ensure_ascii=False)))

    def conversation(self, conversation):
        return [json.loads(row["body"]) for row in self.db.execute(
            "SELECT body FROM messages WHERE conversation=? ORDER BY id", (conversation,))]

    def conversations(self, project):
        return [row[0] for row in self.db.execute(
            "SELECT conversation FROM messages WHERE project=? GROUP BY conversation ORDER BY MIN(id)",
            (project,))]

    def remember(self, project, kind, text, mission=None):
        if kind not in KINDS:
            raise ValueError("Unknown kind of project knowledge")
        with self.db:
            self.db.execute("INSERT INTO knowledge(project,kind,text,mission,time) VALUES(?,?,?,?,?)",
                            (project, kind, redact(str(text))[:4000], mission, timestamp()))

    def recall(self, project, limit=50):
        rows = self.db.execute("SELECT kind,text,mission,time FROM knowledge WHERE project=? "
                               "ORDER BY id DESC LIMIT ?", (project, limit)).fetchall()
        return [dict(row) for row in reversed(rows)]

    def plan(self, project, goal, phases):
        """Store a roadmap. depends_on holds positions of earlier phases in the same list."""
        for position, phase in enumerate(phases):
            if any(not 0 <= d < position for d in phase.get("depends_on", [])):
                raise ValueError("A phase may only depend on an earlier phase")
        ids = []
        with self.db:
            for position, phase in enumerate(phases):
                needs = [ids[d] for d in phase.get("depends_on", [])]
                cursor = self.db.execute(
                    "INSERT INTO phases(project,goal,position,title,instructions,acceptance,depends_on,state,"
                    "updated) VALUES(?,?,?,?,?,?,?,'planned',?)",
                    (project, redact(goal)[:4000], position, redact(phase["title"])[:200],
                     redact(phase["instructions"])[:8000], json.dumps([redact(str(x))[:1000] for x in phase["acceptance"]]),
                     json.dumps(needs), timestamp()))
                ids.append(cursor.lastrowid)
        return ids

    def phase(self, ident):
        row = self.db.execute("SELECT * FROM phases WHERE id=?", (ident,)).fetchone()
        if row is None:
            raise ValueError("Unknown phase")
        phase = dict(row)
        phase["acceptance"] = json.loads(phase["acceptance"])
        phase["depends_on"] = json.loads(phase["depends_on"])
        return phase

    def phases(self, project):
        return [self.phase(row[0]) for row in self.db.execute(
            "SELECT id FROM phases WHERE project=? ORDER BY id", (project,))]

    def next_phase(self, project, goal=None):
        done = {p["id"] for p in self.phases(project) if p["state"] == "completed"}
        return next((p for p in self.phases(project)
                     if p["state"] == "planned" and goal in (None, p["goal"])
                     and done.issuperset(p["depends_on"])), None)

    def set_phase(self, ident, state, evidence=None, mission=None):
        phase = self.phase(ident)
        evidence = evidence or phase["evidence"]
        if state in NEEDS_EVIDENCE and not evidence:
            raise ValueError("A phase cannot be %s without verification evidence" % state)
        if state not in MOVES[phase["state"]]:
            raise ValueError("A phase cannot move from %s to %s" % (phase["state"], state))
        with self.db:
            self.db.execute("UPDATE phases SET state=?,evidence=?,mission=COALESCE(?,mission),updated=? "
                            "WHERE id=?", (state, evidence, mission, timestamp(), ident))
