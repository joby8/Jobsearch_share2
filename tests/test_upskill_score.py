"""Tests for tools/upskill_score.py - /upskill's weighted gap arithmetic."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parent.parent
TOOL = REPO / "tools" / "upskill_score.py"


def skill(name, source="inferred"):
    return {"skill": name, "source": source}


class UpskillScore(unittest.TestCase):
    def run_tool(self, jobs, expect=0):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.json"
            path.write_text(json.dumps(jobs), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(TOOL), "--jobs", str(path)], capture_output=True, text=True
            )
        self.assertEqual(proc.returncode, expect, proc.stderr)
        return json.loads(proc.stdout) if expect == 0 else proc

    def test_sum_of_weights_across_jobs(self):
        out = self.run_tool([
            {"job": "A", "fit_rating": "60", "skills": [skill("Kubernetes", "recorded")]},
            {"job": "B", "fit_rating": 80, "skills": [skill("kubernetes "), skill("AWS")]},
        ])
        k8s = out["skills"][0]
        self.assertEqual(k8s, {"skill": "Kubernetes", "score": 0.6, "jobs": 2,
                               "recorded": 1, "inferred": 1})
        self.assertEqual(out["skills"][1]["skill"], "AWS")
        self.assertEqual(out["skills"][1]["score"], 0.2)

    def test_blank_fit_falls_back_to_rank_score_then_skips(self):
        out = self.run_tool([
            {"job": "A", "fit_rating": "", "rank_score": 50, "skills": [skill("C")]},
            {"job": "B", "fit_rating": None, "rank_score": None, "skills": [skill("C")]},
            {"job": "C", "fit_rating": "Good Fit", "skills": [skill("C")]},
        ])
        self.assertEqual(out["skills"][0]["score"], 0.5)
        self.assertEqual(out["skills"][0]["jobs"], 1)
        self.assertEqual(out["skipped_no_fit"], 2)

    def test_fit_rating_wins_over_rank_score(self):
        out = self.run_tool([{"job": "A", "fit_rating": "90", "rank_score": 40,
                              "skills": [skill("C")]}])
        self.assertEqual(out["skills"][0]["score"], 0.1)

    def test_skill_counts_once_per_job_and_recorded_wins(self):
        out = self.run_tool([{"job": "A", "fit_rating": 50,
                              "skills": [skill("SQL"), skill("sql", "recorded")]}])
        self.assertEqual(out["skills"], [{"skill": "SQL", "score": 0.5, "jobs": 1,
                                          "recorded": 1, "inferred": 0}])

    def test_bad_source_is_rejected(self):
        self.run_tool([{"job": "A", "fit_rating": 50, "skills": [skill("C", "guess")]}], expect=1)


if __name__ == "__main__":
    unittest.main()
