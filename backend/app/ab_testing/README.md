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
| `request_context.py`       | `bind_ab_tests`: tags the request's traces, errors and metric events with the user's arms    |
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

## Splitting the data by arm

The routes that open a trace (conversation turns, Career Explorer, Career Readiness, CV uploads, chat bot turns) call
`bind_ab_tests` once, after they know the user. It binds the arms of the A/B tests the user takes part in to the request,
so everything the request produces can be split by arm:

| Data           | Gets                                                       |
|----------------|------------------------------------------------------------|
| Langfuse trace | an `ab_test:<key>:<arm>` tag per A/B test, and `ab_tests` metadata |
| Sentry event   | an `ab_test.<key>` tag with the arm                        |
| Metric event   | an `ab_tests` field: A/B test key to arm                   |

A user outside an A/B test gets no tag for it. Career Explorer, Career Readiness and CV uploads have no conversation
session, so only user-based A/B tests are tagged there. A failure to bind is logged, and the request carries on untagged.

### First exposure

Each time a user is assigned an arm of an A/B test they take part in, GrowthBook reports an exposure, and an
`AB_TEST_EXPOSURE` metric event is recorded with the A/B test key, arm, bucket version, unit, anonymized user id (and
session id, for session-based A/B tests) and time. The metrics DB keeps only the first one per user (or session) per A/B
test and bucket version: GrowthBook skips repeats only within one backend instance, so the repository upserts with
`$setOnInsert`, and a unique index rejects a duplicate two instances insert at once. Its `timestamp` is when the user
first reached the A/B test, in that arm.

Users outside an A/B test get no exposure. A failure to record one is logged, and does not fail the request.

### Comparing arms in analytics

The analytics API (`app/analytics/ab_tests`, api-key auth, for compass-analytics) reads the exposures:

- `GET /analytics/ab-tests?institution_ids=` lists the A/B tests users were exposed to, with the users exposed to each
  arm, in each A/B test's latest bucket version.
- `GET /analytics/modules/build-your-profile` takes `ab_test_key` and `arm` (both, or neither). It then counts only the
  users exposed to the arm, and only their events from their first exposure on; in a session-based A/B test, the events
  of the sessions in the arm. Shares are of the users exposed to the arm.
- `GET /analytics/modules/job-readiness`, `/modules/jobs` and `/modules/career-explorer` take the same filter, but only
  for user-based A/B tests: these modules have no conversation session, so a session-based A/B test is a 400. They count
  the conversations the arm's users started from their first exposure on, and their job and sector engagement updated
  since. Those metric events keep only a user's latest matching, listing view or sector inquiry, so a user active both
  before and after their exposure counts.

Other analytics endpoints can take the same filter with `get_ab_test_arm_filter` and
`ABTestExposureRepository.get_exposed_audience`. Its aggregation stages keep only the metric events after the exposure;
for data outside `metric_events`, `ExposedAudience.is_after_exposure` checks a user id and time, and
`require_user_based` rejects a session-based A/B test.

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

A/B test keys are letters, digits and underscores, at most 24 characters (Sentry tag keys, `ab_test.<key>`, are at
most 32).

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
| Change `unit`                            | Raise `bucket_version` too, so user and session exposures are not counted together        |
| Turn off all A/B tests                   | Unset `BACKEND_AB_TESTS`                                                                  |

Hashing balances the shares over many users only: with a handful of users, the split can be far from the shares.
