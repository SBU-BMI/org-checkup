# org-checkup

Weekly health report for a GitHub organization. Finds:

- Stale pull requests (open, no update in N days, default 30)
- Repositories without CI (GitHub Actions or a common CI config file)
- Repositories without a license
- End-of-life container base images in Dockerfiles (via [endoflife.date](https://endoflife.date))

Uses only read-only `gh api` GET calls. Python 3 standard library, no dependencies.

## Run locally

```sh
gh auth login
python3 org_checkup.py <org> [--stale-days 30] [--out REPORT.md]
python3 -m unittest      # offline tests
```

## Publish

`.github/workflows/report.yml` runs every Monday (or on demand), writes the report to the job
summary, and commits `REPORT.md` to this repo.

Settings:

- `vars.ORG`: organization to scan (default: owner of this repo)
- `vars.STALE_DAYS`: stale PR threshold (default: 30)
- `secrets.ORG_HEALTH_TOKEN`: fine-grained token with read-only *Contents* and *Metadata* on the
  org's repos. Without it, `GITHUB_TOKEN` sees public repos only.

## Limits

- Archived repos are skipped.
- Stale PR search returns at most 1000 results (GitHub search cap).
- Only the default branch is scanned. Very large repos may return a truncated tree (warned on stderr).
- Base images built from `ARG` values, `latest`, or untagged images are not checked.
- Only images listed in `IMAGE_PRODUCTS` are checked.
