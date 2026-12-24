# Agent Instructions

Monorepo of independent subprojects, each with its own dependencies and a README covering setup. The human contributor guide is [CONTRIBUTING.md](CONTRIBUTING.md).

| Directory | What it is | Tooling |
| --- | --- | --- |
| `backend/` | FastAPI server: AI agents and APIs | Python 3.14, Poetry |
| `frontend/` | Jobseeker web app | React + TypeScript, Yarn |
| `admin-frontend/` | Admin and instructor portal | React + TypeScript, Yarn |
| `iac/` | Google Cloud infrastructure | Pulumi |
| `docs/` | Setup, customization, integration and channel guides | |

## Checks

Run these from the directory of each subproject you changed. They match CI.

`backend/`:

```bash
poetry run bandit -c bandit.yaml -r .
poetry run pylint <files you changed>   # the repo has existing warnings; keep your files clean
poetry run pytest -m 'not (evaluation_test or smoke_test or llm_integration)'
```

`frontend/` and `admin-frontend/`:

```bash
yarn format:check   # fix with: yarn format
yarn lint
yarn compile
yarn test
```

## Tests

- Add or update tests for code you change, following [testing-guidelines.md](testing-guidelines.md) (BDD style) and [snapshot-testing-guidelines.md](snapshot-testing-guidelines.md).
- Don't run `evaluation_test`, `smoke_test` or `llm_integration` tests unless asked. They call real LLMs, Google Cloud APIs or deployed services. Golden conversation tests live in `backend/evaluation_tests/`; see [CONTRIBUTING.md](CONTRIBUTING.md) to run them.

## Skills

Shared agent skills live in `.agents/skills/<skill-name>/SKILL.md`. `.claude/skills` is a symlink to that directory for Claude Code, so add and edit skills only in `.agents/skills/`. To add one, see [CONTRIBUTING.md](CONTRIBUTING.md#adding-an-agent-skill).

Before every commit, review the changes you are about to commit with the [review-changes](.agents/skills/review-changes/SKILL.md) skill. Fix all Critical and Required findings first. If you disagree with one, ask the user instead of skipping it.

## Boundaries

- Never commit secrets, `.env` files or credentials.
- Keep each pull request to one task, targeting `main`.
- If the `commit-msg` hook rejects a commit, fix the message instead of using `git commit --no-verify`.

## Commit messages and pull request titles

Commit subjects and PR titles both follow [Conventional Commits](https://www.conventionalcommits.org/): `<type>(<optional scope>): <description>`. PRs are squash-merged, so the PR title becomes the commit message on `main`. The `.githooks/commit-msg` hook checks commits, and `.github/workflows/pr-title.yml` runs the same script on PR titles. To check a title before opening a PR, run `python3 .githooks/commit-msg --title="<title>"`.

- Types: `feat`, `fix`, `docs`, `refactor`, `perf`, `test`, `build`, `ci`, `chore`, `style`, `revert`
- Scope: optional and lowercase, e.g. `backend`, `frontend`, `admin-frontend`, `iac`, `deps`
- Description: imperative, starts with a lowercase letter or digit, no trailing period. Aim for ≤72 characters in total (hard limit 100).
- Reference the Jira key at the end of the subject or title, e.g. `fix(sentry): drop known noise (CORE-882)`, or `Closes #123` in the PR description.
- Breaking change: add `!` before `:` and explain the migration under `BREAKING CHANGE:` in the commit body and PR description.
