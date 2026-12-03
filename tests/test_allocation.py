import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from allocation import assign, balance_report  # noqa: E402

from ai_planner import SKILLS  # noqa: E402


def member(mid, strong):
    skills = {s: 2 for s in SKILLS}
    for s in strong:
        skills[s] = 5
    return {"id": mid, "skills": skills}


TEAM = [member(1, ["Technical & Building"]), member(2, ["Design & Visuals", "Organization & Planning"]),
        member(3, ["Review & Testing", "Data & Analysis"]), member(4, ["Writing", "Research"])]

TASKS = [
    {"id": 1, "weight": 8, "skill": "Technical & Building"},
    {"id": 2, "weight": 7, "skill": "Design & Visuals"},
    {"id": 3, "weight": 6, "skill": "Research"},
    {"id": 4, "weight": 5, "skill": "Review & Testing"},
    {"id": 5, "weight": 5, "skill": "Organization & Planning"},
    {"id": 6, "weight": 4, "skill": "Writing"},
    {"id": 7, "weight": 4, "skill": "Technical & Building"},
    {"id": 8, "weight": 3, "skill": "Presentation"},
    {"id": 9, "weight": 3, "skill": "Data & Analysis"},
    {"id": 10, "weight": 3, "skill": "Design & Visuals"},
    {"id": 11, "weight": 2, "skill": "Writing"},
    {"id": 12, "weight": 2, "skill": "Review & Testing"},
]


class AllocationTests(unittest.TestCase):
    def test_demo_set_is_balanced(self):  # AC-3a
        result = assign(TASKS, TEAM)
        self.assertTrue(result["report"]["all_balanced"], result["report"])
        self.assertTrue(all(v is not None for v in result["assignment"].values()))

    def test_deterministic(self):  # AC-3b
        a = assign(TASKS, TEAM)["assignment"]
        for _ in range(5):
            self.assertEqual(a, assign(list(reversed(TASKS)), list(reversed(TEAM)))["assignment"])

    def test_skill_match_used(self):
        result = assign(TASKS, TEAM)["assignment"]
        self.assertEqual(result[1], 1)  # big backend task -> backend member

    def test_impossible_balance_reports_outside(self):  # AC-3c
        tasks = [{"id": 1, "weight": 10, "skill": "Technical & Building"},
                 {"id": 2, "weight": 2, "skill": "Writing"}]
        rep = assign(tasks, TEAM[:2])["report"]
        self.assertFalse(rep["all_balanced"])
        self.assertEqual(sorted(rep["outside"]), [1, 2])

    def test_missing_members_leave_unassigned(self):  # BR-2
        result = assign(TASKS, TEAM[:2], missing_members=2)
        self.assertGreater(result["report"]["unassigned"], 0)
        self.assertIn(None, result["assignment"].values())

    def test_report_math(self):
        rep = balance_report({1: 11, 2: 9})
        self.assertAlmostEqual(rep["average"], 10)
        self.assertTrue(rep["all_balanced"])
        rep = balance_report({1: 12, 2: 8})
        self.assertFalse(rep["all_balanced"])


if __name__ == "__main__":
    unittest.main()
