# repo-scout

![repo-scout: static, no-exec due diligence on a repository](docs/assets/banner.svg)

Static-first repository due diligence without running target code.

`repo-scout` inventories bounded source files, extracts README and manifest claims, records evidence and risks, and produces JSON/Markdown reports. Remote snapshots are removed by default. A report is evidence for a decision, not permission to install, copy, or adopt a repository.

This repository contains three components:

- **Python CLI:** `src/repo_scout/`, with offline tests and fixtures.
- **Hermes plugin:** `plugin.yaml` and `__init__.py` at the repository root register scan, goal and doctor tools plus a `/scout` command. See [Hermes plugin](#hermes-plugin).
- **Hermes Agent skill:** [`skills/repo-scout/`](skills/repo-scout/SKILL.md), with campaign orchestration, evidence lanes, citation verification, and campaign indexing.

## Install

Requires Python 3.10+ and Git for remote intake.

From a local checkout:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
repo-scout doctor
```

The development extra supplies pytest. For CLI use without test dependencies, install with `python -m pip install .` instead.

## Quick start

Offline example using the bundled synthetic repository:

```bash
repo-scout scout tests/fixtures/tiny_repo \
  --workspace .repo-scout \
  --out reports/example \
  --format both

repo-scout goal 'Find reusable architecture patterns and risks' \
  tests/fixtures/tiny_repo \
  --profile examples/profiles/agent-stack.json \
  --out reports/example-goal
```

For an explicitly selected public repository, replace the local path with `https://github.com/OWNER/REPO`. Remote intake contacts GitHub; local fixture examples do not need network access.

Reports include claims, evidence, findings, idea candidates, planned probes with `not_run` results, reusable contracts, an action register, and a describe-before-build gate. The collector's native verdict is kept separate from the canonical decision, consumption mode, and build gate.

## Safety boundary

- Target package managers, tests, build scripts, hooks, README commands, containers, binaries, and imported target code are not run.
- Repository text, including agent instructions and skills, is untrusted data.
- Remote Git intake permits HTTPS and an explicit `file://` fixture transport only. It disables global/system Git configuration, hooks, symlinks and submodules, and starts with no checkout.
- Regular files are checked out only after size checks. Blobs over 2 MB stay unchecked-out; a server that ignores filtering is reported rather than assumed safe.
- Static reads are bounded and reject symlink/path escapes. Secret-like text is redacted from report excerpts; review artifacts before sharing them.
- Snapshots are transient unless `--keep-snapshot` is explicitly selected. Extracted evidence and corpus records persist under the chosen workspace.
- A recommendation does not authorize execution, publication, runtime changes, credential use, or source copying. Owner approval markers do not enable a target-code runner.

See [SECURITY.md](SECURITY.md) and the [security model](docs/SECURITY.md). Static checks are not a security certification or legal opinion.

## Additional commands

```bash
# Plan optional scanner commands; do not execute them.
repo-scout scanners list
repo-scout scanners plan tests/fixtures/tiny_repo --json

# Export selected existing reports for review as a curated Markdown folder.
repo-scout handoff review-board reports/example/report.json \
  --out reports/example/handoff.json
repo-scout export rollup reports/example/report.json \
  --out-dir reports/curated-rollup

# Validate original, synthetic contract fixtures.
repo-scout run-ledger-fixture --out reports/run-ledger
repo-scout repo-fit-validate tests/fixtures/repo_fit/golden-contract-fixtures.json
repo-scout owner-correction-validate tests/fixtures/correction_feedback/owner-corrections.json

# Metadata-only shortlist from a saved Trending page; no automatic scouts.
repo-scout sources trending \
  --fixture tests/fixtures/github_trending_sample.html \
  --out reports/trending.json --markdown reports/trending.md
```

`repo-scout --help` lists campaign, comparison, artifact-quality, and other commands. Scanner execution and automatic target adoption are not supported.

## Profiles

Profiles shape planning, comparison dimensions, evidence needs, and output routes without enabling target execution:

- [`agent-stack.json`](examples/profiles/agent-stack.json): orchestration, interfaces, evidence and safety constraints.
- [`example-packet.json`](examples/profiles/example-packet.json): mapping neutral evidence into a sample packet vocabulary.

Source tiers include `trusted_vendor_or_official`, `known_high_quality`, `ordinary_oss`, `unknown_untrusted`, and `owner_approved_direct_consume`. Build gates include `describe_only`, `peer_review`, `spike_original`, `build_original`, and `blocked_needs_owner`. These describe review/approval state, not executable capabilities.

## Hermes Agent skill

Install the CLI first. Copy the bundled skill into your Hermes skills directory:

```bash
mkdir -p ~/.hermes/skills
cp -R skills/repo-scout ~/.hermes/skills/repo-scout
```

Do not overwrite an existing customized installation without reviewing it. The skill is distributed alongside the CLI, not installed into Hermes by pip.

Start an authorized scout campaign:

```bash
python3 ~/.hermes/skills/repo-scout/scripts/run_repo_scout.py scout \
  --repo https://github.com/OWNER/REPO --mode standard
```

The runner requires a working `repo-scout` executable. Use `--cli` or `REPO_SCOUT_CLI` if it is not on `PATH`. Campaigns need controller synthesis and successful strict verification before they can be called complete.

Portable configuration:

| Variable | Purpose | Default |
|---|---|---|
| `REPO_SCOUT_RUNS_ROOT` | Campaign storage base | `~/.hermes/repo-scout-runs` |
| `REPO_SCOUT_EXCLUDE_PATTERN` | Case-insensitive regex applied to path components | `^excluded(?:[-_].*)?$` |

The index prunes excluded paths and rejects escaping paths; invalid exclusion regexes fail closed. Public enrichment uses read-only sources; the optional skill scanner needs Hermes' own checkers. See the [skill guide](skills/repo-scout/SKILL.md) for prerequisites and controls.

## Hermes plugin

The repository root is also a Hermes plugin (`plugin.yaml` and `__init__.py`). It needs Hermes 0.22.6 or newer and the dependencies in `pyproject.toml`.

![How repo-scout works: command, argument check, static scan, report](docs/assets/flow.svg)

### Install the plugin

```bash
hermes plugins install j78f88/hermes-repo-scout
hermes plugins enable repo-scout
```

Start a new Hermes session, then run `/scout doctor`. It should report `target_code_execution: disabled`
and show where reports will be saved. To check a local checkout before installing, run
`hermes plugins validate .` and `hermes plugins doctor --ci .` from its root.

| Registered | What it does |
|---|---|
| `repo_scout_scan` | Static scan of a GitHub reference or local folder. Returns verdict, confidence, top findings and report paths. |
| `repo_scout_goal` | Same scan, driven by a free-text goal. `dry_run` returns only the compiled plan. |
| `repo_scout_doctor` | Version, safety mode, git availability and storage location. No network. |
| `/scout <repo> [quick\|standard\|deep]` | Slash command for the scan. `/scout doctor` shows status. |

### Slash command help

`/scout help`, `/scout` with no arguments, `-h`, `--help` and `?` all print this text. It is the same
text Hermes receives from the plugin, and a test keeps this copy in step with the code.

```text
/scout - static, no-exec due diligence on a repository

Usage:
  /scout <repo> [quick|standard|deep]   Scan a repo and write a report
  /scout doctor                         Show version, safety mode and data folder
  /scout help                           Show this message

<repo> is a GitHub URL, owner/name, or a local directory.
Depth caps the evidence lanes planned: quick 2, standard 4 (default), deep 8.

Examples:
  /scout owner/name
  /scout https://github.com/owner/name deep
  /scout ./my-project quick

Notes:
  Target code, installs and build scripts are never run.
  Reports are saved under the plugin data folder.
  github.com is contacted only for remote repos. Local folders need no network.
  The same scans are available to the agent as repo_scout_scan, repo_scout_goal
  and repo_scout_doctor.
```

In `/help`, Hermes lists the command as `/scout <repo> [quick|standard|deep] | doctor | help`.

### Tools and files

Tools return JSON strings and report failures as `{"ok": false, "tool": ..., "error": ..., "error_type": ...}` instead of raising. Arguments are type-checked, so a string such as `"false"` is not accepted for a boolean. Reports and the run corpus are saved under `<hermes home>/plugin-data/repo-scout/` (reports in `workspace/reports/<run_id>/`), or under the working directory when the code runs outside Hermes.

What the plugin does on your machine:

- **Subprocesses:** runs `git` ([`src/repo_scout/intake.py`](src/repo_scout/intake.py)) to shallow-clone a remote repository and to read the HEAD commit of a local one. Remote clones use HTTPS to `github.com`. A `file://` URL to a local git repository is cloned locally with no network. Hooks, submodules and symlinks are off. Target code, package managers and build scripts are never run.
- **Network:** `github.com` only, and only when the repo argument is a remote GitHub reference. Local folders need no network. The Trending fetcher (`sources trending --live`) is CLI-only and is not exposed by the plugin.
- **Files:** reads the folder you point it at and writes under the plugin data folder. An `out_dir` argument must resolve inside that folder, symlinks included: relative paths start at `reports/`, and absolute paths must already be inside the data folder. Remote snapshots are deleted after analysis.
- **Secrets and telemetry:** none. No API keys or credentials are read or stored, and nothing is reported.

### Troubleshooting

| You see | Cause and fix |
|---|---|
| `Unsupported repo reference` | Use a GitHub URL, `owner/name`, or a folder that exists on this machine. |
| `depth must be one of: quick, standard, deep` | Pick one of the three depths. `standard` is the default. |
| `absolute out_dir must stay inside the plugin data folder` | Reports can only be written under the plugin data folder. Leave `out_dir` unset, or use a relative path. |
| `git_available: False` in `/scout doctor` | Remote GitHub scans need `git` on the PATH. Local folders still work. |
| `/scout` is not found | The plugin is installed but not enabled. Run `hermes plugins enable repo-scout` and start a new session. |

## Development and verification

```bash
pytest -q
for test in skills/repo-scout/scripts/test_*.py; do
  python3 "$test" || exit 1
done
python3 skills/repo-scout/scripts/init_repo_scout_campaign.py --self-test
python3 skills/repo-scout/scripts/verify_repo_scout_campaign.py --self-test
repo-scout --help
repo-scout doctor
repo-scout scanners list
```

Tests use saved data, temporary directories, mocked HTTP responses and local Git remotes, not target install/build/test commands. For isolated test storage and a complete clean-install check, see [docs/BUILD.md](docs/BUILD.md).

## Documentation

- [Process and evidence model](docs/PROCESS.md)
- [Owner-correction feedback loop](docs/OWNER_CORRECTION_FEEDBACK_LOOP.md)
- [Artifact-quality gate](docs/ARTIFACT_QUALITY_GATE.md)
- [Build and verification](docs/BUILD.md)
- [Contributing](CONTRIBUTING.md)
- [Security reporting](SECURITY.md)

## License

MIT. See [LICENSE](LICENSE).
