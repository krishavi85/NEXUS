"""The one message format between the owner, supervisor, engineer and verifier.

Every message is redacted here, so nothing secret reaches the store, a screen or the other model.
"""
import datetime as dt

from supervisor_evidence import redact

AGENTS = ("owner", "supervisor", "engineer", "verifier")
STATUSES = ("requested", "succeeded", "failed", "blocked")
LIMIT = 16000


def _text(value):
    return redact(str(value))[:LIMIT]


def message(*, project, mission, sender, recipient, conversation, objective, phase, instructions,
            constraints=(), deliverables=(), verification=(), status="requested", evidence=()):
    if sender not in AGENTS or recipient not in AGENTS:
        raise ValueError("Unknown agent")
    if status not in STATUSES:
        raise ValueError("Unknown execution status")
    if not str(project).strip() or not str(conversation).strip():
        raise ValueError("A message needs its project and conversation")
    return {"project": str(project), "mission": mission, "sender": sender, "recipient": recipient,
            "conversation": str(conversation), "objective": _text(objective), "phase": phase,
            "instructions": _text(instructions), "constraints": [_text(x) for x in constraints],
            "deliverables": [_text(x) for x in deliverables], "verification": [_text(x) for x in verification],
            "status": status, "evidence": [str(x) for x in evidence],
            "time": dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")}
