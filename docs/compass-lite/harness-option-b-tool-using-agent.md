# Compass Lite harness: Option B, tool-using agent

Status: chosen approach, planning phase
Follow-up: [architecture.md](architecture.md) settles Q1 to Q3 and replaces the "no framework, B2 first" start with Pydantic AI (decision D1).
Reference spec: `grid_s3_b_d3` (local test copy: `sample_spec_file`). The spec schema and prompt body will change; this plan does not depend on any single key.

## 1. Summary

One LLM agent runs the conversation. The flow spec (settings rendered as text, plus the prompt body) becomes its system prompt. The agent talks to the jobseeker directly and keeps state by calling tools: it records experiences and responsibilities, checks coverage, and asks to end the conversation. The harness runs the tool loop, stores the state, and enforces a small set of hard limits in code:

- the question budget,
- one question per message,
- the "spec met" check before the conversation may end.

Everything else in the spec (question order, depth questions, wording rules) is followed by the agent and measured by evaluation. Code does not guarantee those rules.

## 2. Why Option B

- A new flow usually needs only a new spec file. Spec authors can try ideas on the test bench without code changes.
- The agent can follow a jobseeker's detour and steer back in its own words.
- The harness code stays small.

Accepted costs, and how this plan limits them:

| Cost | Mitigation in this plan |
|---|---|
| Spec rules are followed most of the time, not guaranteed | Hard limits in code (section 6); rule-compliance metrics on every run (section 10) |
| Two to five LLM calls per turn | Cap tool rounds per turn; use the fast model tier; measure latency from the first milestone |
| Behaviour varies by model | Run the same personas on every configured model; publish a per-model pass rate |
| Harder to debug | Log every tool call, its arguments and result, per turn |

## 3. Architecture

```
Jobseeker message
      │
      ▼
SpecAgentHarness  (implements the AgentDirector/Agent interface)
      │  1. load session state (ledger, turn log, counters)
      │  2. build prompt: system = render(spec.settings) + spec.body
      │                    + state snapshot + transcript
      ▼
Tool loop  (max N rounds per turn)
      │   LLM ──▶ tool call ──▶ ToolExecutor (pure Python, reads/writes state)
      │   LLM ◀── tool result
      │   ... until the LLM returns a message for the jobseeker
      ▼
Output guards  (one question, no repeat, budget, end gate)
      │
      ▼
Reply to jobseeker  +  turn log entry  +  saved state
```

Components:

| Component | Responsibility |
|---|---|
| `SpecLoader` | Parses front matter into a versioned Pydantic model; keeps the body as text; warns on unknown keys; fails on settings that have no handler |
| `PromptRenderer` | Turns settings into a short "Rules of this flow" section placed before the body (budget, order of kinds, fixed questions to use word for word) |
| `SessionState` | Ledger of experiences, counters (questions asked, per-kind status, depth questions per experience), turn log. Persisted with the conversation in MongoDB |
| `ToolExecutor` | Implements the tools in section 5 as plain functions over `SessionState` |
| `ToolLoop` | Calls the LLM, runs requested tools, feeds results back, stops at a reply or at the round cap |
| `OutputGuards` | Enforces the hard limits in section 6 on the reply |
| `SpecMetChecker` | Code predicates that decide whether the spec is met (section 7) |

## 4. How the spec becomes behaviour

1. **Settings** are parsed and validated. Two uses:
   - rendered into the system prompt as plain rules the agent reads;
   - read by code for the hard limits (`question_budget`, `one_question_per_message`, `kinds_of_work.kinds`, `depth.questions_per_experience`, `fixed_questions`, `model_settings`).
2. **Body** is passed to the agent unchanged. The current sample body assumes "a program picks the slot each turn". For Option B the body needs a rewrite so the agent owns the order (see open question Q1).
3. **Drift check**: a lint step at load time flags settings the body contradicts, for example a body that says "three depth questions" while `questions_per_experience: 2`. This addresses the sample file's own warning ("The instructions do not read the settings").

## 5. Tools

First draft. Names and arguments will change with the schema.

| Tool | Arguments | Returns | Notes |
|---|---|---|---|
| `record_experience` | `title`, `work_type` (enum incl. `UNKNOWN`), `responsibilities[]` | `experience_index` | Rejects a duplicate title; the agent must use `add_responsibilities` |
| `add_responsibilities` | `experience_index`, `responsibilities[]` | updated count | Drops exact duplicates |
| `set_work_type` | `experience_index`, `work_type` | ok | For corrections |
| `mark_kind_asked` | `kind` | ok | Records that the fixed question for a kind of work was asked |
| `log_depth_question` | `experience_index` | depth count for that experience | Counts towards `questions_per_experience` |
| `mark_experience_done` | `experience_index` | ok | Writes the `skills_give: marker` entry to the turn log |
| `get_coverage` | none | `{questions_left, kinds_not_asked, experiences_needing_depth, spec_met, missing[]}` | The agent's view of what the spec still needs |
| `end_conversation` | `reason` | `{allowed, missing[]}` | Refused while `SpecMetChecker` fails, unless the budget is used up or the jobseeker asked to stop |

Option to decide in planning: let the harness log `mark_kind_asked` and `log_depth_question` automatically by classifying the agent's reply, so the agent cannot forget to call them (Q3).

## 6. Hard limits enforced in code

These are the only rules code guarantees:

1. **Budget**: when `question_budget` is used up, the harness sends the closing line and ends the session, whatever the agent proposes.
2. **One question per message**: if the reply has more than one question mark, keep the first question only (as `one_question_per_message: yes` already describes).
3. **No repeated question**: if the reply repeats an earlier question, replace it with the spec's fallback (`typical_day`, then `other_work`).
4. **End gate**: the conversation ends only through `end_conversation` returning `allowed: true`, or through rule 1.
5. **Round cap**: at most N tool rounds per turn (start with 4). On the cap, send the fallback question and log the event.
6. **Deadline nudge**: when `questions_left <= kinds_of_work.deadline` and a kind is still not asked, the harness tells the agent (as a system note) to ask that kind's fixed question next. If the agent does not, the harness asks it.

## 7. Knowing the spec is met

`SpecMetChecker` returns `met` plus the list of what is missing. For the sample spec:

- every kind in `kinds_of_work.kinds` has been asked about (and `other_of_kind` once per kind, for `by work type`);
- every experience has `questions_per_experience` depth questions logged;
- a skills marker exists for each finished experience.

Each setting maps to a named predicate. A setting without a predicate fails spec loading, so schema changes surface at load time and not in a live conversation. The agent's own view (`done`, or a call to `end_conversation`) is a request; the checker decides.

Session outcome stored with the conversation: `met`, `budget_exhausted`, `user_stopped`, or `error`.

## 8. Off-track recovery

- **Detours and questions** ("what is this for?"): the agent answers briefly and returns to the open item from `get_coverage`. The prompt tells it to call `get_coverage` after any off-topic turn.
- **Work of a later kind mentioned early**: the agent records it with `record_experience` straight away; depth questions wait for that kind.
- **Short or empty answers**: after two turns that add nothing, the agent uses the spec's fixed depth fallbacks (`fixed_questions.depth`).
- **Wants to stop**: the agent calls `end_conversation(reason="user_stopped")`; the gate allows it.
- **Unsafe or distressing content**: routed to the existing Compass handling (to confirm, Q5).

## 9. Stack fit and reuse

### LLM configurability

Finding from the codebase: `common_libs/llm` has no general function-calling loop today.

- `generative_models.py` (Gemini) passes `tools` only for grounding (`google_search`).
- `anthropic_llm.py` uses tool use only to force structured output (`structured_output` tool).
- `local_llm.py` (Ollama): no tool support found.

Two ways to close the gap (decision Q2):

| | **B1. Native tool calling** | **B2. Tools emulated through structured output** |
|---|---|---|
| How | Add a `chat_with_tools()` method per provider (Gemini function declarations, Anthropic `tools`, Ollama tools where the model supports them) | Each LLM call returns JSON: `{tool_calls: [{name, args}], message}`. The harness runs the calls and loops. Uses the existing `LLMCaller` and response schemas |
| Pros | Standard pattern; models are trained for it | Works on every provider today; reuses retry, JSON repair and tracing in `LLMCaller` |
| Cons | Three provider implementations; Ollama support varies by model | Less natural for the model; schema needs care |

Suggested start: B2 for the first milestone, B1 later if quality or latency need it.

`model_settings` in the spec (`gemini_3_temperature`, `claude_effort`) map onto the existing model config and tiers.

### Frameworks

No framework needed for the first milestone. Google ADK or the Claude Agent SDK could replace `ToolLoop` later; both would sit beside `AgentDirector` and need their state mapped to ours.

### Reuse from current Compass

| Reuse | From |
|---|---|
| LLM calls, retries, JSON repair, tracing | `app/agent/llm_caller.py`, `common_libs/llm`, `common_libs/observability` |
| Model and provider config, tiers | `common_libs/llm/models_utils.py` |
| Agent interface and routing hook | `app/agent/agent.py`, `app/agent/agent_director/` |
| Work-type enum and experience entities | `app/agent/experience/` |
| Work-type rules and extraction prompts (as prompt material) | `app/agent/collect_experiences_agent/` |
| Conversation persistence | `app/conversation_memory/`, `app/conversations/` |
| Evaluation harness, simulated users, metrics | `backend/evaluation_tests/` |

Not reused: the conversation logic of `CollectExperiencesAgent` and `ExploreExperiencesAgentDirector`; the agent replaces it for Compass Lite.

## 10. Evaluation: did the conversation follow its spec?

1. **Turn log** per turn: agent reply, tool calls with arguments and results, guard interventions, state after the turn.
2. **Rule checks in code** on the log, one pass/fail per rule:
   - kinds asked in the configured order and before the deadline;
   - fixed questions word for word;
   - one question per message;
   - no repeated questions;
   - depth questions per experience;
   - budget kept;
   - ended through the gate.
3. **LLM judge** for the wording rules in the body: no suggested tasks; no dates, companies or pay; plain words; names the experience. It also checks the ledger against the transcript (nothing invented, work types correct).
4. **Simulated jobseekers** built on `backend/evaluation_tests`: market seller, carer with no paid work, person who goes off topic, one-word answers. Run each spec on each configured model.
5. **Guard rate** as a health metric: how often code had to step in (question trimmed, repeat replaced, deadline forced, round cap hit). A rising rate means the prompt or model needs work.

Report per spec and model: rule pass rates, guard rate, experiences and responsibilities found, turns, latency and tokens per turn.

## 11. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Agent forgets to call logging tools | Wrong coverage, bad end decision | Auto-logging by the harness (Q3); rule checks catch it |
| Latency on low-end phones and slow networks | Poor experience | Round cap; fast tier; measure p50 and p95 from milestone 1 |
| Spec body written for Option A | Agent confused about who decides | Rewrite body for B (Q1); lint step |
| Model differences | Unfair or unstable results | Per-model reports; pin model versions on the bench |
| Prompt injection from jobseeker text | Agent skips rules | Hard limits in code; judge flags |
| PII in tool arguments and logs | Data protection | Apply `sensitive-data-protection.md` rules to the turn log |

## 12. Open questions for planning

- **Q1.** Who rewrites the spec body for an agent that owns the order, and does the schema need new keys for it?
- **Q2.** B1 (native tool calling) or B2 (emulated through structured output) for the first milestone?
- **Q3.** Should the harness log kind and depth questions automatically, or rely on the agent's tool calls?
- **Q4.** Which models are in scope for the first evaluation run?
- **Q5.** How does Compass Lite connect to existing safety handling and the QnA agent?
- **Q6.** Who owns the spec schema and its versions while it changes?

## 13. Proposed milestones and tickets

1. **Spec loading**: `SpecLoader` with a versioned schema, `PromptRenderer`, lint step; tests on `sample_spec_file`.
2. **State and tools**: `SessionState`, `ToolExecutor` with all tools, `SpecMetChecker`; unit tests without an LLM.
3. **Tool loop and guards**: `ToolLoop` (B2 first), `OutputGuards`, turn log; runs a full conversation in a CLI against Gemini.
4. **Compass integration**: wire into `AgentDirector` behind a flag; persistence; skills marker in the turn log.
5. **Evaluation**: rule checks, LLM judge, four simulated personas, per-model report.
6. **Provider coverage**: run on Anthropic and Ollama; decide on B1.

Definition of done for the build: a conversation from `grid_s3_b_d3` runs end to end in Compass behind a flag. It ends only through the gate or the budget, and the evaluation report shows rule pass rates per model.
