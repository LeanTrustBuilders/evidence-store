"""The check of a pull request: against the commit its merge commit was made on, not the base branch as it is when the
check runs. GitHub makes the merge commit (`refs/pull/N/merge`) when the pull request is opened or pushed to; a store
written to by an intake bot gains records on the base branch while the check waits for a runner, and those records,
absent from the merge commit, read as removed against `origin/main`."""
from __future__ import annotations

import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from evidence_core import Dataset, with_id
from evidence_core import records as rec
from evidence_core import store as sto

from evidence_store.cli import main

V = Path(__file__).parent / "vectors"
A = Dataset.load(V / "fixture-a")


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with redirect_stdout(out):
        code = main(list(argv))
    return code, out.getvalue()


def review(name: str, login: str, at: str) -> dict:
    return with_id({"schema": rec.SCHEMA, "kind": "review", "verdict": "accept", "rubric": "ltb-rubric/1",
                    "subject": rec.subject_from_decl(A.by_name[name], A),
                    "by": {"kind": "person", "identity": {"kind": "github", "id": login}}, "at": at})


class MergeBaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        self.store_dir = self.repo / "evidence"
        sto.Store.init(self.store_dir, sto.default_config("owner/lib", "Fixture", "Fixture"))
        sto.Store.load(self.store_dir).add([review("Fixture.double", "someone", "2026-12-01T10:00:00Z")])
        self.git("init", "-q", "-b", "main")
        self.commit("a review")
        # the pull request: one review by its author, on a branch from main
        self.git("switch", "-q", "-c", "pr")
        sto.Store.load(self.store_dir).add([review("Fixture.triple", "author", "2026-12-02T10:00:00Z")])
        self.commit("the pull request's review")
        # GitHub's merge commit, made when the pull request is opened, on main as it is then
        self.git("switch", "-q", "--detach", "main")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "merge", "-q", "--no-ff", "-m", "merge", "pr")
        self.merge = self.git("rev-parse", "HEAD")
        # then, while the check waits for a runner, the intake bot pushes a record to main
        self.git("switch", "-q", "main")
        sto.Store.load(self.store_dir).add([review("Fixture.one", "someone-else", "2026-12-03T10:00:00Z")])
        self.commit("evidence: 1 record from issues")
        # the check runs on the merge commit, with main fetched now
        self.git("checkout", "-q", "--detach", self.merge)

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(self, message: str) -> None:
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", message)

    def check(self, *args: str) -> tuple[int, str]:
        return run("check", "--repo-dir", str(self.repo), "--store", "evidence", "--author", "author", *args)

    def test_against_the_base_branch_now_a_record_pushed_since_reads_as_removed(self):
        code, out = self.check("--base", "main")
        self.assertEqual(code, 1)
        self.assertIn("was removed", out)
        self.assertIn("1 problems", out)

    def test_against_the_merge_commits_base_parent_the_change_is_the_pull_requests(self):
        code, out = self.check("--merge-base", "main")
        self.assertEqual(code, 0, out)
        self.assertIn("2 records, 1 new since " + self.git("rev-parse", "HEAD^1"), out)

    def test_a_record_the_pull_request_does_remove_still_fails(self):
        (self.store_dir / "records").mkdir(exist_ok=True)
        for f in self.store_dir.rglob("*.jsonl"):
            lines = [line for line in f.read_text().splitlines() if "someone\"" not in line]
            f.write_text("".join(line + "\n" for line in lines))
        code, out = self.check("--merge-base", "main")
        self.assertEqual(code, 1)
        self.assertIn("was removed", out)

    def test_base_and_merge_base_do_not_go_together(self):
        with self.assertRaises(SystemExit):
            self.check("--base", "main", "--merge-base", "main")


if __name__ == "__main__":
    unittest.main()
