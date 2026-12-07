# Compass Lite: architecture and plan

Status: proposal for review, December 8, 2026. No code yet; module names are proposals.
Related: [diagrams.md](diagrams.md) (Mermaid diagrams), [spec-reference.md](spec-reference.md) (spec keys), [example_spec_file.md](example_spec_file.md), [spec.schema.json](spec.schema.json), [jira-tasks.md](jira-tasks.md). Builds on [Option B](harness-option-b-tool-using-agent.md).

## 1. Summary

Compass Lite replaces the skills elicitation part of Compass (today's `CollectExperiencesAgent` and `ExploreExperiencesAgentDirector`) with one tool-using agent built on Pydantic AI. A flow spec (YAML settings plus prompt instructions) configures it, including the order of the conversation. Code holds no fixed "collect, then explore" phases.

The agent talks to the jobseeker and records what it learns by calling tools. Tools are Python functions; some have side effects such as MongoDB writes, taxonomy skill linking and vector search. Code enforces a few hard limits and decides when the elicitation may end. Results are written in the shapes Compass already reads, so the Skills Report, preference elicitation and matching are unchanged.

Compass will run several flows side by side: `classic` (the current engine) and spec flows `lite_1`, `lite_2`, and so on. A deployment chooses which flows are on, and experiments can assign jobseekers to flows at random.

**Out of scope:** welcome, preference elicitation, recommender and farewell agents; the skill linker's internals; a separate safety and distress layer in front of the agent; the randomization design, which is to be confirmed.

## 2. Decisions

| # | Decision | Status |
|---|---|---|
| D1 | **Pydantic AI v2** runs the tool loop, pinned to one minor version (section 3). | Proposed |
| D2 | **Skills elicitation only.** The agent takes the place of `ExploreExperiencesAgentDirector` and hands over with `AgentOutput.finished=True`. | Decided Dec 4 |
| D3 | **The order is data.** `conversation.order` is a preset or a custom `flow` of units and steps. Code reads the flow and checks it; it never hard-codes phases. | Decided Dec 4 |
| D4 | **Every reply is annotated** (`asks`, `kind`, `experience_index`). Code counts kind and depth questions from the annotation, so the agent has no logging call to forget. | Proposed |
| D5 | **One write per turn.** Tools change the session in memory and queue side effects. Code saves once at the end of the turn, then starts the queued jobs. | Proposed |
| D6 | **The spec chooses when skills are linked** (`skills.linking`): `wait` (when an experience is done, before the next question), `background` (when done, as a job recorded in MongoDB, while the conversation goes on) or `at_the_end`. Default `background`. | Decided Dec 4; modes Dec 7; default kept Dec 8 |
| D7 | **Add `SELF_EMPLOYMENT` to `WorkType`**, for own-account work. | Decided Dec 8 |
| D8 | **One folder per flow**: `backend/app/conversation_flows/<flow_id>/spec.md`. `classic` is reserved. A flow that has run with jobseekers keeps its behavior; a change gets a new ID. | Decided Dec 7 |
| D9 | **Flow choice**: a deployment lists its enabled flows and its default. An experiment assignment, when there is one, overrides the default. A session keeps its flow for life. | Decided Dec 7 |
| D10 | **Texts per locale.** Every text the jobseeker reads from a spec is a map from locale to text, with `backend/app/i18n` codes. The instructions stay in English, and the agent writes in the jobseeker's language. | Decided Dec 7 |
| D11 | **One spec schema**, a versioned Pydantic model with generated JSON Schema. Unknown keys fail loading. Snake_case keys and values. | Decided Dec 4 and 7 |
| D12 | **Product owns the flows, the spec schema and its versions.** The product team writes and changes specs and commits them to Git, in the flow's folder. There is no separate sign-off: a flow is available once it is merged and loads in CI, and a deployment turns it on through configuration. | Decided Dec 8 |
| D13 | **Product translates and checks** the texts of each deployment. | Decided Dec 8 |
| D14 | **Background linking runs as async tasks in the backend**, tracked in a MongoDB collection (`compass_lite_linking_jobs`). The job is recorded before it starts, so if the instance shuts down, the job is still there and is rerun. | Decided Dec 8 |
| D15 | **The first evaluation uses Gemini models only.** | Decided Dec 8 |

## 3. Why Pydantic AI

Pydantic AI v2 (2.78) supports Python 3.14 and all three of our providers: Gemini on Vertex, Claude, and Ollama. It also gives us:

- typed tool dependencies;
- per-turn limits on model calls and tool calls;
- output validators that can refuse a reply;
- message history that serializes to JSON;
- fake models for tests;
- OpenTelemetry tracing, which feeds Langfuse.

The alternatives each have a gap:

| Option | Gap |
|---|---|
| Google ADK | Claude and Ollama only through LiteLLM; brings its own session runtime |
| OpenAI Agents SDK | Other providers only through a beta adapter; not yet version 1.0 |
| LangGraph | Python 3.14 not listed; heavier than one agent needs |
| Claude Agent SDK | Claude only; runs as a subprocess; Python 3.14 not listed |
| Our own loop | Three provider adapters, history, tracing and test models to write and maintain |

Pydantic AI has costs. It releases often, so we pin the version and upgrade on purpose. It bypasses our `LLMCaller`, so the usage figures in `llm_stats` must be rebuilt from Pydantic AI's own usage counts. The spike (ST-1) checks the Langfuse integration.

## 4. Architecture

```
POST /conversations/{id}/messages
  └ ConversationService ── FlowAssigner: classic or lite_* (fixed per session)
      └ LLMAgentDirector ── skills elicitation ──▶ CompassLiteAgent
          1. load flow spec (FlowRegistry) and session state
          2. budget used up? → closing line, finished
          3. Pydantic AI run: instructions + compacted history + tools + per-turn limits
          4. output guards (section 6)
          5. save the turn once: state, turn log, Compass-compatible experiences
          6. start queued jobs (background skill linking)
```

| Component | Role |
|---|---|
| `FlowRegistry` | Loads and validates every flow folder at startup |
| `FlowAssigner` | Picks the session's flow: experiment arm, else the deployment default |
| `FlowCursor` | Works out the current round and step from the spec and the state |
| `SpecMetChecker` | Decides whether the spec is met, and lists what is missing |
| Tools | Section 5 |
| `OutputGuards` | Section 6 |
| `MessageLocalizer` | Picks a spec text for the jobseeker's locale |
| `CompassLiteStore` | MongoDB: the session state and the turn log |
| `CompatibilityProjector` | Writes experiences in the shape `explore_experiences_director_state` expects |
| `SkillLinking` | Runs the existing `ISkillLinker` for an experience: in the turn (`wait`), as a job (`background`), or for all at the end |

**How the flow cursor works.** Each step has a completion test. The cursor returns the first step in the current round whose test fails, and the agent sees it through `get_coverage`. With `enforcement: advise`, the agent may take a detour and evaluation measures how often it does. With `enforcement: require`, a reply that does not fit the current step is sent back to the agent once. The presets and the steps are defined in [spec-reference.md](spec-reference.md#conversation).

## 5. Tools

| Tool | Does | Side effect |
|---|---|---|
| `record_experience` | Adds an experience; returns its index, or the index of an existing duplicate | Saved at the end of the turn |
| `add_responsibilities` | Adds tasks to an experience; drops duplicates | Saved at the end of the turn |
| `set_work_type` | Corrects a work type | Saved at the end of the turn |
| `mark_experience_done` | Closes an experience | Starts skill linking, per `skills.linking` |
| `get_coverage` | Returns the current step, questions left, and what is missing | None |
| `remove_experience`, `merge_experiences` | Corrections (optional) | Saved at the end of the turn |
| `search_occupations` | Taxonomy vector search, to tell apart a vague job title (optional) | Read only |
| `end_elicitation` | Asks to end; refused with the list of what is missing until the spec is met | Sets the outcome |

**How skills are made.** The agent never names skills. `mark_experience_done` hands the experience's title, work type and responsibilities to the existing skill linker. Taxonomy vector search finds candidate occupations and skills, and LLM steps rank them and pick the top skills (or the Livelihoods Classifier does this, per deployment). Every skill is therefore a taxonomy skill. One experience takes about 50 to 60 LLM calls, which is why `background` is the default.

The spec decides which optional tools the agent gets and which fields `record_experience` accepts. A tool given bad input returns a sentence the agent can act on, for example "experience 4 does not exist".

## 6. Hard limits in code

| Guard | Rule |
|---|---|
| Budget | When the budget is used up, the harness sends the closing line and ends the elicitation |
| One question | Text after the first question mark is dropped |
| No repeats | A repeated question is replaced with a fallback text |
| Fixed wording | A reply annotated as a kind or other-work question is replaced with the spec's text in the jobseeker's locale |
| Deadline | When a kind has not been asked by its deadline, the agent is told; if it still does not ask, the harness asks |
| Per-turn limits | When the agent exceeds its limit on model calls or tool calls, the harness sends a fallback question |
| End gate | The elicitation ends only through an allowed `end_elicitation`, or the budget |
| Empty answers | After repeated empty answers, the harness uses the fallback depth questions |

Every intervention is written to the turn log. The share of turns that needed an intervention is a health metric.

## 7. Integration with Compass

- **Hook.** For a `lite_*` session, `LLMAgentDirector` uses `CompassLiteAgent` in place of `ExploreExperiencesAgentDirector`. Routing and the hand-over to preference elicitation work as they do today.
- **State.** Three new MongoDB collections:
  - `compass_lite_state`: flow ID, spec hash, experiment arm, ledger, counters, compacted history;
  - `compass_lite_turns`: one document per turn, for evaluation;
  - `compass_lite_linking_jobs`: one document per skill linking job, with its status (D14).

  Compass's own conversation memory keeps the visible turns, as it does today.
- **Data downstream.** At each save, experiences are also written to `explore_experiences_director_state` in its existing shape. The Skills Report, the experiences API, metrics and matching read from there. The progress bar reads the flow cursor.
- **Hand-over.** With `background`, the harness waits for pending linking jobs, up to a time limit, and reruns failed ones; with `at_the_end`, it links every experience here. If they are not done in time, it sends the flow's wait message and finishes on the next turn. When linking is done, it sends the closing line with `finished=True`.
- **Configuration.**
  - Each deployment sets `BACKEND_CONVERSATION_FLOWS = {"enabled": ["classic", "lite_1"], "default": "classic"}`.
  - Startup fails on an invalid enabled flow. It warns when a flow lacks one of the deployment's locales.
  - Until the experiment service exists, experiment arms come from the existing `treatment_group`.

## 8. Evaluation

For each flow, locale and Gemini model, run simulated jobseekers and report:

- **Rule checks:** the pass rate of each spec rule (order, deadline, fixed wording, one question, no repeats, depth, budget, end gate) and how often guards stepped in;
- **Judge:** an LLM judge on wording (no suggested tasks; no dates, companies or pay; plain words; the jobseeker's language), and on whether the recorded experiences match the transcript;
- **Outcomes:** experiences and skills found, turns, latency (p50 and p95), and cost, compared with `classic` on the same personas.

Experiments with real jobseekers come after this report. Their analytics cover usage only (completion, drop-off and time per flow and arm); skills content belongs to Horizon.

## 9. Risks

| Risk | Mitigation |
|---|---|
| Two to five model calls per turn make replies slow | Per-turn limits; fast model tier; p95 latency reported from the start |
| The agent drifts from the spec | Annotations, the cursor, `require` mode and the guard rate |
| Background linking is lost when an instance shuts down | Jobs recorded in `compass_lite_linking_jobs` before they start; stale jobs are rerun at startup and at hand-over |
| `wait` makes the jobseeker wait after each experience | Time the linker in ST-1; use `wait` only where it is fast enough |
| Compatible experiences drift from what downstream reads | Contract tests on the Skills Report, the experiences API and matching input |
| Pydantic AI upgrades break the agent | Pinned version; tests with fake models in CI |
| Personal data in tool arguments and logs | Existing sensitive-data filter on the turn log and traces |

## 10. Plan

| Milestone | Done when | Sub-tasks |
|---|---|---|
| M0 Spike | Pydantic AI works with our Python, three providers and Langfuse | ST-1 |
| M1 Spec and flows | Schema, loader and flow folders; `lite_1` loads | ST-2, ST-3, ST-4 |
| M2 Harness | A full conversation runs from the command line, with any order | ST-5 to ST-11 |
| M3 Compass | A `lite_*` session reaches preference elicitation with linked skills, in more than one locale | ST-12 to ST-18 |
| M4 Evaluation | A per-flow and per-model report, and a comparison with `classic` | ST-19, ST-20, ST-21 |
| M5 Experiments | Flows assigned at random; a first deployment experiment | ST-22, then the first deployment experiment |
