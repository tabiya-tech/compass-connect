---
name: review-changes
description: >-
  Conducts a focused code review of local changes, branch diffs, pull requests,
  or pasted diffs. Checks naming first, then best practices and simplicity,
  non-trivial code duplication (Rule of Three and existing canonical helper
  reuse), and a quick safety pass for obvious bugs and security issues. Use when
  the user asks to review changes, check a diff or PR, or inspect work before
  committing or merging.
---

# Review Changes

Focused, high-signal code review adapted from `addyosmani/agent-skills@code-review-and-quality`. Prioritizes clarity, maintainability, and catching meaningful duplication without slowing work down over small repetition or linter-enforced style.

**Approval standard:** Approve when a change clearly improves overall code health, even if it isn't written exactly the way you would write it. Never rubber-stamp, and never invent findings when there are none — zero findings is a valid result.

## Step 1: Scope the Changes & Repo Standards

1. **Determine the diff target:**
   - If the user provides a PR, commit/branch ref, file list, or inline diff, review that target.
   - Otherwise, check `git status --short`, `git diff`, and `git diff --staged` for local working-tree and staged changes.
   - If the working tree is clean, compare the current branch against the default branch (`git diff --merge-base origin/main`, falling back to `main`).
2. **Read repo conventions (if present):**
   - Check `AGENTS.md`, `CONTRIBUTING.md`, or `CODING_STANDARDS.md` at the repo root (and in touched subdirectories).
   - Documented repo standards override generic advice in this skill.
3. **Skip what tooling owns:**
   - Do not flag formatting, import ordering, or style rules already enforced by the repo's linters/formatters.

## Step 2: Review Pass (in order)

Work through the diff in this exact order so naming and structure stay front and center.

### 1. Naming (check first)

Inspect every new or renamed file, type/class, function/method, variable, constant, parameter, and test name:

- Does the name clearly reveal intent and match the project's domain vocabulary?
- Is it consistent with neighboring code and conventions?
- Flag vague names (`temp`, `data`, `result`, `handle`, `info`, `obj`, `val`) when context doesn't make their meaning unmistakable.
- Flag misleading names (e.g., a `get*` function that mutates state, or a boolean that doesn't read clearly).
- If an honest, concise name is hard to find, check whether the function or type is doing too much.

### 2. Best Practices & Simplicity

- **Repo patterns:** Follows existing patterns and layer boundaries; any new pattern is justified.
- **Control flow:** Straightforward logic without nested ternaries, deep nesting, or clever tricks.
- **Focused changes:** Watch for new conditionals bolted onto unrelated flows or repeated conditionals on the same shape — prefer a focused helper, typed model, or dispatcher.
- **Real simplification:** Refactors should reduce the number of concepts a reader must hold, not just relocate complexity.
- **Explicit type boundaries:** Question gratuitous `any`/unsafe casts or silent fallbacks that hide an unclear invariant.
- **Dead code hygiene:** Flag newly orphaned/unused code (`_unused`, legacy shims, unreachable helpers). List them and ask before deleting rather than removing silently.

### 3. Code Duplication (Rule of Three)

Be pragmatic — not every repeated line deserves an abstraction:

- **Small or 2nd occurrence is fine:** *"Don't generalize until the third use case."* Do **not** flag small, localized repetition (a few lines repeated once) or push premature abstractions.
- **3rd use case or substantial copy-paste:** Flag non-trivial logic repeated **3+ times** (in the diff or across the repo) or large duplicated blocks, and suggest extracting a focused helper.
- **Existing canonical helpers (even on 1st use):** Search the codebase for existing utilities/helpers covering the same responsibility so changes reuse the canonical helper instead of introducing a bespoke near-duplicate.
- **Shared module hygiene:** Don't leak feature-specific logic into shared or general-purpose modules.

### 4. Quick Safety Pass (Correctness & Security)

Catch high-leverage risks without turning the review into a full audit:

- **Obvious bugs:** Unhandled null/empty/boundary cases, swallowed errors or missing error paths, off-by-one/state bugs, or bug fixes missing a regression test.
- **Clear security issues:** Hardcoded secrets, unvalidated external input at boundaries, injection risks (SQL/XSS/command), or missing auth/authz checks.

## Step 3: Verify & Categorize Findings

Before reporting any finding:

1. **Verify against context:** Check callers, guards, and tests that reach the changed code; drop false positives.
2. **Separate new vs. existing:** Label pre-existing issues in unchanged code separately from regressions introduced by this diff.
3. **Propose a concrete remedy:** For every non-nit finding, suggest the fix (a better name, the existing helper path to reuse, or a concrete simplification).
4. **Assign a severity prefix:**

| Prefix | Meaning | Action |
|--------|---------|--------|
| **Critical:** | Blocks merge | Obvious bug, data loss, security vulnerability |
| **Required:** | Must address | Misleading name, structural regression, 3+ duplication, or reinvented canonical helper |
| **Optional:** / **Consider:** | Suggestion | Worth considering, non-blocking |
| **Nit:** | Minor preference | Safe to ignore |

Lead with the highest-leverage findings in each section. Keep comments concise, specific, and grounded in file paths and line numbers.

## Output Format

```markdown
## Review: <target summary / ref>

### Summary
<1–2 sentences on what changed and overall health.>

### 1. Naming
- [Severity] `path/to/file:line` — issue + suggested name.
*(Or "No issues found.")*

### 2. Best Practices & Simplicity
- [Severity] `path/to/file:line` — issue + concrete remedy.
*(Or "No issues found.")*

### 3. Code Duplication
- [Severity] `path/to/file:line` — repeated pattern / existing canonical helper path + recommendation.
*(Note small/2nd-use repetitions as intentionally left alone only if relevant. Or "No issues found.")*

### 4. Safety Check
- [Severity] `path/to/file:line` — obvious bug or security concern + fix.
*(Or "No issues found.")*

### Verdict
**Approve** | **Request changes** — <brief rationale>
```

---
*Adapted and simplified from `addyosmani/agent-skills@code-review-and-quality`.*
