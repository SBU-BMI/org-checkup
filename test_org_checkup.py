"""Offline tests. No network: gh and endoflife.date are mocked. Run: python3 -m unittest"""
import datetime as dt
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

import org_checkup as oc
from org_checkup import base_images, is_eol, match_cycle, parse_ref

TODAY = dt.date(2026, 12, 21)
DEBIAN = [{"cycle": "12", "codename": "Bookworm", "eol": "2028-06-30"},
          {"cycle": "10", "codename": "Buster", "eol": "2024-06-30"}]
PYTHON = [{"cycle": "3.10", "eol": "2026-10-31"}, {"cycle": "3.1", "eol": True},
          {"cycle": "3.8", "eol": "2024-10-07"}, {"cycle": "3.13", "eol": "2029-10-31"}]
EOL_DATA = {"python": PYTHON, "debian": DEBIAN}


def completed(stdout="", stderr="", code=0):
    return subprocess.CompletedProcess([], code, stdout, stderr)


def fake_gh(routes):
    """gh() stand-in: exact path -> response. Unknown path fails the test."""
    def _gh(path, raw=False):
        if path not in routes:
            raise AssertionError(f"unexpected gh call: {path}")
        return routes[path]
    return _gh


def tree(*paths, truncated=False):
    return {"tree": [{"path": p, "type": "blob"} for p in paths], "truncated": truncated}


class Parsers(unittest.TestCase):
    def test_base_images(self):
        df = "ARG V=3\nFROM --platform=$P python:3.8-slim AS build\nFROM build\nFROM scratch\nFROM node:${V}\nfrom \\\n  debian:buster\n"
        self.assertEqual(list(base_images(df)), ["python:3.8-slim", "debian:buster"])

    def test_parse_ref(self):
        self.assertEqual(parse_ref("docker.io/library/python:3.8@sha256:ab"), ("python", "3.8"))
        self.assertEqual(parse_ref("localhost:5000/app"), ("localhost:5000/app", None))
        self.assertEqual(parse_ref("ubuntu"), ("ubuntu", None))

    def test_match_cycle(self):
        self.assertEqual(match_cycle("3.10.4-slim", PYTHON)["cycle"], "3.10")  # not 3.1
        self.assertEqual(match_cycle("3.8", PYTHON)["cycle"], "3.8")
        self.assertEqual(match_cycle("buster-slim", DEBIAN)["cycle"], "10")
        self.assertEqual(match_cycle("12.5", DEBIAN)["cycle"], "12")
        self.assertIsNone(match_cycle("3.12", PYTHON))

    def test_eol_boundaries(self):
        self.assertTrue(is_eol({"eol": "2024-06-30"}, TODAY))
        self.assertTrue(is_eol({"eol": "2026-12-21"}, TODAY))   # EOL on the day itself
        self.assertFalse(is_eol({"eol": "2026-12-22"}, TODAY))  # one day left
        self.assertFalse(is_eol({"eol": "2028-06-30"}, TODAY))
        self.assertTrue(is_eol({"eol": True}, TODAY))
        self.assertFalse(is_eol({"eol": False}, TODAY))
        self.assertFalse(is_eol({"eol": None}, TODAY))
        self.assertFalse(is_eol({}, TODAY))


class Gh(unittest.TestCase):
    @mock.patch.dict(os.environ, {"GITHUB_TOKEN": "user-token", "GH_TOKEN": "other-token"})
    def test_gh_credentials_and_method(self):
        with mock.patch.object(oc.subprocess, "run", return_value=completed("[[1],[2]]")) as run:
            self.assertEqual(oc.gh("orgs/x/repos?per_page=100"), [[1], [2]])
        cmd, kw = run.call_args.args[0], run.call_args.kwargs
        self.assertEqual(cmd[:5], ["gh", "api", "-X", "GET", "orgs/x/repos?per_page=100"])  # read-only
        self.assertIn("--paginate", cmd)
        self.assertEqual(kw["env"]["GH_TOKEN"], "user-token")  # GITHUB_TOKEN wins over GH_TOKEN
        self.assertNotIn("shell", kw)

        with mock.patch.object(oc.subprocess, "run", return_value=completed("FROM x\n")) as run:
            self.assertEqual(oc.gh("repos/x/y/contents/Dockerfile", raw=True), "FROM x\n")
        cmd = run.call_args.args[0]
        self.assertIn("Accept: application/vnd.github.raw", cmd)
        self.assertNotIn("--paginate", cmd)
        self.assertNotIn("POST", cmd)

    @mock.patch.dict(os.environ, {"GITHUB_TOKEN": "user-token"})
    def test_api_failures(self):
        for err in ("gh: Not Found (HTTP 404)", "gh: Git Repository is empty. (HTTP 409)"):
            with mock.patch.object(oc.subprocess, "run", return_value=completed(stderr=err, code=1)):
                self.assertIsNone(oc.gh("repos/x/y/git/trees/main?recursive=1"))
        for err in ("gh: Bad credentials (HTTP 401)", "gh: API rate limit exceeded (HTTP 403)",
                    "gh: Server Error (HTTP 500)"):
            with mock.patch.object(oc.subprocess, "run", return_value=completed(stderr=err, code=1)):
                with self.assertRaises(SystemExit) as cm:
                    oc.gh("orgs/x/repos?per_page=100")
                self.assertIn(err, str(cm.exception))
                self.assertNotIn("user-token", str(cm.exception))


class Images(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(oc, "eol_cycles", side_effect=EOL_DATA.__getitem__)
        self.eol = p.start()
        self.addCleanup(p.stop)

    def test_check_image(self):
        self.assertEqual(oc.check_image("python:3.8-slim", TODAY), ("python:3.8-slim", "3.8", "2024-10-07"))
        self.assertEqual(oc.check_image("docker.io/library/debian:buster@sha256:ab", TODAY),
                         ("debian:buster", "10", "2024-06-30"))
        self.assertIsNone(oc.check_image("python:3.13", TODAY))     # supported
        self.assertIsNone(oc.check_image("python:3.99", TODAY))     # unknown cycle
        self.assertIsNone(oc.check_image("python:latest", TODAY))
        self.assertIsNone(oc.check_image("python", TODAY))          # untagged
        calls = self.eol.call_count
        self.assertIsNone(oc.check_image("myorg/python:3.8", TODAY))  # not a library image
        self.assertIsNone(oc.check_image("ghcr.io/x/tool:1.0", TODAY))
        self.assertEqual(self.eol.call_count, calls)  # non-allowlisted images never hit the EOL API

    def test_scan_repo(self):
        repo = {"name": "app", "default_branch": "feature/x"}
        base = "repos/org/app"
        routes = {
            f"{base}/git/trees/feature%2Fx?recursive=1": tree(
                ".github/workflows/ci.yml", "docker/Dockerfile.dev", "api.Dockerfile", "src/main.py"),
            f"{base}/contents/docker/Dockerfile.dev?ref=feature%2Fx": "FROM python:3.8 AS b\nFROM b\n",
            f"{base}/contents/api.Dockerfile?ref=feature%2Fx": "FROM debian:bookworm\n",
        }
        with mock.patch.object(oc, "gh", side_effect=fake_gh(routes)):
            self.assertEqual(oc.scan_repo("org", repo, TODAY),
                             (True, [("docker/Dockerfile.dev", "python:3.8", "3.8", "2024-10-07")]))

        cases = [("Jenkinsfile", True), (".circleci/config.yml", True),
                 (".github/workflows/README.md", False),  # not a workflow file
                 ("src/ci.yml", False)]
        for path, has_ci in cases:
            routes = {"repos/org/r/git/trees/main?recursive=1": tree(path)}
            with mock.patch.object(oc, "gh", side_effect=fake_gh(routes)):
                self.assertEqual(oc.scan_repo("org", {"name": "r", "default_branch": "main"}, TODAY), (has_ci, []))

        routes = {"repos/org/empty/git/trees/main?recursive=1": None}
        with mock.patch.object(oc, "gh", side_effect=fake_gh(routes)):
            self.assertEqual(oc.scan_repo("org", {"name": "empty", "default_branch": "main"}, TODAY), (False, []))

        routes = {"repos/org/big/git/trees/main?recursive=1": tree("Jenkinsfile", truncated=True)}
        err = io.StringIO()
        with mock.patch.object(oc, "gh", side_effect=fake_gh(routes)), redirect_stderr(err):
            oc.scan_repo("org", {"name": "big", "default_branch": "main"}, TODAY)
        self.assertIn("truncated for big", err.getvalue())


def pr(n, repo, updated, title="t", user="dev"):
    return {"number": n, "title": title, "user": {"login": user}, "updated_at": updated,
            "html_url": f"https://github.com/org/{repo}/pull/{n}",
            "repository_url": f"https://api.github.com/repos/org/{repo}"}


class Report(unittest.TestCase):
    def run_report(self, repos, prs, scans):
        q = oc.urllib.parse.quote("org:org is:pr is:open archived:false updated:<2026-11-21")
        routes = {"orgs/org/repos?per_page=100&type=all": [repos],
                  f"search/issues?q={q}&per_page=100": [{"items": prs}]}
        with mock.patch.object(oc, "gh", side_effect=fake_gh(routes)), \
                mock.patch.object(oc, "scan_repo", side_effect=lambda o, r, t: scans[r["name"]]) as scan:
            return oc.build_report("org", 30, TODAY), scan

    def test_build_report(self):
        repos = [{"name": "b", "archived": False, "license": None},
                 {"name": "a", "archived": False, "license": {"key": "mit"}},
                 {"name": "old", "archived": True, "license": None}]
        prs = [pr(2, "a", "2026-10-01T00:00:00Z"), pr(1, "b", "2025-01-01T00:00:00Z")]
        scans = {"a": (True, []), "b": (False, [("Dockerfile", "node:16", "16", "2023-09-11")])}
        md, scan = self.run_report(repos, prs, scans)

        self.assertEqual([c.args[1]["name"] for c in scan.call_args_list], ["a", "b"])  # archived skipped
        self.assertIn("Active (non-archived) repositories: 2.", md)
        for row in ("| Stale pull requests (no update in 30+ days) | 2 |", "| Repositories without CI | 1 |",
                    "| Repositories without a license | 1 |", "| End-of-life base images | 1 |"):
            self.assertIn(row, md)
        self.assertLess(md.index("pull/1)"), md.index("pull/2)"))  # oldest first
        self.assertIn("- [b](https://github.com/org/b)", md.split("## Repositories without CI")[1])
        self.assertNotIn("old", md)
        self.assertIn("| [b](https://github.com/org/b) | `Dockerfile` | `node:16` | 16 | 2023-09-11 |", md)

        md, _ = self.run_report([], [], {})
        self.assertEqual(md.count("None."), 4)

    def test_report_markdown_escaping(self):
        repos = [{"name": "a", "archived": False, "license": {"key": "mit"}}]
        prs = [pr(7, "a", "2025-01-01T00:00:00Z", title="Fix [x] | *y* `z` <b>_q_\\")]
        md, _ = self.run_report(repos, prs, {"a": (True, [])})
        row = next(l for l in md.splitlines() if "pull/7" in l)
        self.assertIn(r"[#7 Fix \[x\] \| \*y\* \`z\` \<b\>\_q\_\\](https://github.com/org/a/pull/7)", row)
        self.assertEqual(row.replace("\\|", "").count("|"), 5)  # 4 cells intact


class Main(unittest.TestCase):
    def run_main(self, *args, env=None):
        with mock.patch.object(oc.sys, "argv", ["org_checkup.py", *args]), \
                mock.patch.dict(os.environ, {"GITHUB_TOKEN": "t"} if env is None else env, clear=True), \
                mock.patch.object(oc, "build_report", return_value="# r\n") as br:
            oc.main()
        return br

    def test_main_validation(self):
        for bad in ("-bad", "a/b", "a" * 40, "org;rm", ""):
            with self.assertRaises(SystemExit, msg=bad):
                self.run_main(bad)
        with self.assertRaises(SystemExit) as cm:
            self.run_main("org", env={})
        self.assertIn("GITHUB_TOKEN not set", str(cm.exception))
        with self.assertRaises(SystemExit):
            self.run_main("org", "--stale-days", "0")

        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "R.md")
            with redirect_stderr(io.StringIO()), mock.patch("builtins.print"):
                br = self.run_main("my-org1", "--stale-days", "14", "--out", out)
            self.assertEqual(br.call_args.args[:2], ("my-org1", 14))
            with open(out) as f:
                self.assertEqual(f.read(), "# r\n")


if __name__ == "__main__":
    unittest.main()
