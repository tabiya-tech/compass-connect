# Compass Lite: diagrams

Status: proposal for review, December 8, 2026. No code yet; module names are proposals. Details: [architecture.md](architecture.md).

1. [A message from the API](#1-a-message-from-the-api): what happens when a jobseeker sends a message.
2. [One turn of the agent](#2-one-turn-of-the-agent): the decisions inside `CompassLiteAgent`.
3. [The agent and its tools](#3-the-agent-and-its-tools): components, tools and what each tool touches.
4. [Skill linking modes](#4-skill-linking-modes): when skills are linked, per `skills.linking`.

## 1. A message from the API

The request path stays as it is today up to `LLMAgentDirector`. Only a `lite_*` session takes the new branch.

```mermaid
sequenceDiagram
    autonumber
    actor J as Jobseeker
    participant API as POST /conversations/{session_id}/messages
    participant CS as ConversationService
    participant AD as LLMAgentDirector
    participant CL as CompassLiteAgent
    participant PA as Pydantic AI run
    participant LLM as Model (Gemini, Claude or Ollama)
    participant T as Tools
    participant DB as MongoDB

    J->>API: message
    API->>CS: send(user_id, session_id, message)
    CS->>DB: load application state
    CS->>AD: execute(user_input)
    AD->>AD: flow of this session? (FlowAssigner, fixed per session)
    alt classic, or not in skills elicitation
        AD->>AD: existing agents, unchanged
    else lite_* and skills elicitation
        AD->>CL: execute(user_input)
        CL->>DB: load compass_lite_state
        CL->>CL: load spec (FlowRegistry), check budget
        CL->>PA: run(instructions, compacted history, tools, per-turn limits)
        loop until the model returns a reply, or a limit is hit
            PA->>LLM: request
            LLM-->>PA: tool calls
            PA->>T: call tools (record_experience, get_coverage, ...)
            T-->>PA: results (state changed in memory, side effects queued)
        end
        LLM-->>PA: AgentReply or EndRequest
        PA-->>CL: output
        CL->>CL: output guards and end gate
        CL->>DB: save once: state, turn log, Compass-compatible experiences
        CL-)T: start queued jobs (background skill linking)
        CL-->>AD: AgentOutput (finished=true when the elicitation ends)
    end
    AD-->>CS: done
    CS->>DB: save application state
    CS-->>API: new messages
    API-->>J: reply
```

## 2. One turn of the agent

What `CompassLiteAgent` decides on each message. Grey boxes are code; the agent acts only inside the Pydantic AI run.

```mermaid
flowchart TD
    A["Message arrives"] --> B["Load spec and session state"]
    B --> H{"Hand-over pending?"}
    H -->|yes| L{"Skill linking done?"}
    L -->|yes| Z1["Send closing line and finish"]
    L -->|not yet| W["Send wait message, finish next turn"]
    H -->|no| C{"Question budget used up?"}
    C -->|yes| HO["Start hand-over"]
    C -->|no| D["FlowCursor finds the current round and step"]
    D --> E["Pydantic AI run, the agent calls tools then replies"]
    E --> F{"Output type"}
    F -->|EndRequest| G{"SpecMetChecker, is the spec met?"}
    G -->|no, list what is missing| E
    G -->|yes| HO
    F -->|AgentReply| I{"Per-turn limit hit?"}
    I -->|yes| FB["Fallback question"]
    I -->|no| K["Output guards, one question, no repeats, fixed wording, deadline, empty answers"]
    K --> R{"Enforcement is require and the reply is off step?"}
    R -->|yes, first time| E
    R -->|no| S["Save the turn once"]
    FB --> S
    HO --> L
    S --> Q["Start queued jobs"]
    Q --> Y["Send reply"]

    classDef code fill:#eeeeee,stroke:#888888
    class B,C,D,G,I,K,R,S,Q,FB,HO,H,L code
```

## 3. The agent and its tools

The controller is one Pydantic AI agent. The spec gives it its instructions and decides which optional tools it has. Tools change the session in memory and queue side effects; the store saves once per turn.

```mermaid
flowchart LR
    subgraph SPEC["Flow spec, conversation_flows/lite_n/spec.md"]
        SP["Settings and instructions"]
    end

    subgraph HARNESS["CompassLiteAgent harness, code"]
        REG["FlowRegistry"]
        ASG["FlowAssigner"]
        CUR["FlowCursor"]
        CHK["SpecMetChecker"]
        GRD["OutputGuards"]
        LOC["MessageLocalizer"]
        UOW["Turn unit of work, session in memory and outbox"]
    end

    subgraph CONTROLLER["Controller agent, Pydantic AI"]
        AG["Agent"]
        OUT["Output, AgentReply or EndRequest"]
    end

    subgraph TOOLS["Tools"]
        T1["record_experience"]
        T2["add_responsibilities"]
        T3["set_work_type"]
        T4["mark_experience_done"]
        T5["get_coverage"]
        T6["remove_experience, merge_experiences, optional"]
        T7["search_occupations, optional"]
        T8["end_elicitation"]
    end

    subgraph EXTERNAL["Side effects and services"]
        DB[("MongoDB, compass_lite_state, compass_lite_turns, compass_lite_linking_jobs")]
        PRJ["CompatibilityProjector to explore_experiences_director_state"]
        SL["SkillLinking, existing ISkillLinker"]
        VS[("Taxonomy vector search")]
        LLM["Models, Gemini on Vertex, Claude, Ollama"]
        LF["Langfuse traces"]
    end

    SP --> REG
    REG --> ASG
    REG --> AG
    AG --> LLM
    LLM --> AG
    AG --> T1
    AG --> T2
    AG --> T3
    AG --> T4
    AG --> T5
    AG --> T6
    AG --> T7
    AG --> T8
    T1 --> UOW
    T2 --> UOW
    T3 --> UOW
    T6 --> UOW
    T4 -->|queue linking job| UOW
    T5 -->|reads| CUR
    T5 -->|reads| CHK
    T8 -->|end gate| CHK
    T7 --> VS
    AG --> OUT
    OUT --> GRD
    GRD --> LOC
    UOW -->|save once per turn| DB
    UOW --> PRJ
    UOW -->|start jobs after save| SL
    SL --> VS
    SL --> LLM
    AG -.->|OpenTelemetry| LF
```

| Tool | Reads or writes | Side effect |
|---|---|---|
| `record_experience` | Session ledger | Saved at the end of the turn |
| `add_responsibilities` | Session ledger | Saved at the end of the turn |
| `set_work_type` | Session ledger | Saved at the end of the turn |
| `mark_experience_done` | Session ledger | Skill linking, per `skills.linking` |
| `get_coverage` | `FlowCursor`, `SpecMetChecker` | None |
| `remove_experience`, `merge_experiences` | Session ledger | Saved at the end of the turn |
| `search_occupations` | Taxonomy vector search | None (read only) |
| `end_elicitation` | `SpecMetChecker` | Sets the outcome, or is refused with what is missing |

## 4. Skill linking modes

`mark_experience_done` never names skills. It hands the experience to the existing skill linker; the spec decides when that runs.

```mermaid
flowchart TD
    M[mark_experience_done] --> X{skills.linking}
    X -- wait --> W1[Link now, inside the turn] --> W2[Next question after linking]
    X -- background --> B1[Record a job in compass_lite_linking_jobs] --> B2[Run after the turn is saved] --> B3[Conversation goes on]
    X -- at_the_end --> E1[Nothing now] --> E2[Link every experience at hand-over]
    X -- off --> O1["No linking (local runs only)"]

    B3 --> H{Hand-over}
    E2 --> H
    W2 --> H
    H -- "all linked" --> C([Closing line, finished=true])
    H -- "not done in time" --> WM([Wait message, finish next turn])
    H -- "failed or stale" --> R[Rerun the job] --> H
```
