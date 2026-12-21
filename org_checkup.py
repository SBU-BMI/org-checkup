#!/usr/bin/env python3
"""Org health report: stale PRs, repos without CI, repos without a license,
end-of-life container base images. Read-only GitHub API calls via `gh api`.

Usage: org_checkup.py ORG [--stale-days 30] [--out REPORT.md]
"""
import argparse
import base64
import datetime as dt
import json
import operator
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

# Docker Hub image name -> endoflife.date product. Allowlist: only these hit the EOL API.
IMAGE_PRODUCTS = {
    "python": "python", "node": "nodejs", "golang": "go", "ruby": "ruby",
    "php": "php", "ubuntu": "ubuntu", "debian": "debian", "alpine": "alpine",
    "centos": "centos", "fedora": "fedora", "rockylinux": "rocky-linux",
    "amazonlinux": "amazon-linux", "postgres": "postgresql", "mysql": "mysql",
    "mariadb": "mariadb", "redis": "redis", "mongo": "mongodb", "nginx": "nginx",
    "openjdk": "openjdk-builds-from-oracle", "eclipse-temurin": "eclipse-temurin",
    "elasticsearch": "elasticsearch", "httpd": "apache-http-server",
    "tomcat": "tomcat", "perl": "perl", "rust": "rust",
}
CI_FILES = (".travis.yml", ".gitlab-ci.yml", "Jenkinsfile", "azure-pipelines.yml",
            ".circleci/config.yml", "bitbucket-pipelines.yml", ".drone.yml")
DOCKERFILE_RE = re.compile(r"(^|/)(Dockerfile[^/]*|[^/]+\.Dockerfile|Containerfile)$")


def gh(path, raw=False):
    """Read-only GET via gh. Returns parsed JSON (pages slurped), raw text, or None on 404/409."""
    cmd = ["gh", "api", "-X", "GET", path]
    if raw:
        cmd += ["-H", "Accept: application/vnd.github.raw"]
    elif "per_page" in path:
        cmd += ["--paginate", "--slurp"]
    # GH_TOKEN outranks GITHUB_TOKEN in gh, so pin it to the user's GITHUB_TOKEN.
    r = subprocess.run(cmd, capture_output=True, text=True,
                       env=os.environ | {"GH_TOKEN": os.environ["GITHUB_TOKEN"]})
    if r.returncode:
        if re.search(r"HTTP (404|409)", r.stderr):  # missing file / empty repo
            return None
        sys.exit(f"gh api {path} failed: {r.stderr.strip()}")
    return r.stdout if raw else json.loads(r.stdout)


def flatten(pages):
    return [x for p in pages for x in (p["items"] if isinstance(p, dict) else p)]


def base_images(dockerfile):
    """Yield image refs from FROM lines, skipping stage aliases, scratch and ARG-built refs."""
    stages = set()
    text = re.sub(r"\\\n", " ", dockerfile)
    for line in text.splitlines():
        m = re.match(r"\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?", line, re.IGNORECASE)
        if not m:
            continue
        ref, alias = m.group(1), m.group(2)
        if alias:
            stages.add(alias.lower())
        if ref.lower() in stages or ref == "scratch" or "$" in ref:
            continue
        yield ref


def parse_ref(ref):
    """'docker.io/library/python:3.8-slim@sha256:..' -> ('python', '3.8-slim'). Tag None if absent."""
    ref = ref.split("@")[0]
    name, _, tag = ref.rpartition(":") if ":" in ref.rsplit("/", 1)[-1] else (ref, "", "")
    name = re.sub(r"^(docker\.io/)?(library/)?", "", name)
    return name, tag or None


_eol_cache = {}


def eol_cycles(product):
    if product not in _eol_cache:
        url = f"https://endoflife.date/api/{urllib.parse.quote(product)}.json"
        with urllib.request.urlopen(url, timeout=20) as resp:
            _eol_cache[product] = json.load(resp)
    return _eol_cache[product]


def match_cycle(tag, cycles):
    """Longest cycle that prefixes the tag ('3.8' for '3.8.10-slim'), or a codename match ('buster')."""
    t = tag.lower()
    best = None
    for c in cycles:
        cyc = str(c["cycle"]).lower()
        code = (c.get("codename") or "").split(" ")[0].lower()
        if re.match(re.escape(cyc) + r"($|[^0-9])", t) or (code and re.search(rf"(^|-){re.escape(code)}($|-)", t)):
            if best is None or len(str(c["cycle"])) > len(str(best["cycle"])):
                best = c
    return best


def is_eol(cycle, today):
    eol = cycle.get("eol")
    if isinstance(eol, bool):
        return eol
    return bool(eol) and dt.date.fromisoformat(eol) <= today


def check_image(ref, today):
    """Return (image, cycle, eol_date) if the image is end-of-life, else None."""
    name, tag = parse_ref(ref)
    product = IMAGE_PRODUCTS.get(name)
    if not product or not tag or tag == "latest":
        return None
    cycle = match_cycle(tag, eol_cycles(product))
    if cycle and is_eol(cycle, today):
        return f"{name}:{tag}", str(cycle["cycle"]), str(cycle["eol"])
    return None


def scan_repo(org, repo, today):
    """One recursive tree call per repo gives both CI presence and Dockerfile paths."""
    branch = repo["default_branch"]
    tree = gh(f"repos/{org}/{repo['name']}/git/trees/{urllib.parse.quote(branch, safe='')}?recursive=1")
    if tree is None:  # empty repo
        return False, []
    paths = [e["path"] for e in tree["tree"] if e["type"] == "blob"]
    has_ci = any(p.startswith(".github/workflows/") and p.endswith((".yml", ".yaml")) for p in paths) \
        or any(p in CI_FILES for p in paths)
    eol = []
    for p in filter(DOCKERFILE_RE.search, paths):
        body = gh(f"repos/{org}/{repo['name']}/contents/{urllib.parse.quote(p)}?ref={urllib.parse.quote(branch, safe='')}", raw=True)
        for ref in base_images(body or ""):
            hit = check_image(ref, today)
            if hit:
                eol.append((p, *hit))
    if tree.get("truncated"):
        print(f"warning: tree truncated for {repo['name']}; CI/Dockerfile scan incomplete", file=sys.stderr)
    return has_ci, eol


def build_report(org, stale_days, today):
    repos = [r for r in flatten(gh(f"orgs/{org}/repos?per_page=100&type=all")) if not r["archived"]]
    cutoff = (today - dt.timedelta(days=stale_days)).isoformat()
    q = urllib.parse.quote(f"org:{org} is:pr is:open archived:false updated:<{cutoff}")
    stale = sorted(flatten(gh(f"search/issues?q={q}&per_page=100")), key=operator.itemgetter("updated_at"))
    no_license = sorted(r["name"] for r in repos if not r.get("license"))
    no_ci, eol_images = [], []
    for r in sorted(repos, key=operator.itemgetter("name")):
        has_ci, eol = scan_repo(org, r, today)
        if not has_ci:
            no_ci.append(r["name"])
        eol_images += [(r["name"], *e) for e in eol]

    def repo_link(name):
        return f"[{name}](https://github.com/{org}/{name})"

    out = [f"# {org} organization health report", "",
           f"Generated {today.isoformat()}. Active (non-archived) repositories: {len(repos)}.", "",
           "| Check | Count |", "|---|---|",
           f"| Stale pull requests (no update in {stale_days}+ days) | {len(stale)} |",
           f"| Repositories without CI | {len(no_ci)} |",
           f"| Repositories without a license | {len(no_license)} |",
           f"| End-of-life base images | {len(eol_images)} |", "",
           "## Stale pull requests", ""]
    if stale:
        out += ["| PR | Repository | Author | Last updated |", "|---|---|---|---|"]
        for i in stale:
            name = i["repository_url"].rsplit("/", 1)[-1]
            # PR titles are user-written: escape chars that break link text or table cells.
            title = re.sub(r"([\\`*_\[\]<>|])", r"\\\1", i["title"])
            out.append(f"| [#{i['number']} {title}]({i['html_url']}) | {name} | {i['user']['login']} | {i['updated_at'][:10]} |")
    else:
        out.append("None.")
    out += ["", "## Repositories without CI", ""]
    out += [f"- {repo_link(n)}" for n in no_ci] or ["None."]
    out += ["", "## Repositories without a license", ""]
    out += [f"- {repo_link(n)}" for n in no_license] or ["None."]
    out += ["", "## End-of-life base images", ""]
    if eol_images:
        out += ["| Repository | File | Image | Cycle | EOL date |", "|---|---|---|---|---|"]
        out += [f"| {repo_link(r)} | `{p}` | `{img}` | {c} | {d} |" for r, p, img, c, d in eol_images]
    else:
        out.append("None.")
    out += ["", "EOL data: [endoflife.date](https://endoflife.date). "
            "CI means GitHub Actions workflows or a common CI config file on the default branch."]
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("org")
    ap.add_argument("--stale-days", type=int, default=30)
    ap.add_argument("--out", default="REPORT.md")
    a = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", a.org):
        sys.exit("invalid org name")
    if not os.environ.get("GITHUB_TOKEN"):
        sys.exit("GITHUB_TOKEN not set. Use a token with read access to the org's private repos (classic: repo, read:org).")
    if a.stale_days < 1:
        sys.exit("--stale-days must be >= 1")
    report = build_report(a.org, a.stale_days, dt.date.today())
    Path(a.out).write_text(report)
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
