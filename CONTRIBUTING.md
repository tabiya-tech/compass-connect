# Contributing to Compass Connect

Thank you for your interest in contributing to **Compass Connect**! Whether you're reporting a bug, improving documentation, adding a translation, or writing code, your help is always welcome.

By participating in this project, you agree to abide by our [Code of Conduct](CODE_OF_CONDUCT.md).

## Ways to Contribute

You don't need to write code to make a meaningful contribution:

- **Report bugs:** Let us know when something isn't working as expected.
- **Suggest improvements:** Share ideas for new features, UX improvements, or better workflows.
- **Improve documentation:** Fix typos, clarify setup steps, or expand guides.
- **Add or update translations:** Help make Compass Connect accessible in more languages (see [add-a-new-language.md](add-a-new-language.md)).
- **Write tests or code:** Fix issues, improve test coverage, or build new features.

## Reporting Bugs & Suggesting Ideas

**Found a security vulnerability?** Please don't open a public issue. Report it privately as described in our [Security Policy](SECURITY.md).

Before opening a new issue, please do a quick search of [existing GitHub issues](https://github.com/tabiya-tech/compass-connect/issues) to see if it has already been raised.

- **For bugs:** Include what you did, what you expected to happen, what actually happened, and any relevant logs or screenshots.
- **For feature ideas:** Describe the problem you're trying to solve and how the idea would help jobseekers or operators.

If you're planning a large change, opening an issue first is a great way to align on the approach before spending time writing code.

## Making a Code Contribution

1. **Fork and branch**
   Fork the repository, clone your fork locally, and create a new branch from `main`:

   ```bash
   git checkout -b my-short-branch-name
   ```

2. **Set up your local environment**
   - **Commit message hook:** every commit message must follow our [commit message convention](#commit-messages-and-pull-request-titles). The repository's `commit-msg` hook checks each commit and rejects messages that don't follow it. It needs only Python 3.9+, and you don't have to install anything:
     - **Dev container:** the hook is on as soon as the container is created.
     - **Otherwise:** `./run-before-merge.sh` (step 4) turns it on the first time you run it. To have your commits checked from the start, turn it on yourself now:

       ```bash
       git config core.hooksPath .githooks
       ```

     This setting replaces `.git/hooks`, so any hooks you keep there stop running.
   - **Secret scanning hook:** the repository's `pre-commit` hook scans the staged changes with [gitleaks](https://github.com/gitleaks/gitleaks) and rejects a commit that contains a secret, e.g. an API key or a cloud credential. It runs once the hooks are on (see above) and needs gitleaks 8.25.0 or later, e.g. `brew install gitleaks` (see [installing](https://github.com/gitleaks/gitleaks#installing)). Without gitleaks the hook only warns, and the Secret Scan workflow still scans every push.
     - A false positive is silenced in [.gitleaks.toml](.gitleaks.toml), or by adding its fingerprint to [.gitleaksignore](.gitleaksignore).
     - Never bypass the hook with `--no-verify` to commit a real secret: a secret that was committed must be rotated, even if the commit is removed later.
     - To scan the whole history, run `gitleaks git` at the repository root.
   - For a full local setup (Docker or step-by-step), see the [Getting Started guide](docs/getting-started/README.md).
   - For working on a specific subproject, follow its README:
     - [backend/README.md](backend/README.md)
     - [frontend/README.md](frontend/README.md)
     - [admin-frontend/README.md](admin-frontend/README.md)
     - [iac/README.md](iac/README.md)

3. **Make your changes**
   Keep pull requests focused on one change at a time so they are easier to review.

4. **Run the checks**
   Before opening a pull request, run the pre-merge script from a bash-compatible terminal (Linux, macOS, or Cygwin; Windows cmd and PowerShell are not supported):

   ```bash
   ./run-before-merge.sh
   ```

   This checks formatting, linting, builds, and tests. It also turns on the commit message hook from step 2 if it isn't on yet. If it fails, double-check that the subproject setup in step 2 is complete.

5. **Open a Pull Request**
   Push your branch to your fork and open a pull request targeting `main`. Briefly explain what changed and why, and reference any related GitHub issue (for example, `Closes #123`) or Jira ticket (for example, `CORE-123`).

## Code Style & Testing

- **Frontend:** Formatted with [Prettier](https://prettier.io/) ([frontend/.prettierrc.json](frontend/.prettierrc.json)).
- **Backend:** Follows [PEP 8](https://peps.python.org/pep-0008/), checked with Pylint and `pylint-pydantic` ([backend/.pylintrc](backend/.pylintrc)).
- **Tests:** We aim for high (ideally 100%) test coverage. See our [Testing Guidelines](testing-guidelines.md) and [Snapshot Testing Guidelines](snapshot-testing-guidelines.md).

*(Tip: If you use IntelliJ IDEA or PyCharm, restart the IDE after changing Prettier or Pylint configuration.)*

<details>
<summary>Running golden (end-to-end conversation) tests</summary>

Golden tests check the AI agents' behavior against curated user personas and scenarios. Run them from `backend/`:

```bash
# Run the full golden test suite
poetry run pytest -m "golden_test" evaluation_tests/test_golden_set.py

# Run specific golden tests
poetry run pytest -m "golden_test" evaluation_tests/test_golden_set.py \
  -k "golden_simple_unpaid_trainee or golden_volunteer_student"

# Generate a baseline metrics report for regression tracking
poetry run python evaluation_tests/generate_baseline_report.py

# Replay golden transcripts and collect metrics
poetry run python evaluation_tests/golden_transcript_runner.py \
  --transcripts-dir evaluation_tests/golden_transcripts \
  --output-dir evaluation_tests/golden_transcripts/output

# Validate metrics against thresholds
poetry run python evaluation_tests/check_metrics_thresholds.py \
  --transcripts-dir evaluation_tests/golden_transcripts \
  --metrics-dir evaluation_tests/golden_transcripts/output
```

Test outputs are saved to `backend/evaluation_tests/test_output/`, in one timestamped folder per run.

</details>

## Adding an Agent Skill

Skills are reusable instructions that AI coding agents load when a task calls for them. They live in `.agents/skills/`, one folder per skill, and are shared by everyone who works on the repository. Tools such as Codex, Gemini CLI and GitHub Copilot read that directory directly. Claude Code reads `.claude/skills`, which is a symlink to it.

1. Create `.agents/skills/<skill-name>/SKILL.md`, with a lowercase, hyphenated name.
2. Start the file with `name` (the same as the folder) and `description` in YAML frontmatter. Agents choose a skill from its description, so say what it does and when to use it.
3. Write the instructions below the frontmatter. Put any supporting scripts or reference files in the same folder.

See [review-changes](.agents/skills/review-changes/SKILL.md) for an example. Review a skill from an outside source as carefully as code before adding it, because agents follow its instructions.

On Windows, turn on symlinks (`git config core.symlinks true`, with Developer Mode enabled) before checking out the repository, or Claude Code won't find the skills.

## Commit Messages and Pull Request Titles

Both your **commit messages** and your **pull request title** must follow [Conventional Commits v1.0.0](https://www.conventionalcommits.org/en/v1.0.0/):

```text
<type>(<optional scope>): <description>
```

- **Commit messages:** the first line (the subject) of every commit follows this format. If the change needs more explanation, add a body after a blank line. The [`commit-msg` hook](#making-a-code-contribution) checks this as you commit. It accepts messages that git writes for you, such as merge commits, `Revert "…"` and `fixup!`.
- **Pull request titles:** we use **Squash and merge** on `main`, so **your pull request title becomes the commit message on `main`**. The **Validate PR title** check enforces the format on every pull request. You don't need to squash your commits yourself.

For breaking changes, add `!` before the colon (e.g., `feat(api)!: change /users response format`) and explain the migration under `BREAKING CHANGE:` in the commit body and the PR description.

### Allowed Types

| Type | When to use | Example |
| --- | --- | --- |
| `feat` | A new user-facing or API feature | `feat(speech): add optional fallback locales` |
| `fix` | A bug fix | `fix(frontend): prevent double form submission` |
| `docs` | Documentation-only changes | `docs: clarify local Docker setup in README` |
| `refactor` | Code restructuring without behavior changes | `refactor(backend): simplify auth middleware` |
| `perf` | Performance improvements | `perf(skill-linker): cache normalized embeddings` |
| `test` | Adding or updating tests | `test(skill-linker): add classifier evaluation tests` |
| `build` | Build system, packaging, or dependency updates | `build(deps): bump fastapi` |
| `ci` | CI/CD workflow changes | `ci(backend): run unit tests on Python 3.14` |
| `chore` | Maintenance tasks outside app code and tests | `chore: update .env.example` |
| `style` | Formatting or whitespace-only changes | `style(frontend): format components with Prettier` |
| `revert` | Reverting a previous commit | `revert: feat(speech): add optional fallback locales` |

### Quick Rules

- **Scope** (optional): lowercase only (e.g., `backend`, `frontend`, `admin-frontend`, `iac`, `config`, `docker`, `deps`, `speech`, `skill-linker`, `channels`).
- **Description:** start with a lowercase letter (or digit), use imperative mood (`add`, `fix`, not `added`/`fixes`), and do not end with a period (`.`).
- **Length:** aim for 72 characters or fewer (100 characters max).
- **Jira ticket (optional):** if your change corresponds to a Jira ticket, you can include the key in parentheses at the end of the commit subject or PR title (for example, `fix(sentry): drop known noise (CORE-882)`).

If the **Validate PR title** check fails, simply click **Edit** next to your PR title on GitHub and save. The check re-runs automatically with no need to force-push.

To check a title before opening your PR, run the same validator the check uses ([.githooks/commit-msg](.githooks/commit-msg)):

```bash
python3 .githooks/commit-msg --title="feat(speech): add optional fallback locales"
```

## License

By contributing to Compass Connect, you agree that your contributions will be licensed under the project's [MIT License](LICENSE).
