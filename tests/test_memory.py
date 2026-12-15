import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import nexus_protocol as protocol
from nexus_memory import Memory
from supervisor_core import Store


def message(**changes):
    values = dict(project="calc", mission=1, sender="supervisor", recipient="engineer", conversation="c1",
                  objective="fix add", phase=1, instructions="Make add return the sum.")
    values.update(changes)
    return protocol.message(**values)


class ProtocolTests(unittest.TestCase):
    def test_a_message_carries_every_required_field(self):
        built = message()
        for name in ("project", "mission", "sender", "recipient", "conversation", "objective", "phase",
                     "instructions", "constraints", "deliverables", "verification", "status", "evidence", "time"):
            self.assertIn(name, built)

    def test_unknown_agents_and_statuses_are_refused(self):
        for bad in ({"sender": "somebody"}, {"recipient": ""}, {"status": "done-probably"}, {"project": " "}):
            with self.assertRaises(ValueError, msg=bad):
                message(**bad)

    def test_secrets_never_enter_a_message(self):
        built = message(instructions="use this\napi_key = sk-abcdefghijklmnopqrstuvwxyz012345\nthen test")
        self.assertNotIn("sk-abcdefghij", built["instructions"])


class MemoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.database = Path(temp.name) / "supervisor.sqlite3"

    def open(self):
        memory = Memory(self.database)
        self.addCleanup(memory.close)
        return memory

    def test_the_conversation_and_knowledge_survive_a_restart(self):
        first = self.open()
        first.record(message())
        first.record(message(sender="engineer", recipient="supervisor", instructions="Changed calc.py"))
        first.remember("calc", "decision", "Use integers only", mission=1)
        first.close()
        second = self.open()
        self.assertEqual([m["instructions"] for m in second.conversation("c1")],
                         ["Make add return the sum.", "Changed calc.py"])
        self.assertEqual([k["text"] for k in second.recall("calc")], ["Use integers only"])

    def test_projects_do_not_see_each_other(self):
        memory = self.open()
        memory.remember("calc", "defect", "add subtracts")
        self.assertEqual(memory.recall("other"), [])

    def test_only_known_kinds_are_remembered(self):
        with self.assertRaises(ValueError):
            self.open().remember("calc", "gossip", "x")

    def test_the_existing_task_database_keeps_its_version(self):
        store = Store(self.database)
        store.queue("calc", "fix add")
        store.close()
        self.open().remember("calc", "milestone", "started")
        db = sqlite3.connect(self.database)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 1)

    def test_acceptance_criteria_are_redacted_too(self):
        memory = self.open()
        ident = memory.plan("calc", "goal", [
            {"title": "one", "instructions": "a", "acceptance": ["password=LEAK_store"]}])[0]
        self.assertNotIn("LEAK_store", json.dumps(memory.phase(ident)))

    def test_a_phase_cannot_be_completed_without_evidence(self):
        memory = self.open()
        first, second = memory.plan("calc", "goal", [
            {"title": "one", "instructions": "a", "acceptance": ["x"]},
            {"title": "two", "instructions": "b", "acceptance": ["y"], "depends_on": [0]}])
        self.assertEqual(memory.next_phase("calc")["id"], first)
        with self.assertRaisesRegex(ValueError, "evidence"):
            memory.set_phase(first, "completed")
        with self.assertRaisesRegex(ValueError, "cannot move"):
            memory.set_phase(second, "verified", evidence="r.json")
        for state in ("authorized", "in_development", "awaiting_verification"):
            memory.set_phase(first, state)
        memory.set_phase(first, "verified", evidence="round-1.json")
        memory.set_phase(first, "awaiting_acceptance")
        self.assertIsNone(memory.next_phase("calc"))       # the second waits for the first to be completed
        memory.set_phase(first, "completed")
        self.assertEqual(memory.next_phase("calc")["id"], second)


if __name__ == "__main__":
    unittest.main()
