# Conversation Flow

A deployment chooses how the skills conversation runs. There are three modes, set with two backend variables:

| Mode | `BACKEND_AB_TESTS` | `BACKEND_CONVERSATION_FLOW_ID` |
|---|---|---|
| **1. Current flow for everyone** (default) | not set | not set |
| **2. A conversation flow for everyone**, such as Compass lite | not set | `compass_lite`, or another flow ID |
| **3. A/B test** between the current flow and Compass lite | `compass_experience` enabled | not used |

With neither variable set, nothing changes when you upgrade: everyone gets the current flow.

A conversation keeps the flow it started on. Changing the mode only affects new conversations.

With Docker, set the variables in the `.env` at the root of the repository and run `docker compose up -d`, as explained
in [Applying Changes](applying-changes.md). On Google Cloud, set them in the environment's variables and deploy.

## One Flow for Everyone

```bash
BACKEND_CONVERSATION_FLOW_ID=compass_lite
```

The flow IDs are the file names in
[`backend/app/conversation_flows/specs/flows/`](../../backend/app/conversation_flows/specs/flows). Compass lite asks
about three kinds of work, one at a time, and ends with the Skills Report: no preference questions and no job
recommendations.

## A/B Test

Each new jobseeker is assigned to one of the flows, and gets the same one in all their new conversations. Set the shares
and the start date, with the JSON on one line:

```bash
BACKEND_AB_TESTS={"compass_experience": {"enabled": true, "unit": "user", "default_arm": "CLASSIC", "arms": {"CLASSIC": 0.5, "compass_lite": 0.5}, "bucket_version": 0, "targeting": {"signed_up_after": "2027-01-15T00:00:00Z"}}}
```

- **`arms`**: each arm and its share of the users, adding up to 1. `CLASSIC` is the current flow. Any other arm is a flow
  ID. The backend does not start with an arm that is neither, and the log names it.
- **`targeting.signed_up_after`**: only users who signed up (accepted the terms) at or after this time take part. Everyone
  else gets the current flow and is left out of the comparison. Use the time you turn the test on, or later: a user who
  took part after starting a conversation on the current flow would be counted in an arm they did not see.
- **`bucket_version`**: raise it to assign everyone again.

If a user cannot be assigned, their conversation runs the current flow.

To end the test, set `enabled` to `false`, or remove `compass_experience`. New conversations then use
`BACKEND_CONVERSATION_FLOW_ID`, or the current flow if it is not set. If you set it while the test is on, it still has to
be a valid flow ID, or the backend does not start.

The other settings are described in the [A/B testing README](../../backend/app/ab_testing/README.md#configuration).

## Region Context

Conversation flows, in modes 2 and 3, take their local terms and examples from a region context.
`kenya_en` is the default and the only one available today. For another country, add a file to
[`backend/app/conversation_flows/specs/region_contexts/`](../../backend/app/conversation_flows/specs/region_contexts) and
set its ID:

```bash
BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID=kenya_en
```
