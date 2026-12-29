# Compass Connect Backend

FastAPI application serving the Compass Connect career guidance API with AI-powered conversational agents.

## Prerequisites

- [Python 3.14](https://www.python.org/downloads/) (CI and the Docker image use 3.14.10)
- [Poetry 2.x](https://python-poetry.org/docs/#installation): install it system-wide
  (e.g. `pipx install poetry==2.5.1`), not inside the project virtual environment.
  CI uses 2.5.1, the version that generates `poetry.lock`.
- [Google Cloud SDK (gcloud)](https://cloud.google.com/sdk/docs/install)
- MongoDB Atlas instance with ESCO taxonomy data

## Quick Start

### Installation

#### 1. Create and activate the project virtual environment

From the `backend/` directory:

```bash
python3 -m venv venv-backend
source venv-backend/bin/activate
```

#### 2. Install the backend dependencies

With `venv-backend` still activated, run:

```bash
poetry lock
poetry sync
```

Poetry detects the activated virtual environment and installs the dependencies into `venv-backend`, not system-wide.

> Note:
> Before performing any tasks such as building the image, running the code locally or running the tests, activate
> the virtual environment so that the installed dependencies are available:
>
> ```shell
> # activate the virtual environment
> source venv-backend/bin/activate
>  ```
>
> To deactivate the virtual environment, run:
>
> ```shell
> # deactivate the virtual environment
> deactivate
> ```

#### Running the app locally

To run the application locally after installing dependencies to the local virtual environment, run the command:

```shell
poetry run python app/server.py
```

## Running the code locally

The backend is a FastAPI app that serves the Compass Connect API.

When running the code locally, the backend will use the credentials and the project set in the Google Cloud SDK.

Before running the code locally you should configure the Google Cloud SDK to use the credentials of the principal that
has the necessary permissions required by the backend. Additionally, set the project to used with the Google Cloud SDK.

### Roles required for the principal

The principal used to run the backend should have the following roles:

- `roles/aiplatform.user`, needed to use the AI Platform API for embeddings and LLM.
- `roles/dlp.user`, needed to use the DLP API to de-identify the data.

### Authenticate with Google Cloud

There are [multiple ways you can authenticate with Google Cloud](https://cloud.google.com/sdk/gcloud/reference/auth).

Using the [service account credentials, authenticate with Google Cloud](https://cloud.google.com/sdk/gcloud/reference/auth/activate-service-account) is the way
preferred when running in a CI/CD environment and the most convenient method for running pulumi locally.

The best practice is to use [service account impersonation](#option-2-service-account-impersonation) when running the code locally, it can be more complex to
operate as it requires a more complex setup and additionally the user is required to refresh the authentication token occasionally.

Bellow you can find the steps to authenticate.

#### Option 1: Authenticate via service account keys (preferred method)

You can use the service account key file to authenticate with Google Cloud and run the backend.
This is the most convenient way to run the backend locally, but it is less secure than service account impersonation. It
is recommended to use this method for development purposes.

> ATTENTION: The service account key file should be kept secure and not shared with others.
> It should not be committed to the repository.
>

To authenticate with the service account key file, set the `GOOGLE_APPLICATION_CREDENTIALS` environment variable to the
path of the service account key file and run the backend.

#### Option 2: Service Account Impersonation

Initially authenticate with your personal Google Cloud account:

 ```shell
 gcloud auth application-default login
 ```

Then, impersonate the service account that has the necessary roles to manage the infrastructure. To impersonate a
service account, run the following command:

 ```shell
 gcloud config set auth/impersonate_service_account <SERVICE_ACCOUNT_EMAIL>
```

> Note:
> When using service account impersonation, your account should be granted access with
> the `roles/iam.serviceAccountTokenCreator` to that service account. Ask the project owner to grant you that role.
>

##### Set the Google Cloud Project

Set the project to use with the Google Cloud SDK:

```shell
gcloud config set project <PROJECT>
```

##### Launch LangServe locally

Start the LangServe server with the following command:

```shell
python app/server.py
```

> NOTE:
> Langchain will infer the project and the credentials from the Google Cloud SDK.

##### Running the Image Locally

To run the image, you'll need to map your local gcloud configuration to the container and set the `PROJECT_ID`
environment variable.

We also expose port 8080 with the `-p 8080:8080` option.

```shell
docker run -v ~/.config/gcloud/:/root/.config/gcloud/ -e GCLOUD_PROJECT="$(gcloud config get project)" -p 8080:8080 compass-backend
```

### Environment Variables & Configuration

The backend uses the following environment variables:

- `GOOGLE_APPLICATION_CREDENTIALS`: The path to the service account key file.
- `TAXONOMY_MONGODB_URI`: The URI of the MongoDB Atlas instance where the ESCO taxonomy data is stored.
- `TAXONOMY_DATABASE_NAME`: The name of mongo db database where the ESCO taxonomy data with the embeddings is stored.
- `TAXONOMY_MODEL_ID`: The model ID of the ESCO model in the compass-connect taxonomy database.
- `APPLICATION_MONGODB_URI`: The URI of the MongoDB Atlas instance for the application database.
- `APPLICATION_DATABASE_NAME`: The name of mongo db database used by the application to store data.
- `USERDATA_MONGODB_URI`: The URI of the MongoDB instance for the user data database.
- `USERDATA_DATABASE_NAME`: The name of the mongo db database used by the application to store user data.
- `METRICS_MONGODB_URI`: The URI of the MongoDB instance for the metrics database.
- `METRICS_DATABASE_NAME`: The name of the mongo db database used by the application to store metrics data.
- `VERTEX_API_EMBEDDINGS_REGION`: The region of the Vertex API to use for embedding models. Must be a regional location (e.g. `us-central1`) — embedding models such as `text-embedding-005` are not published in the global publisher catalog.
- `VERTEX_API_GEN_AI_REGION`: (optional) The region of the Vertex API to use for generative-AI calls (Gemini etc.). Can be a regional location or `global`. If not set, defaults to `us-central1`.
- `EMBEDDINGS_SERVICE_NAME`: The name of the embeddings service to use. Currently, the only supported service is `GOOGLE-VERTEX-AI`.
- `EMBEDDINGS_MODEL_NAME`: The name of the embeddings model to use. See <https://cloud.google.com/vertex-ai/generative-ai/docs/embeddings/get-text-embeddings#supported-models> for the list of supported models.
- `LOG_CONFIG_FILE`: (Optional) See the [Logging](#logging) section for more information. If not set defaults to `logging.cfg.yaml`.
- `BACKEND_URL`: The URL of the backend. It is used to correctly configure Swagger UI and the CORS policy.
- `FRONTEND_URL`: The URL of the frontend. It is used to set the CORS policy.
- `BACKEND_ENABLE_METRICS`: Set to `True` to enable metrics tracking.
- `BACKEND_ENABLE_SENTRY`: Set to `True` to enable Sentry error tracking. Set to `False`to disable locally or on CI/CD pipeline so that the unit tests can run successfully.
- `BACKEND_SENTRY_DSN`: (optional) The Sentry Data Source Name used to track backend errors.
- `BACKEND_SENTRY_CONFIG`: (optional) A JSON object controlling backend Sentry behavior. Supported fields:
  - `tracesSampleRate` (number): Transaction tracing sample rate (default: 1.0)
  - `enableLogs` (boolean): When true, LoggingIntegration is enabled
  - `logLevel` (string): Capture Python logs at or above this level via LoggingIntegration (`debug|info|warning|error|critical`; default `info`)
  - `eventLevel` (string): Send Python logs at or above this level to Sentry as events (`debug|info|warning|error|critical`; default `error`)
- `TARGET_ENVIRONMENT`: (optional) The target environment where the backend is running. When set to `dev` or `local`, CORS will be set to allow all origins.
- `BACKEND_FEATURES`: (optional) A JSON like dictionary with the features enabled status and configurations specific to each feature.
- `BACKEND_AB_TESTS`: (optional) The A/B tests to run, as JSON: A/B test key to its arms, shares and targeting. Unset, there are none. See [app/ab_testing/README.md](app/ab_testing/README.md).
- `BACKEND_EXPERIENCE_PIPELINE_CONFIG`: (optional) The configuration for the experience pipeline as a JSON like dictionary. See `class ExperiencePipelineConfig`.
- `GLOBAL_DISABLE_REGISTRATION_CODE`: (optional) Set to `True` to bypass registration code validation for authenticated user registration. When enabled, authenticated users can create user preferences without providing an invitation code. Defaults to `False`.
  > **Security Note:** This should only be enabled in controlled environments (testing, demos, or deployments with external access control).  
  > **Coordination:** When enabling this setting, also set the corresponding frontend variable `GLOBAL_DISABLE_REGISTRATION_CODE` to hide the registration code input from users. Mismatched configuration (frontend hides input but backend requires code, or vice versa) will lead to confusing user errors.

  > Note: The `FRONTEND_URL` should be set irrespective of the `TARGET_ENVIRONMENT` value.
- `GLOBAL_ENABLE_CV_UPLOAD`: (optional) Set to `True` to enable CV upload feature.

The backend supports the use of a `.env` file to set the environment variables. Create a `.env` file in the root
directory of the backend project and set the environment variables as follows:

```dotenv
# .env file
GOOGLE_APPLICATION_CREDENTIALS=<PATH_TO_KEY_FILE>
TAXONOMY_MONGODB_URI=<URI_TO_MONGODB>
TAXONOMY_MODEL_ID=<TAXONOMY_MODEL_ID>
TAXONOMY_DATABASE_NAME=<TAXONOMY_DATABASE_NAME>
APPLICATION_MONGODB_URI=<URI_TO_MONGODB>
APPLICATION_DATABASE_NAME=<APPLICATION_DATABASE_NAME>
USERDATA_MONGODB_URI=<URI_TO_MONGODB>
USERDATA_DATABASE_NAME=<USERDATA_DATABASE_NAME>
METRICS_MONGODB_URI=<URI_TO_MONGODB>
METRICS_DATABASE_NAME=<METRICS_DATABASE_NAME>
VERTEX_API_EMBEDDINGS_REGION=<REGIONAL_LOCATION>
VERTEX_API_GEN_AI_REGION=<REGIONAL_LOCATION_OR_GLOBAL>
EMBEDDINGS_SERVICE_NAME=<EMBEDDINGS_SERVICE_NAME>
EMBEDDINGS_MODEL_NAME=<EMBEDDINGS_MODEL_NAME>
LOG_CONFIG_FILE=<YAML_FILE>
BACKEND_URL=<URL>
FRONTEND_URL=<URL>
TARGET_ENVIRONMENT_NAME=<TARGET_ENVIRONMENT_NAME>
TARGET_ENVIRONMENT_TYPE=<TARGET_ENVIRONMENT_TYPE>
BACKEND_ENABLE_METRICS=False|True
BACKEND_ENABLE_SENTRY=False|True
BACKEND_SENTRY_DSN=<BACKEND_SENTRY_DSN>
BACKEND_SENTRY_CONFIG='{"tracesSampleRate": 0.2, "enableLogs": true, "logLevel": "info", "eventLevel": "error"}'
BACKEND_FEATURES=<BACKEND_FEATURES>
BACKEND_EXPERIENCE_PIPELINE_CONFIG=<BACKEND_EXPERIENCE_PIPELINE_CONFIG>
GLOBAL_DISABLE_REGISTRATION_CODE=False

# CV storage and limits (optional; required to persist uploads)
BACKEND_CV_STORAGE_BUCKET=<GCS_BUCKET_NAME>
BACKEND_CV_MAX_UPLOADS_PER_USER=<INTEGER>
BACKEND_CV_RATE_LIMIT_PER_MINUTE=<INTEGER>

# Minimum number of questions to ask about an experience before ending its exploration (optional, default 2)
BACKEND_SKILL_EXPLORER_MIN_QUESTIONS_BEFORE_FINISHING=<INTEGER>

# Conversation flow (optional; unset runs the legacy flow, see "Conversation flows" below)
BACKEND_CONVERSATION_FLOW_ID=<FLOW_ID>
BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID=<REGION_CONTEXT_ID>
```

> ATTENTION: The .env file should be kept secure and not shared with others as it contains sensitive information.
> It should not be committed to the repository.
>

### Logging

The backend uses the Python logging module to log messages.

By default, the backend will load the logger configuration from the [logging.cfg.yaml](app/logging.cfg.yaml) file in the `app/` directory.

Create a `.env` file in the backend root directory with the following variables:

```dotenv
# Google Cloud Authentication
GOOGLE_APPLICATION_CREDENTIALS=<PATH_TO_SERVICE_ACCOUNT_KEY>
VERTEX_API_EMBEDDINGS_REGION=us-central1
VERTEX_API_GEN_AI_REGION=us-central1

# MongoDB Databases
TAXONOMY_MONGODB_URI=<MONGODB_URI>
TAXONOMY_DATABASE_NAME=<DATABASE_NAME>
TAXONOMY_MODEL_ID=<MODEL_ID>
APPLICATION_MONGODB_URI=<MONGODB_URI>
APPLICATION_DATABASE_NAME=<DATABASE_NAME>
USERDATA_MONGODB_URI=<MONGODB_URI>
USERDATA_DATABASE_NAME=<DATABASE_NAME>
METRICS_MONGODB_URI=<MONGODB_URI>
METRICS_DATABASE_NAME=<DATABASE_NAME>

# Embeddings Configuration
EMBEDDINGS_SERVICE_NAME=GOOGLE-VERTEX-AI
EMBEDDINGS_MODEL_NAME=<MODEL_NAME>

# Application URLs
BACKEND_URL=<BACKEND_URL>
FRONTEND_URL=<FRONTEND_URL>

# Environment & Features
TARGET_ENVIRONMENT_NAME=local
TARGET_ENVIRONMENT_TYPE=local
BACKEND_ENABLE_METRICS=False
BACKEND_ENABLE_SENTRY=False
BACKEND_FEATURES={}
BACKEND_EXPERIENCE_PIPELINE_CONFIG={}

# Optional: Logging configuration
LOG_CONFIG_FILE=logging.cfg.yaml
```

### Google Cloud Authentication

Authenticate using a service account key file:

```bash
export GOOGLE_APPLICATION_CREDENTIALS=<PATH_TO_KEY_FILE>
```

Set your Google Cloud project:

```bash
gcloud config set project <PROJECT_ID>
```

Required roles for the service account:

- `roles/aiplatform.user` - AI Platform API access
- `roles/dlp.user` - Data de-identification

### Running Locally

Start the FastAPI server:

```bash
python server.py
```

The API will be available at `http://localhost:8080`. Visit `http://localhost:8080/docs` for interactive API documentation.

## Testing

Run the commands below inside the activated `venv-backend` (see [Installation](#installation)):

```bash
source venv-backend/bin/activate
```

Run unit tests:

```bash
poetry run pytest -v -m "not (smoke_test or evaluation_test)"
```

Run smoke tests:

```bash
poetry run pytest -v -m "smoke_test"
```

Run linters:

```bash
poetry run pylint --recursive=y .
poetry run bandit -c bandit.yaml -r .
```

Run all pre-merge checks:

```bash
./run-before-merge.sh
```

## LLM tracing

Every LLM call the backend makes can be traced to [Langfuse](https://langfuse.com), grouped by
Compass Connect **module** (Build your Profile, Career Readiness, Career Explorer, CV Upload), by the
**sub module** within it (Preference Elicitation, CV Development, ...) and by the **agent** that
produced it. Tracing is **off by default** — a deployment with no Langfuse credentials behaves
exactly as it did before.

### Turning it on

Set the following in `.env` (see `.env.example`):

```bash
BACKEND_ENABLE_TRACING=True
BACKEND_LANGFUSE_HOST=http://localhost:3000
BACKEND_LANGFUSE_PUBLIC_KEY=pk-lf-...
BACKEND_LANGFUSE_SECRET_KEY=sk-lf-...
BACKEND_TRACING_CONFIG={"turnSampleRate": 1.0, "pipelineSampleRate": 1.0, "maskPii": true}
```

### Running Langfuse locally

```bash
git clone https://github.com/langfuse/langfuse.git
cd langfuse && docker compose up -d
```

Then open <http://localhost:3000>, create a project and copy its keys into `.env`.

### Configuration (`BACKEND_TRACING_CONFIG`)

All keys are optional; see `common_libs/observability/config.py` for the authoritative list.

| Key | Default | Meaning |
| --- | --- | --- |
| `turnSampleRate` | `1.0` | Fraction of conversation turns traced. Deterministic per session (per user where there is no session), so a session is never half-traced. |
| `pipelineSampleRate` | `1.0` | Fraction of experience-pipeline runs traced. The pipeline fans out to ~50-60 LLM calls per experience and dominates volume, so set this lower (0.1-0.2) in production. |
| `maskPii` | `true` | Redact e-mail addresses, phone numbers and long digit runs before export. |
| `maxPayloadChars` | `10000` | Truncate each string in a payload to this length. |
| `splitJobMatching` | `false` | Report Preference Elicitation and Recommender Advisor as their own `Job Matching` module instead of as part of Build your Profile. Either way they are reported as their own `sub_module`. |
| `flushAt` / `flushInterval` / `timeout` | `512` / `5.0` / `10` | Exporter batching and its hard HTTP timeout. |

### What is traced

- **Root trace per unit of user-facing work**, tagged `module:<module>` and `sub_module:<sub module>`,
  carrying the user id and the session id so the Langfuse session view groups a whole conversation.
  Both dimensions are human readable, exactly as they read in the UI ("Build your Profile",
  "CV Development"), and are also trace *metadata*, which is what the module and sub module
  breakdowns group on.
- **The session** is the Build your Profile session id where there is one, and a per-user, per-module
  id otherwise — `<user id>-career-explorer`, `<user id>-career-readiness` — so that a user's turns
  in a module are one session and two modules of the same user never collide. Career Readiness
  therefore groups a user's whole journey rather than one content module at a time; the individual
  conversation id stays on the trace as metadata. The session is also the sampling key, so a sampled
  session stays sampled for its whole life; a CV upload, which has no session, is sampled on the user.
- **Sub modules** come from the counseling sub-phase for Build your Profile, from the content
  module for Career Readiness, and from the sector classifier's verdict for Career Explorer
  (see `app/observability/module_types.py`). Career Readiness labels are derived from the module id
  rather than its title, because titles are localised and a Portuguese deployment must not report a
  different sub module from an English one.
- **Career Explorer sub modules** are `Priority Sector`, `Non Priority Sector` and
  `Sector Classifier Failed`. They are set once the classifier has run, part way through the turn,
  with `annotate_trace`. A failed classification still falls back to the non-priority explorer, but
  is reported as its own sub module, tagged `sector_classifier:failed`, and scored
  `sector_classifier_failed`, so the messages the classifier struggles with can be filtered on.
- **The treatment group** (`T1`, `T2`, from `user_preferences.experiments.treatment_group`) is tagged
  `treatment_group:<group>` and carried as trace metadata, for users that are in one. The routes that
  open a trace bind it to the request (`app/observability/treatment_group.py`).
- **The conversation phase** is reported as its name (`INTRO`, `COUNSELING`, `CHECKOUT`, `ENDED`) in
  the observation metadata and the log records, rather than as its enum value.
- **One agent observation per agent execution**, named after the agent type. Applied automatically to
  every `Agent` subclass via `Agent.__init_subclass__`, and explicitly on `CareerReadinessAgent`,
  which bypasses the agent director.
- **One generation per LLM call**, from the single chokepoint `BasicLLM.generate_content`, with the
  model, generation parameters, prompt, completion and token usage. The two call sites that bypass
  `BasicLLM` (the Google-Search-grounded call in the non-priority sector explorer) are instrumented
  explicitly.
- **Retry and JSON-repair behaviour** from `LLMCaller`, as attempt counts and a
  `llm_call_failed_attempts` / `llm_repetition_trap` score.

Log records carry `trace_id`, `trace_module` and `trace_sub_module`, so a Cloud Logging line can be
pivoted straight to the trace it belongs to.

### Privacy

Compass prompts contain users' life stories. Masking is **client-side and heuristic** — it redacts
mechanically detectable identifiers and truncates payloads, but it is a blast-radius control, not a
guarantee. Two consequences:

- Deployments with a data-residency obligation (e.g. Zambia, Mozambique) should point
  `BACKEND_LANGFUSE_HOST` at a **self-hosted** Langfuse rather than Langfuse Cloud.
- **Data retention** is a Langfuse project setting, not an SDK setting. Configure it per project in
  the Langfuse UI (Cloud) or via the deployment's retention configuration (self-hosted).

Masking deliberately does **not** use `app.sensitive_filter.sensitive_filter.obfuscate()`: that is a
Google DLP network call per string, which is unusable inline on the hundreds of spans a single
conversation produces.

### Cost

A completed Build Your Profile conversation produces roughly 650 billable Langfuse units, about 80%
of which come from the experience pipeline. Lower `pipelineSampleRate` first.

## Docker

Build the image:

```bash
docker build . -t compass-backend
```

Run with environment file:

```bash
docker run -v "$(pwd)/keys/credentials.json:/code/keys/credentials.json" \
  --env-file .env -p 8080:8080 compass-backend
```

## Additional Documentation

- [Evaluation Tests](EVALUATION_TESTS_README.md) - Detailed guide for evaluation testing
- [Project Architecture](../agent_docs/ARCHITECTURE_ANALYSIS.md) - Agent architecture and patterns
- [Logging Configuration](app/logging.cfg.yaml) - Default logging setup
- [Embeddings Generation](scripts/embeddings/) - Scripts for generating taxonomy embeddings
- [Conversation Export/Import](scripts/export_conversation/) - Tools for conversation data management
- [Feedback Export](scripts/export_feedback.py) - Export user feedback to CSV

## Preference Elicitation Agent

The Preference Elicitation Agent uses vignette-based choice modeling with Bayesian inference to learn user job preferences.

### System Architecture

The agent uses a hybrid vignette system combining:

- **Static vignettes** (beginning/end) - Manually curated for specific dimensions
- **Adaptive vignettes** - D-optimal selection based on Bayesian posterior
- **Best-Worst Scaling (BWS)** - Occupation ranking tasks

### Offline Optimization

Before using the agent in production, generate optimized vignette libraries:

```bash
cd app/agent/preference_elicitation_agent/offline_optimization
python run_offline_optimization.py
```

This generates three JSON files in `app/agent/offline_output/`:

- `static_vignettes_beginning.json` - Initial vignettes (5-10)
- `static_vignettes_end.json` - Final vignettes (5-10)
- `adaptive_vignettes_library.json` - D-optimal library (40 vignettes)

### Configuration

The agent automatically looks for vignette files in:

```
app/agent/offline_output/
├── static_vignettes_beginning.json
├── static_vignettes_end.json
└── adaptive_vignettes_library.json
```

To use custom paths, initialize the agent with:

```python
agent = PreferenceElicitationAgent(
    use_offline_with_personalization=True,
    offline_output_dir="/path/to/offline_output"
)
```

### Vignette Templates

Default templates are in `app/config/vignette_templates.json`. Each template defines:

- Trade-off dimensions (e.g., salary vs. flexibility)
- Attribute constraints
- Follow-up question prompts
- Targeted preference dimensions

### Testing the Agent

Interactive testing:

```bash
python scripts/test_preference_agent_interactive.py
```

Automated testing:

```bash
poetry run pytest app/agent/preference_elicitation_agent/ -v
```

### Output

The agent produces a 7-dimensional preference vector stored in the youth profile:

- Financial compensation importance
- Work environment importance
- Career advancement importance
- Work-life balance importance
- Job security importance
- Task preference importance
- Social impact importance

For more details, see [app/agent/preference_elicitation_agent/README.md](app/agent/preference_elicitation_agent/README.md).

## Environment Variables Reference

### Core Configuration

- `GOOGLE_APPLICATION_CREDENTIALS` - Path to service account key file
- `TAXONOMY_MONGODB_URI` - MongoDB URI for taxonomy database
- `TAXONOMY_DATABASE_NAME` - Taxonomy database name
- `TAXONOMY_MODEL_ID` - ESCO model identifier
- `APPLICATION_MONGODB_URI` - MongoDB URI for application data
- `APPLICATION_DATABASE_NAME` - Application database name
- `USERDATA_MONGODB_URI` - MongoDB URI for user data
- `USERDATA_DATABASE_NAME` - User data database name
- `METRICS_MONGODB_URI` - MongoDB URI for metrics
- `METRICS_DATABASE_NAME` - Metrics database name

### AI & Embeddings

- `VERTEX_API_EMBEDDINGS_REGION` - Vertex AI region for embedding models (must be a regional location, e.g. `us-central1`)
- `VERTEX_API_GEN_AI_REGION` - Vertex AI region for generative-AI calls (regional or `global`, default: `global`). The default and reasoning Gemini 3.x models are only available in `global`
- `EMBEDDINGS_SERVICE_NAME` - Embeddings service provider
- `EMBEDDINGS_MODEL_NAME` - Model for generating embeddings
- `LLM_PROVIDER` - LLM backend for all agents: `gemini` (default), `anthropic` or `ollama`
- `LLM_DEFAULT_MODEL` - Model for the default tier (gemini default: `gemini-3.5-flash-lite`)
- `LLM_REASONING_MODEL` - Model for the reasoning tier (gemini default: `gemini-3.8-flash`)
- `LLM_DEEP_REASONING_MODEL` - Model for the deep reasoning tier (gemini default: `gemini-3.1-pro-preview`)
  - Gemini models are called through the google-genai Interactions API, which only supports `gemini-3.5-flash-lite`, `gemini-3.8-flash` and `gemini-3.1-pro-preview` (the 2.5 models are rejected)
  - For `anthropic` and `ollama`, an unset tier falls back to the next tier down that is set (`LLM_DEEP_REASONING_MODEL` → `LLM_REASONING_MODEL` → `LLM_DEFAULT_MODEL`), then to the provider default (`claude-sonnet-4-6` / `qwen2.5:7b`)
- `LLM_DECISION_MODEL` - Decision model for the conversation flow Extractor (default: `gemini-decision-2`, Gemini only)
- `ANTHROPIC_API_KEY` - Anthropic API key, required when `LLM_PROVIDER=anthropic`
- `OLLAMA_BASE_URL` - Ollama server URL when `LLM_PROVIDER=ollama` (default: `http://localhost:11434`)

### Application

- `BACKEND_URL` - Backend API URL (for Swagger UI and CORS)
- `FRONTEND_URL` - Frontend URL (for CORS policy)
- `TARGET_ENVIRONMENT_NAME` - Environment identifier
- `TARGET_ENVIRONMENT_TYPE` - Environment type (e.g. `local`, `dev`, `prod`). `local` and `dev` allow all CORS origins.
- `INGRESS_MODE` - How the requests reach the backend. The code that depends on it is in [`app/gateway/`](app/gateway/__init__.py).
  - `gateway` (default): the Google API Gateway is in front of the backend. It verifies the Firebase ID tokens and sends the user info in a header,
    validates the `x-api-key` keys and applies the rate limit. With `TARGET_ENVIRONMENT_TYPE=local` there is no gateway and the token is decoded
    **without verification** (only for your own machine).
  - `direct`: nothing is in front of the backend (any cloud provider or on-premise), so the backend does the work of the gateway itself:
    - it verifies the Firebase ID tokens. Requires `FIREBASE_PROJECT_ID`.
    - the `x-api-key` endpoints (`/analytics/*` and the occupation/skill search endpoints) accept only the keys listed in `API_KEYS` (comma separated),
      and are disabled when it is empty.
    - it limits the requests per client IP to `BACKEND_RATE_LIMIT_PER_MINUTE` (default `600`, `0` disables it). The counters are kept in memory,
      so with several replicas each one counts separately. Behind your own reverse proxy, set `FORWARDED_ALLOW_IPS` to its IP so the client IPs
      are read from `X-Forwarded-For`; otherwise all the users share the limit of the proxy.
- `LOG_CONFIG_FILE` - Path to logging configuration (default: `logging.cfg.yaml`)

### Optional Features

- `BACKEND_ENABLE_METRICS` - Enable metrics tracking (`True`/`False`)
- `BACKEND_ENABLE_SENTRY` - Enable Sentry error tracking (`True`/`False`)
- `BACKEND_SENTRY_DSN` - Sentry Data Source Name
- `BACKEND_SENTRY_CONFIG` - JSON configuration for Sentry behavior
- `BACKEND_FEATURES` - JSON dictionary for feature flags
- `BACKEND_EXPERIENCE_PIPELINE_CONFIG` - JSON configuration for experience pipeline
- `BACKEND_CV_STORAGE_BUCKET` - GCS bucket for CV storage
- `BACKEND_CV_MAX_UPLOADS_PER_USER` - Upload limit per user
- `BACKEND_CV_RATE_LIMIT_PER_MINUTE` - Rate limiting for CV uploads
- `BACKEND_SKILL_EXPLORER_MIN_QUESTIONS_BEFORE_FINISHING` - Minimum number of questions to ask about an experience before ending its exploration (default `2`)
- `BACKEND_CONVERSATION_FLOW_ID` - Run a declarative conversation flow instead of the legacy flow (see [Conversation flows](#conversation-flows))
- `BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID` - The region context that flow runs with (default `kenya_en`)
- `BACKEND_ENABLE_TRACING` - Enable LLM tracing (`True`/`False`, default `False`)
- `BACKEND_LANGFUSE_HOST` - Langfuse ingestion host (default `https://cloud.langfuse.com`)
- `BACKEND_LANGFUSE_PUBLIC_KEY` / `BACKEND_LANGFUSE_SECRET_KEY` - Langfuse project keys
- `BACKEND_TRACING_CONFIG` - JSON configuration for tracing behaviour (see [LLM tracing](#llm-tracing))

## Conversation flows

A deployment can run a declarative conversation flow (`app/conversation_flows/`) instead of the legacy
experience-collection conversation. A flow is a YAML spec: it says which topics are asked about, in which
order, how many questions may be asked and how the answers are followed up. The orchestrator runs it with two
LLM stages (an extractor and an interviewer) and deterministic Python for everything else.

```dotenv
# The flow to run. Unset (the default) runs the legacy flow, unchanged.
# One of the ids in app/conversation_flows/specs/flows/, e.g. compass_lite or compass_lite_breadth_first.
BACKEND_CONVERSATION_FLOW_ID=compass_lite

# The locale, cultural framing and glossary the flow's prompts use.
# One of the ids in app/conversation_flows/specs/region_contexts/. Defaults to kenya_en.
BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID=kenya_en
```

Notes:

- The flow is **pinned per session** when the session is created. Changing the variable moves new sessions
  only; sessions that are already running keep the flow they started on.
- The specs are loaded and validated at startup, so an invalid or unknown id fails the boot rather than the
  first conversation.
- A session on a flow is interviewed, has its skills linked and gets a Skills Report, then goes straight to
  the farewell: **no preference elicitation, no matching and no recommendations**.
- With the variable unset, nothing changes: every session runs the legacy flow.
- While the `compass_experience` A/B test of `BACKEND_AB_TESTS` is enabled, `BACKEND_CONVERSATION_FLOW_ID` is not used: new
  sessions run the flow of the user's arm. See
  [app/ab_testing/README.md](app/ab_testing/README.md#the-compass_experience-ab-test).
- **Upgrading from the `harness_*` names:** run `poetry run python scripts/migrations/migrate_harness_to_conversation_flow.py` as a dry run, then with `--apply`, to rename existing `harness_session_*` collections and `FLOW_HARNESS_AGENT` records.

## Development Workflow

1. Activate virtual environment: `source venv-backend/bin/activate`
2. Make your changes
3. Run tests: `poetry run pytest`
4. Run linters: `poetry run pylint --recursive=y .`
5. Run pre-merge checks: `./run-before-merge.sh`
6. Commit using conventional commits format

For detailed development guidelines, see the [project CLAUDE.md](../CLAUDE.md).
