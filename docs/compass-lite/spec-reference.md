# Compass Lite flow spec: reference

Status: draft, schema version 1, December 7, 2026. For spec authors, developers, and the AI agents that read or write specs.
Machine-readable form: [spec.schema.json](spec.schema.json) (JSON Schema 2020-12). Example: [example_spec_file.md](example_spec_file.md). Design: [architecture.md](architecture.md), sections 4 to 6.

## Conventions

The schema follows a few rules, so a person or a model can read and write a spec without guessing:

- **Keys and enum values are snake_case** (`by_work_type`, `ask_kind`, `at_the_end`). Values never contain spaces.
- **Booleans are `true` and `false`.** "No value" is `null`.
- **One thing, one place.** Everything about a kind of work (its ID, work types, name and question) sits in one entry under `kinds_of_work.kinds`. `messages` holds only texts that belong to no single kind.
- **Texts the jobseeker reads are maps from locale to text** (below). Settings and the body are in English.
- **Unknown keys fail loading.** A misspelled key is an error, never a silent default.
- **The body reads settings through placeholders** such as `{{ conversation.question_budget }}`. The body never repeats a number in words, so the body and the settings cannot disagree.

## Where flows live

Each conversation flow has its own folder. The folder name is the flow ID.

```
backend/app/conversation_flows/
├── README.md              how to add a flow; the list of flows and what each tests
├── classic/
│   └── README.md          the current Compass engine (CollectExperiencesAgent + ExploreExperiencesAgentDirector); no spec
├── lite_1/
│   ├── spec.md            settings + body (this reference)
│   ├── personas.yaml      optional: extra simulated jobseekers for this flow's evaluation
│   └── CHANGELOG.md       what changed between versions of the flow, and why
└── lite_2/
    └── spec.md
```

- **`classic` is reserved** for the current engine. It has no spec.
- **Spec flows are named `lite_<n>`** or `lite_<name>`, in lower case. The spec's `id` must equal its folder name.
- **A flow that has run with jobseekers keeps its behavior.** A change in behavior gets a new folder (`lite_3`). Experiments and analytics compare flows by ID, so one ID must always mean one behavior. Wording and translation fixes can stay in the folder and go in its `CHANGELOG.md`. Every conversation stores the spec's hash, so any edit stays visible.
- The folder is packaged with the backend image. Deployments choose which flows are on through configuration (architecture.md, section 7).

## The spec file

`spec.md` has two parts:

1. **Settings**: YAML between two `---` lines.
2. **Body**: the agent's instructions, in markdown and in English. The agent replies in the conversation's language.

Loading:

- **Errors stop loading:** an unknown key, a missing translation, a custom order without a flow, a step that has no meaning for its unit, an unknown placeholder, or an `id` that does not match the folder. In a deployment this happens at startup; in the repository, in CI.
- **Warnings do not stop loading:** a block the flow never reads (`collect` without a `collect` step), or a number written out in the body that differs from a setting.

## Texts per locale

Every text the jobseeker reads is a map from locale to text. The locale codes are those of `backend/app/i18n` (`Locale` enum): `en-US`, `en-GB`, `es-AR`, `es-ES`, `sw-KE`, `pt-MZ`.

```yaml
default_locale: en-US
locales: [en-US, sw-KE]
messages:
  closing_line:
    en-US: "Thank you. That is all I need to know about your work for now."
    sw-KE: "..."
```

- `locales` lists the locales the flow has texts for. Every text must have every listed locale, or loading fails.
- **At run time** the harness reads the jobseeker's locale from `user_language_ctx_var`, as `I18nManager` does. If the flow has no text for it, the harness uses another locale of the same language (`en-GB` → `en-US`), then `default_locale`. Every fallback is logged.
- **At startup** the harness compares each enabled flow's `locales` with the deployment's `BACKEND_LANGUAGE_CONFIG`. A deployment locale the flow does not cover gives a warning.
- The agent writes its own questions (depth, clarify) in the conversation's language. The evaluation checks the language (architecture.md, section 8).

## Settings

### Identity and languages

| Key | Type | Default | Meaning |
|---|---|---|---|
| `schema_version` | `1` | required | Format of the file |
| `id` | `lite_...` | required | Must equal the folder name |
| `title` | text | required | Name in reports and dashboards |
| `description` | text | `""` | One to three sentences: what this flow tests |
| `default_locale` | locale code | required | Last fallback for texts; must be in `locales` |
| `locales` | list of locale codes | required | Locales every text must have |

### `agent`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `model` | `default` \| `reasoning` \| `deep_reasoning` \| `provider:model` | `default` | Tier from the deployment config, or an explicit model for local runs |
| `model_settings.gemini_temperature` | number, 0 to 2 | `1.0` | Gemini models |
| `model_settings.claude_effort` | `low` \| `medium` \| `high` | `medium` | Claude models |
| `max_model_requests_per_turn` | 1 to 20 | `5` | Guard: Per-turn limits |
| `max_tool_calls_per_turn` | 0 to 40 | `8` | Guard: Per-turn limits |

### `conversation`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `question_budget` | 1 to 200 | required | Questions after the opener, at most. Then the closing line (guard: Budget) |
| `one_question_per_message` | boolean | `true` | Guard: One question |
| `order` | `breadth_first` \| `by_work_type` \| `one_experience_at_a_time` \| `custom` | required | A preset, or `custom` with `flow` |
| `flow.unit` | `conversation` \| `kind_of_work` \| `experience` | required with `custom` | What one round is about |
| `flow.steps` | list of `ask_kind`, `ask_other_of_kind`, `collect`, `ask_other_work`, `depth`; each once | required with `custom` | The round's goals, in order |
| `flow.enforcement` | `advise` \| `require` | `advise` | `advise`: the agent is told the current step. `require`: an off-step reply is sent back once |

What the presets mean:

| `order` | `unit` | `steps` |
|---|---|---|
| `breadth_first` | `conversation` | `collect`, `ask_kind`, `depth` |
| `by_work_type` | `kind_of_work` | `ask_kind`, `ask_other_of_kind`, `depth` |
| `one_experience_at_a_time` | `experience` | `collect`, `depth`, `ask_other_work` |

Example of a custom order: collect one experience, explore it, then collect the next.

```yaml
conversation:
  question_budget: 30
  order: custom
  flow:
    unit: experience
    steps: [collect, depth, ask_other_work]
```

Rejected: `ask_kind` or `ask_other_of_kind` with unit `experience`; a step listed twice; `flow` with an order other than `custom`.

### `kinds_of_work`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `deadline` | integer, below the budget | `2` | Every kind asked by the time this many questions remain (guard: Deadline) |
| `always_ask_unpaid_question` | boolean | `true` | Ask the unpaid kind's question even if the agent already asked about unpaid work |
| `kinds` | list, in the order asked | required | One entry per kind. With unit `kind_of_work`, these are the rounds |
| `kinds[].id` | `paid_for_someone_else` \| `own_account` \| `unpaid` \| `paid` \| `unpaid_trainee` | required | Each ID once |
| `kinds[].work_types` | list of `FORMAL_SECTOR_WAGED_EMPLOYMENT`, `FORMAL_SECTOR_UNPAID_TRAINEE_WORK`, `SELF_EMPLOYMENT`, `UNSEEN_UNPAID` | required | Recorded work types that count as this kind |
| `kinds[].name` | text per locale | required | Fills `{kind}` in `messages.other_of_kind` |
| `kinds[].question` | text per locale | required | Sent word for word at step `ask_kind` (guard: Fixed wording) |

```yaml
kinds_of_work:
  deadline: 2
  always_ask_unpaid_question: true
  kinds:
    - id: own_account
      work_types: [SELF_EMPLOYMENT]
      name:
        en-US: "work on your own to earn money"
      question:
        en-US: "What have you done on your own to earn money, such as selling, a service, or running a small business?"
```

`SELF_EMPLOYMENT` is a new work type (architecture decision D7).

### `collect` and `depth`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `collect.questions` | integer | `8` | Questions for a `collect` step, at most |
| `collect.tasks_per_experience` | integer | `4` | Tasks that make an experience "enough" |
| `collect.ends_early_when` | list of `every_experience_has_enough_tasks`, `every_experience_has_had_a_question`, `every_kind_asked`, `agent_says_done` | `[]` | The step ends early when all hold. `[]` means never |
| `depth.questions_per_experience` | integer, 1 or more | `3` | Depth questions per experience, at most |
| `depth.task_target` | integer or `null` | `null` | An experience with this many tasks gets no more depth questions |
| `depth.stop_when_a_question_adds_nothing` | boolean | `false` | An experience is done once a depth question brings no new task |
| `depth.order` | `main_work_first` \| `most_tasks_first` \| `order_found` | `order_found` | Order of experiences within a round |

### `messages` (texts per locale)

| Key | Placeholders | Required | Sent when |
|---|---|---|---|
| `opener` | none | yes | The first message |
| `other_of_kind` | `{kind}` | for a flow with `ask_other_of_kind` | Step `ask_other_of_kind` |
| `other_work` | none | yes | Step `ask_other_work`; second fallback for a repeated question |
| `typical_day` | none | yes | First fallback when the agent gives no usable question |
| `depth_fallbacks` | `{title}` | no | After `guards.empty_answers_before_fallback` empty answers |
| `closing_line` | none | yes | When the elicitation ends |
| `wait_for_skills` | none | yes | When skill linking is still running at hand-over |

### `tools`, `skills`, `guards`, `ending`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `tools.enabled` | list of `search_occupations`, `remove_experience`, `merge_experiences` | `[remove_experience]` | Optional tools. Core tools are always on |
| `tools.experience_fields` | list of `title`, `work_type`, `responsibilities`, `timeline`, `company`, `location` | the first three | Arguments of `record_experience` |
| `skills.linking` | `wait` \| `background` \| `at_the_end` \| `off` | `background` | When taxonomy linking runs. `wait`: when an experience is done, before the next question. `background`: when an experience is done, while the conversation goes on. `at_the_end`: all experiences after the conversation. `off`: local runs only |
| `skills.linker` | `default` \| `llm_pipeline` \| `classifier` | `default` | `default` follows `BACKEND_SKILL_LINKER` |
| `skills.give` | `marker` \| `show` \| `none` | `marker` | `show`: the jobseeker sees an experience's skills, right away with `wait`, or in a later message once ready with `background`. Needs `wait` or `background`. `marker`: a mark in the turn log only |
| `guards.no_repeated_question` | boolean | `true` | Guard: No repeats |
| `guards.deadline_action` | `tell_the_agent` \| `ask_it_ourselves` | `tell_the_agent` | Guard: Deadline |
| `guards.empty_answers_before_fallback` | integer, 1 or more | `2` | Guard: Empty answers |
| `ending.user_can_stop` | boolean | `true` | The end gate accepts `user_stopped` |
| `ending.hand_over` | `next_compass_step` \| `end_session` | `next_compass_step` | Compass moves on, or the session closes (local runs). `next_compass_step` needs linking |

## Writing the body

The body is the agent's instructions. It should:

- tell the agent to record with tools before it replies;
- describe the flow's order in words, with placeholders for numbers;
- tell the agent to call `get_coverage` when unsure and after a detour;
- ask for the reply annotation (`asks`, `kind`, `experience_index`);
- leave fixed texts and the closing line to the harness, which sends them from the spec in the jobseeker's language.
