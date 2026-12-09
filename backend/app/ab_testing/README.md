# A/B testing

Runs A/B tests defined in config. Backend code asks which arm of an A/B test a user gets, and the
[GrowthBook Python SDK](https://docs.growthbook.io/lib/python) assigns one by the configured shares. GrowthBook runs
fully in process: there is no GrowthBook server, account or network call. Assigned users keep their arm, stored in the
`ab_test_sticky_buckets` collection of the application database.

A/B testing is part of the backend, not an optional feature: the code of each arm lives in the backend (and frontend),
so it calls this module directly. With no A/B tests configured, every call gives the fallback arm.

## How it works

```mermaid
flowchart LR
  subgraph Startup
    ENV[BACKEND_AB_TESTS JSON] -->|parse_ab_tests_config| C{valid?}
    C -->|no| X[the backend does not start]
    C -->|yes| T{any A/B tests?}
    T -->|yes: start_ab_testing| GB[GrowthBookABTestingService<br/>one GrowthBook experiment per A/B test]
    T -->|no| NOOP[NoOpABTestingService<br/>always the fallback, GrowthBook not loaded]
  end
  subgraph Request
    Caller[backend code, or GET /ab-tests/assignments] -->|get_arm key, attributes, fallback| S[get_ab_testing_service]
    S --> GB
    S --> NOOP
    GB -->|1. read stored arm| M[(Mongo<br/>ab_test_sticky_buckets)]
    GB -->|2. else: targeting, hash, shares| A[Assignment]
    GB -.->|3. store a new arm, in the background| M
    NOOP --> A
    A --> Caller
  end
```

1. A user who already has an arm keeps it, even if the shares or targeting changed since.
2. Otherwise, a user who does not match the targeting gets the default arm, outside the A/B test, and nothing is
   stored. A user who matches gets an arm picked from their hashed user (or session) id by the shares.
3. A new arm is stored after the request, so the user keeps it on every backend instance and after redeploys.

`Assignment.in_ab_test` is false whenever the user got the default arm without taking part (A/B test off, unknown,
not targeting them, or assignment failed). Leave those users out of the A/B test's analysis.

| File                       | Contents                                                                                     |
|----------------------------|----------------------------------------------------------------------------------------------|
| `types.py`                 | Types callers use (`ABTestAttributes`, `Assignment`) and types shared between files          |
| `config.py`                | `parse_ab_tests_config`, `ABTestConfig`, `Targeting`: the validated config                   |
| `service.py`               | `IABTestingService`, the no-op, and the accessor. The only file callers import; no GrowthBook |
| `growthbook_service.py`    | The GrowthBook implementation, and every conversion to GrowthBook's shapes                   |
| `sticky_bucket_service.py` | Stores assigned arms in Mongo                                                                |
| `lifecycle.py`             | `start_ab_testing` and `stop_ab_testing`, called on backend startup and shutdown             |
| `routes.py`                | `GET /ab-tests/assignments`: the user's arms, for the frontend                                |

## Using it in code

```python
from app.ab_testing.service import get_ab_testing_service
from app.ab_testing.types import ABTestAttributes

assignment = await get_ab_testing_service().get_arm(
    "compass_experience",
    ABTestAttributes(user_id=user_id, session_id=session_id, signed_up_at=user_preferences.accepted_tc),
    fallback_arm="CLASSIC")
if assignment.arm == "grid_s3_b_d3":
    ...
```

`get_arm` never raises.

## Using it in the frontend

The frontend never assigns arms; it asks the backend, so both always render the same one.

```tsx
import { useABTestArm } from "src/abTesting/useABTestArm";

const { arm, isLoading } = useABTestArm("compass_experience", "CLASSIC");
```

The hook calls `GET /ab-tests/assignments?session_id=<active session>`, once per session, which returns the user's arm
in every configured A/B test:

```json
{"compass_experience": {"arm": "grid_s3_b_d3", "in_ab_test": true}}
```

`session_id` is optional: without it, session-based A/B tests give their default arm. A session the user does not own
is a 403. With no A/B tests configured, the response is `{}`, and the hook gives the fallback, as it does on any
error. `fallback_arm` is only used when the A/B test is not configured; when it is, its `default_arm` is used.

## Configuration

Set `BACKEND_AB_TESTS` to a JSON object of A/B test key to its config. Unset or empty, there are no A/B tests.

```json
{
  "compass_experience": {
    "enabled": true,
    "unit": "user",
    "default_arm": "CLASSIC",
    "arms": {
      "CLASSIC": 0.5,
      "grid_s3_b_d3": 0.25,
      "grid_s3_b_d6": 0.25
    },
    "bucket_version": 0,
    "targeting": {
      "signed_up_after": "2027-01-15T00:00:00Z"
    }
  }
}
```

| Field            | Required | Meaning                                                                                                       |
|------------------|----------|---------------------------------------------------------------------------------------------------------------|
| `enabled`        | no       | `false` gives everyone the default arm. Default `true`.                                                       |
| `unit`           | no       | `user`: the same arm in every conversation. `session`: an arm per conversation session. Default `user`.       |
| `default_arm`    | yes      | What users get when the A/B test is off, does not target them, or assignment fails. One of `arms`.            |
| `arms`           | yes      | Arm key to its share of users, at least two. Shares add up to 1.                                              |
| `bucket_version` | no       | Raise it to assign everyone again. Default `0`.                                                               |
| `targeting`      | no       | `signed_up_after`: only users who signed up at or after this time take part. Needs a timezone.                |

An invalid config stops the backend from starting, with the error in the log, rather than running a wrong split.

## Runbook

| To                                       | Do                                                                                        |
|------------------------------------------|-------------------------------------------------------------------------------------------|
| Start an A/B test                        | Add it to `BACKEND_AB_TESTS`, and redeploy                                                |
| Change the shares                        | Edit `arms`. Only new users get the new shares; assigned users keep their arm             |
| Limit it to new users                    | Set `targeting.signed_up_after` to the start time. Users assigned before keep their arm   |
| Pause it for new users                   | Give `default_arm` a share of 1. Assigned users keep their arm                            |
| Stop it for everyone                     | Set `enabled` to `false`: everyone gets the default arm                                   |
| Assign everyone again (e.g. a new round) | Raise `bucket_version`                                                                    |
| Turn off all A/B tests                   | Unset `BACKEND_AB_TESTS`                                                                  |

Hashing balances the shares over many users only: with a handful of users, the split can be far from the shares.
