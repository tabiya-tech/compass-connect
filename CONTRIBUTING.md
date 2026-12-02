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
   This checks formatting, linting, builds, and tests. If it fails, double-check that the subproject setup in step 2 is complete.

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
  -k "golden_simple_formal_employment or golden_volunteer_student"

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

## Pull Request Titles

We use **Squash and merge** on `main`, which means **your pull request title becomes the commit message on `main`**. You don't need to squash or rewrite individual commits on your branch.

An automated check validates that your PR title follows [Conventional Commits v1.0.0](https://www.conventionalcommits.org/en/v1.0.0/):

```text
<type>(<optional scope>): <description>
```

For breaking changes, add `!` before the colon (e.g., `feat(api)!: change /users response format`) and explain the migration in your PR description under `BREAKING CHANGE:`.

### Allowed Types

| Type | When to use | Example |
|---|---|---|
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
- **Jira ticket (optional):** if your PR corresponds to a Jira ticket, you can include the key in parentheses at the end of the title (for example, `fix(sentry): drop known noise (CORE-882)`).

If the **Validate PR title** check fails, simply click **Edit** next to your PR title on GitHub and save. The check re-runs automatically with no need to force-push.

## License

By contributing to Compass Connect, you agree that your contributions will be licensed under the project's [MIT License](LICENSE).
