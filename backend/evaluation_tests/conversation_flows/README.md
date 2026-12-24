# Harness evaluations

Evaluations for the declarative conversation flow engine (`app/conversation_flows/`).

The conversation flow engine is spec-driven: product changes a YAML file and the conversation changes, with no code
review in between. These evaluations are the safety net for that. They answer five questions about
any flow, before and after a spec change:

1. Does it **follow the spec**? (topics, budget, close)
2. Does it **capture what the jobseeker said**? (experiences, types, tasks)
3. Does it **ask good questions**? (style rules, one question, no repeats)
4. Does it **deliver the outcome**? (skills linked, Skills Report, no recommendations)
5. Does it **leave the legacy flow alone**?

## The two layers

| Layer | Where | Runs | LLM | Cost |
|---|---|---|---|---|
| **A. Deterministic** | `app/conversation_flows/test_eval_*.py` | every CI run | none | free |
| **B. Conversation evals** | this folder, marked `evaluation_test` | on demand / nightly | real | a few dollars per run |

Layer A lives next to `app/conversation_flows/` because it tests the engine itself. Layer B lives here because it
is an evaluation of a *flow*, and a flow is data.

### Layer A: what runs in CI

```bash
cd backend
poetry run pytest app/conversation_flows evaluation_tests/conversation_flows
```

| File | What it pins down |
|---|---|
| `test_eval_lite_trace.py` | Four scripted jobseekers run the whole lite flow. The directive trace of each is snapshotted. |
| `test_eval_spec_swap.py` | Copy the lite spec, change one thing, run the same jobseeker: the conversation moves in exactly that way. |
| `test_eval_multi_flow.py` | The same jobseeker through `compass_lite` and `compass_lite_breadth_first`: two valid, different conversations. |
| `test_eval_no_recommendations.py` | A session pinned to a flow never reaches preference elicitation, matching or recommendations; a session with no flow still does. |
| `test_metrics.py` (here) | Every Layer B metric, against conversations built by hand. |
| `test_scoring.py` (here) | Scoring and reporting end to end, with a stubbed judge: every metric is produced, a judge's verdicts reach the right metrics, a judge that is down does not fail a run. |
| `test_trace_collector.py` (here) | The evaluations can still read the orchestrator's turn traces out of its logs. |
| `test_personas.py` (here) | Every persona file and threshold is valid, and the thresholds still name the metrics that are scored. |

#### The trace snapshots

`test_eval_lite_trace.py` stores one JSON file per scripted jobseeker in
`app/conversation_flows/eval_snapshots/`. Each file is the conversation as a list of turns: the
action, why the planner chose it, what it was about, and the budget at that point.

A planner change or a spec change that moves a conversation shows up as a diff in those files, which
is the point: it is reviewed as a conversation, not as a line of Python. When a diff is intended:

```bash
cd backend
UPDATE_EVAL_SNAPSHOTS=1 poetry run pytest app/conversation_flows/test_eval_lite_trace.py
git diff app/conversation_flows/eval_snapshots   # read this before you commit it
```

### Layer B: conversations against real models

These cost money and need LLM credentials, so they are marked `evaluation_test` and are deselected by
the CI command in `AGENTS.md`.

```bash
cd backend

# One persona, as a pytest
poetry run pytest -k lite_terse_answers evaluation_tests/conversation_flows/test_compass_lite_flow.py

# Every persona, once each
poetry run pytest -m "evaluation_test" evaluation_tests/conversation_flows/test_compass_lite_flow.py

# One stage of the conversation flow at a time
poetry run pytest -m "evaluation_test" evaluation_tests/conversation_flows/test_extractor_agent.py
poetry run pytest -m "evaluation_test" evaluation_tests/conversation_flows/test_interviewer_agent.py
```

| File | What it evaluates |
|---|---|
| `test_compass_lite_flow.py` | A whole conversation per persona, scored on every metric. |
| `test_extractor_agent.py` | Stage 2 alone: one answer at a time, in, tool calls out. |
| `test_interviewer_agent.py` | Stage 5 alone: one directive in, one question out, judged against the flow's style rules. |

The two agent files exist so that a drop in end-to-end quality can be pinned on a stage. When
`experience_recall` falls, run the Extractor evaluation: if it still passes, the Extractor is hearing
people fine and the Interviewer stopped asking.

## The full run and its report

```bash
cd backend
poetry run python -m evaluation_tests.conversation_flows.run_eval \
    --flow compass_lite --personas all --repeats 3 --out logs/flow_eval/$(date +%F)
```

An LLM gives a different conversation every time, so one run of one persona proves very little.
`--repeats 3` is the usual baseline: the report shows the mean against the threshold and the worst
case next to it.

It writes:

```text
logs/flow_eval/<date>/
  report.md                        # the table you read
  report.json                      # the same figures, for the next run to compare against
  <persona>/run_<n>/
    conversation_context.md        # the transcript
    conversation_context.json
    turn_traces.json             # one record per turn: directive, extraction, guardrail, cost
    metrics.json
```

Reading `report.md`:

- **Mean** is what the threshold is checked against. **Min** is the worst conversation; a good mean
  with a bad min usually means one persona is failing and the others are carrying it.
- **Result** is `pass`, `FAIL`, or `—` for the cost figures, which are reported but never fail a run.
- **vs baseline** appears when you pass `--baseline <path to an earlier report.json>`.
- A note at the top says how many LLM judgements failed. A run with failed judgements scores
  *forgivingly*, so its judged metrics are an upper bound. Do not set thresholds from such a run.

Compare against an earlier run:

```bash
poetry run python -m evaluation_tests.conversation_flows.run_eval \
    --repeats 3 --out logs/flow_eval/today \
    --baseline logs/flow_eval/last-week/report.json
```

The command exits non-zero when a threshold is missed, so it can gate a nightly job as it stands.

## How the pieces fit

```text
personas/*.yaml          who is interviewed, and what the conversation flow should end up with
personas.py              reads and validates them
chat_executor.py runs one conversation through the real chat path, collects the turn traces
metrics.py               the pure scoring functions (unit-tested in test_metrics.py)
judges.py                the LLM judges, for what a rule cannot decide
scoring.py               the glue: which metrics need a judge, and what to ask it
thresholds.yaml / .py    the limits, and whether a run passes them
reporting.py             the per-conversation folders and report.md / report.json
run_eval.py      the CLI that runs the lot
```

The traces are read out of the orchestrator's own structured log lines, not from a hook inside the
orchestrator. Nothing in `app/conversation_flows/` knows an evaluation exists. `test_trace_collector.py`
is what keeps that join from breaking silently.

## Adding a persona

A persona is one YAML file in `personas/`. Its file name must equal its `id`, because the id names
the report folders.

```yaml
id: lite_market_porter          # must equal the file name
flow_id: compass_lite           # the flow that interviews them
region_context_id: kenya_en     # the locale, framing and glossary of the prompts
locale: en-US
country: KENYA
max_turns: 40                   # a safety net, not a budget
simulated_user_prompt: |
  You are ... (who they are, what work they have done, and how they answer)
ground_truth:
  expect_stop: false            # true if the persona asks to stop part-way
  experiences:
    - title: "Carrying loads at the market"
      experience_type: FORMAL_SECTOR_WAGED_EMPLOYMENT
      key_responsibilities:
        - "carries sacks from the lorries"
        - "stacks the produce on the stalls"
```

Rules of thumb for the prompt:

- **List exactly the work they have done, and say "and nothing else".** Recall and precision are both
  scored against that list, so a persona who improvises invents work the orchestrator is then punished for
  recording.
- **Say how they answer, not only what they know.** "Answer in at most six words" is what makes
  `lite_terse_answers` a different test from `lite_casual_multi_job`.
- **Tell them not to end the conversation and not to ask questions**, unless that is the behaviour
  under test (`lite_requests_stop` is the one that stops).
- **Keep `key_responsibilities` to things they would actually say**, in their own register. They are
  judged by meaning, not by wording, but a responsibility nobody would ever mention makes
  `responsibility_recall` measure the persona rather than the conversation flow.

`test_personas.py` checks every file in CI: the id matches the name, the flow and region exist, the
experience types are ones the flow can produce, and each piece of work has something the person does.

## Evaluating a new flow spec

This is the workflow when product changes a YAML or adds a flow.

1. **Add the spec** under `app/conversation_flows/specs/flows/`. The loader validates it on import,
   and `test_eval_multi_flow.py` will run any flow it is pointed at.
2. **Point personas at it.** Copy the persona files that still make sense, change `flow_id`, and give
   each copy a new id. Reusing the same ground truth across two flows is what makes the comparison
   mean something.
3. **Add a threshold profile** in `thresholds.yaml` under the new flow's name, and write the
   `rationale`. Start from `compass_lite`.
4. **Run a baseline** before you change anything else:
   ```bash
   poetry run python -m evaluation_tests.conversation_flows.run_eval \
       --flow <new_flow> --repeats 3 --out logs/flow_eval/<new_flow>-baseline
   ```
5. **Set the thresholds from the baseline**, not from hope. See below.
6. **Attach `report.md` to the pull request.**

## Setting the thresholds

The values in `thresholds.yaml` are the starting values from the sub-task plan. They have not been
tuned yet, and the file says so. To tune them:

1. Run a baseline with `--repeats 3` over every persona, on the models production uses.
2. For each metric, set the limit to the **baseline mean minus a margin** that covers the spread you
   see between repeats. A metric whose repeats sit between 0.82 and 0.95 does not get a 0.95 limit.
3. Leave at `1.0` the four metrics that are decided by code rather than by a model
   (`within_budget`, `topics_resolved_rate`, `skills_report_buildable`, `no_recommendations`). If one
   of those drops, there is a bug, not a bad day.
4. Write the reason into `rationale` in the same commit. `test_personas.py` fails if it is empty.

## Before merging CORE-918

The ticket's last acceptance criterion is that the current flow is unchanged. Conversation flows are off by
default (no `BACKEND_CONVERSATION_FLOW_ID`), so the check is that the legacy numbers have not moved:

```bash
cd backend

# 1. Run the existing golden set with no flow configured
poetry run pytest -m "evaluation_test" evaluation_tests/test_golden_set.py

# 2. Collect the baseline metrics for the golden transcripts
poetry run python -m evaluation_tests.golden_transcript_runner \
    --output-dir evaluation_tests/golden_transcripts/output

# 3. Compare against the committed baseline
poetry run python -m evaluation_tests.generate_baseline_report
poetry run python -m evaluation_tests.check_metrics_thresholds
```

The legacy figures must not change. `test_eval_no_recommendations.py` already covers the routing half
of this in CI; this covers the quality half.

## If an evaluation finds a bug

Do not change `app/conversation_flows/` from here. Raise it against the code that owns it:

- a wrong directive, a wrong close, a topic asked too often → the planner (`stages/planner.py`)
- a missed or invented experience → the Extractor (`stages/extractor.py`) or its prompt
- a bad question → the Interviewer (`stages/interviewer.py`) or its prompt
- an experience that reaches the Skills Report wrong → `projection.py`

An evaluation that changes to accommodate a bug stops being a safety net.
