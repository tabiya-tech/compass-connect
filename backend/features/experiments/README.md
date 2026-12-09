# Experiments

Runs A/B experiments defined in config. Backend code asks which variant of an experiment a user gets, and the
[GrowthBook Python SDK](https://docs.growthbook.io/lib/python) assigns one by the configured shares. GrowthBook runs
fully in process: there is no GrowthBook server, account or network call. Assigned users keep their variant, stored in
the `experiment_sticky_buckets` collection of the application database.

## How it works

```mermaid
flowchart LR
  subgraph Startup
    BF[BACKEND_FEATURES JSON] --> L[features/loader.py]
    L --> F[ExperimentsFeature.init]
    F -->|ExperimentsConfig.model_validate| C{valid?}
    C -->|yes| GB[GrowthBookExperimentService<br/>one Experiment per config]
    C -->|no: failed_to_init| NOOP[NoOpExperimentService<br/>always the fallback]
  end
  subgraph Request
    Caller[backend code] -->|get_variant key, attributes, fallback| S[get_experiment_service]
    S --> GB
    S --> NOOP
    GB -->|1. read stored variant| M[(Mongo<br/>experiment_sticky_buckets)]
    GB -->|2. else: targeting, hash, shares| A[Assignment]
    GB -.->|3. store a new variant, in the background| M
    NOOP --> A
    A --> Caller
  end
```

1. A user who already has a variant keeps it, even if the shares or targeting changed since.
2. Otherwise, a user who does not match the targeting gets the default variant, outside the experiment, and nothing is
   stored. A user who matches gets a variant picked from their hashed user (or session) id by the shares.
3. A new variant is stored after the request, so the user keeps it on every backend instance and after redeploys.

`Assignment.in_experiment` is false whenever the user got the default without taking part (experiment off, unknown,
not targeting them, or assignment failed). Leave those users out of the experiment's analysis.

| File                       | Contents                                                                                     |
|----------------------------|----------------------------------------------------------------------------------------------|
| `types.py`                 | Types callers use (`ExperimentAttributes`, `Assignment`) and types shared between files      |
| `config.py`                | `ExperimentsConfig`, `ExperimentConfig`, `Targeting`: the validated config                   |
| `service.py`               | `IExperimentService`, the no-op, and the accessor. The only file callers import; no GrowthBook |
| `growthbook_service.py`    | The GrowthBook implementation, and every conversion to GrowthBook's shapes                   |
| `routes.py`                | `GET /features/experiments/assignments`: the user's variants, for the frontend               |
| `sticky_bucket_service.py` | Stores assigned variants in Mongo                                                            |
| `feature.py`               | `ExperimentsFeature`: builds the service on startup, closes it on shutdown                   |

When the feature is off, the loader never imports `feature.py`, so GrowthBook is never loaded.

## Using it in code

```python
from features.experiments.service import get_experiment_service
from features.experiments.types import ExperimentAttributes

assignment = await get_experiment_service().get_variant(
    "compass_experience",
    ExperimentAttributes(user_id=user_id, session_id=session_id, signed_up_at=user_preferences.accepted_tc),
    fallback_variant="CLASSIC")
if assignment.variant == "grid_s3_b_d3":
    ...
```

`get_variant` never raises.

## Using it in the frontend

The frontend never assigns variants; it asks the backend, so both always render the same one.

```tsx
import { useExperimentVariant } from "src/features/experiments/useExperimentVariant";

const { variant, isLoading } = useExperimentVariant("compass_experience", "CLASSIC");
```

The hook calls `GET /features/experiments/assignments?session_id=<active session>`, once per session, which returns
the user's variant in every configured experiment:

```json
{"compass_experience": {"variant": "grid_s3_b_d3", "in_experiment": true}}
```

`session_id` is optional: without it, session-based experiments give their default variant. A session the user does
not own is a 403. When the feature is off the endpoint does not exist (404), and the hook gives the fallback, as it
does on any error. `fallback_variant` is only used when the experiment is not configured or the feature is
off; when it is configured, its `default_variant` is used.

## Configuration

Add the feature to the `BACKEND_FEATURES` environment variable (kept per environment in the deployment's env secret).
Its key must be `experiments`: the loader serves the feature's API under `/features/<key>`, and the frontend calls
`/features/experiments/assignments`.

```json
{
  "experiments": {
    "feature_name": "Experiments",
    "enabled": true,
    "class_path": "features.experiments.feature",
    "class_name": "ExperimentsFeature",
    "config": {
      "experiments": {
        "compass_experience": {
          "enabled": true,
          "unit": "user",
          "default_variant": "CLASSIC",
          "variants": {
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
    }
  }
}
```

| Field             | Required | Meaning                                                                                                   |
|-------------------|----------|-----------------------------------------------------------------------------------------------------------|
| `enabled`         | no       | `false` gives everyone the default variant. Default `true`.                                               |
| `unit`            | no       | `user`: the same variant in every conversation. `session`: a variant per conversation session. Default `user`. |
| `default_variant` | yes      | What users get when the experiment is off, does not target them, or assignment fails. One of `variants`. |
| `variants`        | yes      | Variant key to its share of users, at least two. Shares add up to 1.                                      |
| `bucket_version`  | no       | Raise it to assign everyone again. Default `0`.                                                           |
| `targeting`       | no       | `signed_up_after`: only users who signed up at or after this time take part. Needs a timezone.            |

An invalid config is logged and the feature is reported as `failed_to_init` on the features health endpoint. The
backend still starts, and everyone gets the fallback variant.

## Runbook

| To                                       | Do                                                                                        |
|------------------------------------------|-------------------------------------------------------------------------------------------|
| Start an experiment                      | Add it under `config.experiments`, and redeploy                                           |
| Change the shares                        | Edit `variants`. Only new users get the new shares; assigned users keep their variant     |
| Limit it to new users                    | Set `targeting.signed_up_after` to the start time. Users assigned before keep their variant |
| Pause it for new users                   | Give `default_variant` a share of 1. Assigned users keep their variant                    |
| Stop it for everyone                     | Set `enabled` to `false`: everyone gets the default variant                               |
| Assign everyone again (e.g. a new round) | Raise `bucket_version`                                                                    |
| Turn off all experiments                 | Set the feature's `enabled` to `false`                                                    |

Hashing balances the shares over many users only: with a handful of users, the split can be far from the shares.
