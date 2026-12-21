# org-checkup 🦷 🪥 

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
```

The script uses `GITHUB_TOKEN` even when `GH_TOKEN` or a `gh auth login` session is set.

## Tests

```sh
python3 -m unittest -v
```

Tests run offline. `gh` and endoflife.date are mocked, so no token or network is needed.

| Test | Checks |
|---|---|
| `test_gh_credentials_and_method` | Every call is a read-only `GET` with an argument list (no shell). `GITHUB_TOKEN` overrides `GH_TOKEN`. Paginated and raw requests use the right flags. |
| `test_build_report` | Archived repos are skipped. Summary counts, oldest-first stale PRs, and the CI, license and EOL sections are right. An empty org shows `None.` in every section. |
| `test_scan_repo` | CI detection (Actions workflows, `Jenkinsfile`, CircleCI; not `.github/workflows/README.md`). Branch names with `/`, Dockerfile name variants, empty repos, truncated-tree warning. |
| `test_api_failures` | HTTP 404 and 409 return nothing. HTTP 401, 403 and 500 stop the script, and the error never shows the token. |
| `test_check_image` | EOL images are flagged. Supported, `latest`, untagged and unknown-cycle images pass. Images not in `IMAGE_PRODUCTS` never call the EOL API. |
| `test_main_validation` | Bad org names, a missing `GITHUB_TOKEN` and `--stale-days 0` are rejected. A valid run writes the report file. |
| `test_eol_boundaries` | An image is EOL on its EOL date, not the day before. Boolean, `None` and missing `eol` values. |
| `test_report_markdown_escaping` | Markdown characters in PR titles are escaped, so links and table cells stay intact. |
| `test_base_images`, `test_parse_ref`, `test_match_cycle` | Dockerfile `FROM` parsing, image reference parsing, and version and codename matching. |

## Privacy

The report lists private repo names, PR titles and file paths. Do not commit it to a public repo.
`REPORT.md` is in `.gitignore`.

## Limits

- Archived repos are skipped.
- Stale PR search returns at most 1000 results (GitHub search cap).
- Only the default branch is scanned. Very large repos may return a truncated tree (warned on stderr).
- Base images built from `ARG` values, `latest`, or untagged images are not checked.
- Only images listed in `IMAGE_PRODUCTS` are checked.

<br>
