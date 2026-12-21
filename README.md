# org-checkup

Health report for a GitHub organization, public and private repos. Finds:

- Stale pull requests (open, no update in N days, default 30)
- Repositories without CI (GitHub Actions or a common CI config file)
- Repositories without a license
- End-of-life container base images in Dockerfiles (via [endoflife.date](https://endoflife.date))

Runs on your machine (macOS). Uses only read-only `gh api` GET calls. Python 3 standard library, no dependencies.

## Requirements

- Python 3.9+ (`python3` ships with Xcode Command Line Tools, or `brew install python`)
- GitHub CLI: `brew install gh`
- `GITHUB_TOKEN` in your environment, with read access to the org's private repos:
  - Classic token: `repo` and `read:org` scopes, or
  - Fine-grained token: resource owner = the org, all repositories, read-only *Contents*, *Metadata* and *Pull requests*
  - If the org uses SAML SSO, authorize the token for the org.

## Run

```sh
export GITHUB_TOKEN=...          # or set it in ~/.zshrc
python3 org_checkup.py <org> [--stale-days 30] [--out REPORT.md]
open REPORT.md
python3 -m unittest              # offline tests
```

The script uses `GITHUB_TOKEN` even when `GH_TOKEN` or a `gh auth login` session is set.

## Privacy

The report lists private repo names, PR titles and file paths. Do not commit it to a public repo.
`REPORT.md` is in `.gitignore`.

## Limits

- Archived repos are skipped.
- Stale PR search returns at most 1000 results (GitHub search cap).
- Only the default branch is scanned. Very large repos may return a truncated tree (warned on stderr).
- Base images built from `ARG` values, `latest`, or untagged images are not checked.
- Only images listed in `IMAGE_PRODUCTS` are checked.
