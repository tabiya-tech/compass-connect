# Compass Lite: Jira sub-tasks

Status: drafts for team review, December 7, 2026. IDs are handles (ST-n). Jira assigns keys on creation.
Parent: CORE-916 (to confirm). Product: Compass. Project: Core.
Design: [architecture.md](architecture.md). Spec format: [spec-reference.md](spec-reference.md), [example_spec_file.md](example_spec_file.md).
New code goes under `backend/app/compass_lite/` unless a sub-task says otherwise. Every sub-task includes its unit tests. No sub-task makes real model calls in CI (`ALLOW_MODEL_REQUESTS = False`).

## Overview

| Milestone | Sub-tasks |
|---|---|
| M0 Spike | ST-1 |
| M1 Spec and flows | ST-2, ST-3, ST-4 |
| M2 Harness | ST-5, ST-6, ST-7, ST-8, ST-9, ST-10, ST-11 |
| M3 Compass integration | ST-12, ST-13, ST-14, ST-15, ST-16, ST-17, ST-18 |
| M4 Evaluation | ST-19, ST-20, ST-21 |
| M5 Experiments | ST-22 |

```
ST-1 ─▶ ST-7 ─┐
ST-2 ─▶ ST-3 ─▶ ST-4 ─▶ ST-5 ─▶ ST-6 ─▶ ST-8 ─▶ ST-9 ─▶ ST-11
ST-2 ─▶ ST-10 ──────────────────────────▶ ST-8
ST-8 ─▶ ST-12 ─▶ ST-13 ─▶ ST-14 ─▶ ST-15, ST-17, ST-18 ─▶ ST-22
ST-16 ─▶ ST-13
ST-11 ─▶ ST-19 ─▶ ST-20 ─▶ ST-21
```

---

## M0 Spike

### ST-1: Spike: Pydantic AI on our stack, and time the skill linker

- **Description.** Add `pydantic-ai-slim[google,anthropic,openai]==2.78.*` with Poetry. Run one agent with one tool on Gemini (Vertex, `GoogleModel` + `GoogleCloudProvider`), Claude (`AnthropicModel`) and Ollama (`OllamaModel`). Export spans to Langfuse v4 with `Agent.instrument_all()`. Time `ISkillLinker.execute` on sample experiences.
- **Touches.** `backend/pyproject.toml`, `poetry.lock`, a throwaway script under `backend/scripts/`.
- **Acceptance criteria.**
  - The dependency resolves with `google-genai`, `anthropic` and `langfuse` and installs in the Docker image and CI (Python 3.14).
  - The tool call succeeds on all three providers with deployment credentials.
  - Spans appear in Langfuse under a parent trace, with token usage. Note whether usage is read from `gen_ai.aggregated_usage.*` (instrumentation format 5).
  - A `FunctionModel` test runs in CI with no network.
  - Linker latency p50 and p95 per experience, per linker (`llm_pipeline`, `classifier`) and model tier, recorded in a short note.
- **Out.** No production code. If the spike fails, fall back to tools emulated through structured output on `LLMCaller` (Option B, B2).

---

## M1 Spec and flows

### ST-2: Flow spec schema model and JSON Schema export

- **Description.** Pydantic v2 models for the spec settings, as in `spec-reference.md`. `extra="forbid"` everywhere. Cross-field validation:
  - every text has every locale in `locales`;
  - `flow` is present exactly when `order` is `custom`;
  - no `ask_kind` or `ask_other_of_kind` step with unit `experience`;
  - kind IDs are unique;
  - `{kind}` and `{title}` placeholders are present;
  - the deadline is below the budget;
  - `skills.give: show` needs `wait` or `background`;
  - `next_compass_step` needs linking.

  Export the JSON Schema to `docs/compass-lite/spec.schema.json`.
- **Touches.** `compass_lite/spec/models.py`, `compass_lite/spec/export_schema.py`.
- **Acceptance criteria.**
  - `example_spec_file.md` validates.
  - One failing test per validation rule, with the key named in the error.
  - A CI test fails when the committed `spec.schema.json` differs from the generated one.
  - `Locale` comes from `app.i18n.types`, not a copy.
- **Depends on.** None.

### ST-3: Spec loader: front matter, placeholders, lint

- **Description.** `load_spec(path) -> (FlowSpec, warnings)`:
  - split the YAML front matter from the body, and parse with `yaml.safe_load`;
  - replace `{{ dotted.setting }}` placeholders in the body, failing on an unknown path;
  - store a SHA-256 of the file;
  - return lint warnings for unused blocks (`collect` without a `collect` step) and for numbers written in words that contradict a setting.
- **Touches.** `compass_lite/spec/loader.py`. Add `pyyaml` as a direct dependency (today it is only transitive).
- **Acceptance criteria.**
  - Missing front matter, invalid YAML, a non-mapping top level, invalid settings and an unknown placeholder each raise `SpecLoadError` with the file name.
  - Placeholders are filled from the validated settings.
  - Warnings are returned, not raised.
- **Depends on.** ST-2.

### ST-4: Flow folders and `FlowRegistry`

- **Description.** Create `backend/app/conversation_flows/`:
  - `README.md`;
  - `classic/README.md`;
  - `lite_1/spec.md`, a copy of `example_spec_file.md`.

  `FlowRegistry` loads every `lite_*` folder at startup, checks that `id` equals the folder name, treats `classic` as built in, and caches flows by ID and hash.
- **Touches.** `compass_lite/flows.py`; the `conversation_flows/` folder; the Dockerfile, if the folder is not already copied.
- **Acceptance criteria.**
  - `FlowRegistry.get("lite_1")` returns the loaded spec, and `get("classic")` returns a built-in marker.
  - A folder whose `id` does not match its name fails to load.
  - A CI test loads every flow folder and fails on any error.
  - The folder is present in the built image.
- **Depends on.** ST-3.

---

## M2 Harness (runs without Compass)

### ST-5: Session state, `FlowCursor` and `SpecMetChecker`

- **Description.**
  - `CompassLiteState` (Pydantic): `session_id`, `flow_id`, `spec_sha256`, `locale`, the experiment arm, the ledger, asked questions, counters, `outcome`, `message_history`. Ledger entries hold uuid, title, work type, responsibilities, depth count, done and deleted flags.
  - `FlowCursor.position(spec, state)`: a pure function returning round, step, focus and `missing[]`, walking `flow_plan` for the three units.
  - `SpecMetChecker.check(spec, state)`: returns `met` and `missing[]` as sentences.
- **Touches.** `compass_lite/state.py`, `compass_lite/flow.py`, `compass_lite/spec_met.py`.
- **Acceptance criteria.**
  - Table-driven tests for each preset and for one custom flow: step order, round changes, and `UNKNOWN` work types waiting in the current round.
  - `depth` completion covers `questions_per_experience`, `task_target`, `stop_when_a_question_adds_nothing` and `mark_experience_done`.
  - Deadline status is reported when `questions_left <= deadline`.
  - No I/O and no model in these modules.
- **Depends on.** ST-4.

### ST-6: Agent tools with a per-turn unit of work

- **Description.** `CompassLiteDeps` (session unit of work, spec, cursor, search services, clock). Core tools: `record_experience`, `add_responsibilities`, `set_work_type`, `mark_experience_done`, `get_coverage`. Optional tools: `remove_experience`, `merge_experiences`, `search_occupations` (via `OccupationSearchService`, cached per session).
  - Tools change state in memory, and side effects go to `session.outbox`.
  - The toolset is filtered by `tools.enabled`.
  - The argument model of `record_experience` is built from `tools.experience_fields`.
  - Bad input raises `ModelRetry` with an actionable sentence.
- **Touches.** `compass_lite/tools/`, `compass_lite/deps.py`.
- **Acceptance criteria.**
  - A duplicate `record_experience` (normalized title) returns the existing index.
  - Duplicate responsibilities are dropped.
  - `mark_experience_done` adds one linking item to the outbox, and only once.
  - Disabled optional tools are not offered to the model (checked with `TestModel`).
  - No tool writes to MongoDB.
- **Depends on.** ST-5.

### ST-7: Model factory

- **Description.** Map `agent.model` to a Pydantic AI model:
  - `default`, `reasoning` and `deep_reasoning` resolve through `LLM_PROVIDER`, `resolve_model_name` and the `LLM_*_MODEL` settings;
  - a `provider:model` string is used as is;
  - `model_settings.gemini_temperature` and `claude_effort` map to each provider's settings;
  - Vertex project and location come from the existing environment, and Ollama from `OLLAMA_BASE_URL`.
- **Touches.** `compass_lite/models.py`.
- **Acceptance criteria.**
  - Unit tests for each provider and tier mapping.
  - An unsupported provider or model raises at startup, not mid-conversation.
- **Depends on.** ST-1.

### ST-8: `CompassLiteAgent` turn runner

- **Description.** A subclass of `app.agent.Agent`; the Pydantic AI `Agent` is built once per flow. Each turn:
  - **Instructions:** a dynamic `@agent.instructions` built from the rules rendered from the settings, the body, the jobseeker's language, the ledger, the cursor position and any system notes. They are never stored in history.
  - **Output type:** `AgentReply{message, asks, kind, experience_index}` or `EndRequest{reason}`. The `EndRequest` validator calls `SpecMetChecker`; while the spec is not met it raises `ModelRetry` with `missing[]`, except for `user_stopped` when `ending.user_can_stop` is set.
  - **Limits:** `UsageLimits(request_limit, tool_calls_limit)` from `spec.agent`.
  - **History:** compacted with a `ProcessHistory` capability to the last N turns.
  - **Counters:** updated from the annotation.
  - **Result:** `AgentOutput` with `llm_stats` built from `RunUsage`.
- **Touches.** `compass_lite/agent.py`, `compass_lite/prompt.py`.
- **Acceptance criteria.**
  - `FunctionModel` scripts cover a normal turn, a refused end, an allowed end, `user_stopped` and `UsageLimitExceeded` (which yields the fallback question with state kept).
  - Stored history round-trips through `ModelMessagesTypeAdapter`.
  - Instructions are absent from stored history.
- **Depends on.** ST-6, ST-7, ST-10.

### ST-9: Output guards

- **Description.** Guards on the reply, in order:
  - budget, then the closing line;
  - one question (cut after the first `?`);
  - no repeats (normalized match against asked questions, then `typical_day`, then `other_work`);
  - fixed wording (`asks: kind`, `other_of_kind` or `other_work` gets the spec text in the jobseeker's locale);
  - deadline (a system note, then the harness asks; or `ask_it_ourselves`);
  - empty answers (`depth_fallbacks`);
  - with `flow.enforcement: require`, one `ModelRetry` for an off-step reply.

  Each intervention is recorded in the turn log.
- **Touches.** `compass_lite/guards.py`.
- **Acceptance criteria.**
  - One test per guard, plus one test for guard order.
  - Every intervention appears in the turn log entry, with its type and the original text.
- **Depends on.** ST-8.

### ST-10: `MessageLocalizer`

- **Description.** Resolve a spec text for the locale in `user_language_ctx_var`:
  - exact locale, then the same language (`en-GB` → `en-US`), then `default_locale`, with each fallback logged;
  - fill `{kind}` from the kind's `name` and `{title}` from the experience;
  - pass the jobseeker's language name to the instructions.
- **Touches.** `compass_lite/messages.py`.
- **Acceptance criteria.**
  - Tests for exact match, same-language fallback, default fallback and placeholder filling.
  - Uses `app.i18n.types.Locale`.
- **Depends on.** ST-2.

### ST-11: Local CLI runner

- **Description.** `python -m app.compass_lite.cli --flow lite_1 --locale en-US [--model ...]`.
  - An interactive chat backed by an in-memory store.
  - After each turn it prints the ledger, the cursor position and guard interventions.
  - It writes the turn log to JSONL.
  - Skill linking is set to `off` unless `--link` is passed.
- **Touches.** `compass_lite/cli.py`, in-memory store.
- **Acceptance criteria.**
  - A full conversation on `lite_1` reaches the closing line against Gemini.
  - The JSONL turn log has one record per turn, with tool calls, their arguments and results.
- **Depends on.** ST-9.

---

## M3 Compass integration

### ST-12: Persistence

- **Description.** `CompassLiteStore` saves the whole turn in one commit:
  - `compass_lite_state` is upserted, with an optimistic `version` field;
  - one document per turn is inserted into `compass_lite_turns`;
  - linking jobs queued in the turn are inserted into `compass_lite_linking_jobs` with status `pending`, in the same commit.

  Add an optional `compass_lite_state` to `ApplicationState`. Load and save it in `DatabaseApplicationStateStore`, in-memory, and JSON stores. Add collection names to `database_collections.py` and indexes on `session_id`, on `session_id` plus turn number for turns, and on `status` plus `updated_at` for linking jobs.
- **Touches.** `compass_lite/store.py`, `app/application_state.py`, `app/store/*`, `app/server_dependencies/database_collections.py`.
- **Acceptance criteria.**
  - A state round-trip test runs on `pymongo_inmemory`.
  - A version conflict raises, and nothing is half written.
  - Sessions without a Compass Lite state load unchanged.
- **Depends on.** ST-8.

### ST-13: Compatibility projection into `explore_experiences_director_state`

- **Description.** On each commit, write ledger experiences as `ExperienceEntity` into `experiences_state` (`dive_in_phase`: `NOT_STARTED`, then `LINKING_RANKING`, then `PROCESSED`), `explored_experiences` (via `get_editable_experience`), `deleted_experiences` and `conversation_phase`. Depth questions and answers go to `questions_and_answers`.
- **Touches.** `compass_lite/projection.py`.
- **Acceptance criteria.**
  - Contract tests run the experiences API service, `skills_report`, `_upgrade_state` (preference snapshot and recommender skills vector) and the metrics recorder on projected state, with no errors and the expected counts.
- **Depends on.** ST-12. Uses ST-16 if signed off.

### ST-14: Wire flows into the conversation route

- **Description.**
  - **Config:** parse `BACKEND_CONVERSATION_FLOWS` (`{"enabled": [...], "default": "classic"}`) in `app/server.py` into `ApplicationConfig`, and map it from `config/*.json`. Startup fails on an invalid enabled flow and warns when a flow does not cover a locale in `BACKEND_LANGUAGE_CONFIG`.
  - **Director:** for `lite_*` sessions, `LLMAgentDirector` uses `CompassLiteAgent` under `AgentType.EXPLORE_EXPERIENCES_AGENT`.
  - **Callers:** add a branch in `ConversationService._send` (the `set_state` wiring) and in `E2EChatExecutor`.
  - **Progress bar:** `get_current_conversation_phase_response` reads the cursor for `lite_*` sessions.
- **Touches.** `app/server.py`, `app/app_config.py`, `app/agent/agent_director/llm_agent_director.py`, `app/conversations/service.py`, `app/conversations/utils.py`, `evaluation_tests/e2e_chat_executor.py`, `app/server_dependencies/agent_director_dependencies.py`.
- **Acceptance criteria.**
  - With no config, behavior and tests match today.
  - A `lite_1` session goes from welcome through elicitation to preference elicitation in an end-to-end test using `FunctionModel`.
  - A session keeps its flow ID across requests and redeploys.
- **Depends on.** ST-13.

### ST-15: Skill linking modes and hand-over

- **Description.** Implement `skills.linking`:
  - `wait`: link in the turn, before the reply;
  - `background`: after commit, start an async task per job recorded in `compass_lite_linking_jobs`, and move it through `pending`, `running`, `done` or `failed`, with a heartbeat while it runs; write the result with a version check. At startup and at hand-over, rerun jobs that are `pending`, `failed`, or `running` with a stale heartbeat, so a job survives an instance shutdown;
  - `at_the_end`: link everything at hand-over.

  Hand-over waits for pending jobs up to a limit (default 60 seconds), reruns failed or stale ones, re-projects, then returns `finished=True` with `closing_line`. On timeout it sends `wait_for_skills` and finishes on the next turn. With `skills.give: show`, add a skills message: right away with `wait`, or on the first turn after the job is done with `background`. Uses `ISkillLinker` from `get_skill_linker` (per `skills.linker` or `BACKEND_SKILL_LINKER`) and `ExperienceSummarizer`.
- **Touches.** `compass_lite/linking.py`, `compass_lite/agent.py`.
- **Acceptance criteria.**
  - Tests per mode with a fake linker: latency added to the turn (`wait` only), job states, a rerun after a simulated shutdown, the timeout path, and the timing of the show message.
  - After hand-over, every non-deleted experience has `top_skills`.
- **Depends on.** ST-12, ST-14.

### ST-16: `SELF_EMPLOYMENT` work type

- **Description.** Add `SELF_EMPLOYMENT` to `WorkType`: short and long labels, i18n keys, `from_string_key`. In the skill linker it is handled like paid work (not ICATUS). Add it to metrics types and charts, and map it to the existing frontend self-employment section and labels.
- **Touches.** `app/agent/experience/work_type.py`, `app/agent/skill_linker/llm_pipeline/tools/infer_occupation/tool.py`, `app/metrics/*`, `frontend/src/experiences/*`, locale files.
- **Acceptance criteria.**
  - Round-trip tests for the enum.
  - The linker selects non-ICATUS occupations for it.
  - The report renders the self-employment section.
  - Existing stored values load unchanged.
- **Depends on.** Nothing (decision D7).

### ST-17: Tracing, `llm_stats` and data filtering

- **Description.** Bridge Pydantic AI OpenTelemetry spans into the existing `conversation.turn` Langfuse trace (`common_libs/observability`), with flow ID, spec hash and experiment arm as attributes. Run tool arguments and results through `app/sensitive_filter` before they reach spans and the turn log. Fill `AgentOutput.llm_stats` from `RunUsage` per model request.
- **Touches.** `compass_lite/agent.py`, `common_libs/observability/*`.
- **Acceptance criteria.**
  - One trace per turn, with model and tool spans as children.
  - Token counts match the provider response.
  - A test with a seeded PII string shows it filtered in spans and the turn log.
  - Existing LLM usage metrics include Compass Lite turns.
- **Depends on.** ST-1, ST-14.

### ST-18: `FlowAssigner` and experiment adapter

- **Description.** `FlowAssigner.assign(user, session) -> {flow_id, experiment_id, arm}` returns the experiment assignment if one applies, else the deployment default. The assignment is sticky per user and stored on the session at its first turn.
  - The interface (`ExperimentAssignmentSource`) is prepared for the experiment service, whose randomization design is separate work.
  - The first adapter maps `user_preferences.experiments.treatment_group` through `BACKEND_CONVERSATION_FLOWS_BY_GROUP`.
  - An assignment that names a disabled flow fails at startup, for config errors, or falls back to the default with an error log, at run time.
- **Touches.** `compass_lite/assignment.py`, `app/conversations/service.py`.
- **Acceptance criteria.**
  - Tests: no experiment gives the default flow; same user across sessions gives the same flow; a disabled flow is refused; experiment and arm are recorded on the session.
- **Depends on.** ST-14. The randomization design is to be confirmed separately.

---

## M4 Evaluation

### ST-19: Rule checks on the turn log

- **Description.** Pure checks over a conversation's turn log and spec, each returning pass or fail with evidence:
  - kinds asked in order and by the deadline;
  - fixed texts word for word in the session's locale;
  - one question per message;
  - no repeats;
  - depth questions per experience;
  - budget kept;
  - ended through the gate;
  - order compliance against the cursor;
  - the guard rate.
- **Touches.** `evaluation_tests/compass_lite/rule_checks.py`.
- **Acceptance criteria.**
  - Each check is tested on hand-made passing and failing logs.
  - The checks run on the CLI's JSONL output and on `compass_lite_turns`.
- **Depends on.** ST-11.

### ST-20: Judge, personas and report

- **Description.** An LLM judge for the wording rules: no suggested tasks; no dates, companies or pay; plain words; names the experience; written in the session's language. It also checks the ledger against the transcript: nothing invented, work types correct. Personas: the existing `core_e2e_tests_cases.py` cases, the flow's own `personas.yaml`, and four new ones (market seller, carer with no paid work, off-topic, one-word answers). A report command runs a flow × locale × Gemini model grid and writes rule pass rates, judge scores, guard rate, experiences and responsibilities against expected counts, turns, p50 and p95 latency, and cost.
- **Touches.** `evaluation_tests/compass_lite/` (judge, personas, runner, report).
- **Acceptance criteria.**
  - One command produces a markdown and JSON report for `lite_1` on one model with all personas.
  - Runs are reproducible from a seed and a model version.
- **Depends on.** ST-19.

### ST-21: Comparison with `classic`

- **Description.** Run `classic` and the candidate `lite_*` flows on the same personas and models. Compare experiences found, skills linked, turns, latency and cost. Write up a recommendation of flows for the first experiment.
- **Touches.** `evaluation_tests/compass_lite/compare.py`.
- **Acceptance criteria.**
  - A side-by-side report on the Gemini models configured for the deployment.
  - The recommendation is written up.
- **Depends on.** ST-20, ST-14.

---

## M5 Experiments

### ST-22: Usage analytics per flow and arm

- **Description.** Add flow ID, experiment and arm to the metric events of Compass Lite sessions. Extend the deployment analytics queries and dashboard with completion, drop-off by step and time to complete per flow and arm. Usage metrics only; skills content belongs to Horizon.
- **Touches.** `app/metrics/*`, `app/analytics/*`, dashboard charts.
- **Acceptance criteria.**
  - Events for `lite_*` and `classic` sessions carry flow and arm.
  - The dashboard filters by flow and arm.
  - Existing charts are unchanged when no experiment runs.
- **Depends on.** ST-18.

The first experiment in a deployment (choosing the deployment and flow, agreeing with its research team, switching on the config) is a separate story, outside these sub-tasks.
