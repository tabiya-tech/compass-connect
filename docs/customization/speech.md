# Voice Input (Speech to Text)

With voice input, a user can speak their message instead of typing it. The browser records the audio, the backend sends
it to Google Cloud Speech-to-Text (the Chirp 3 model), and the text appears in the message box for the user to check and
send. It is off until you turn it on.

The same settings also control **read aloud** (text to speech); see [Read Aloud](#read-aloud).

## What You Need

- **Speech-to-Text API.** Enable `speech.googleapis.com` in the Google Cloud project of the backend's service account
  (the one in `GCP_CREDENTIALS_FILE`).
- **Permission.** The service account needs the role `roles/speech.client`, besides the roles the deployment already
  uses. Without it, every recording fails with "The speech-to-text service is unavailable".
- **Where audio is processed.** Chirp 3 runs in the `us` multi-region, so recordings are processed there. Tell your
  users if that matters for your data protection rules.
- **A secure page.** Browsers only give the microphone to pages served over HTTPS (or `localhost`).

## Turn It On

Voice input has two variables. Set both:

| Variable | Used by | What it does |
|---|---|---|
| `BACKEND_SPEECH_TO_TEXT_CONFIG` | backend | Whether the backend transcribes, in which languages, and its limits. Unset or empty: voice input is off and the endpoint does not exist. |
| `FRONTEND_SPEECH_CONFIG` | frontend | Whether the microphone button shows. Unset: the button never shows. |

With Docker, add them to the `.env` at the root of the repository, with the JSON on one line:

```bash
BACKEND_SPEECH_TO_TEXT_CONFIG={"enabled": true, "locales": ["en-US"]}
FRONTEND_SPEECH_CONFIG={"speechToText": {"enabled": true, "locales": ["en-US"]}}
```

Then apply them, as explained in [Applying Changes](applying-changes.md):

```bash
docker compose up -d --build
```

Use `--build` the first time after updating to a version that includes voice input in the Docker frontend. After that,
changing the variables only needs `docker compose up -d`.

List every interface locale that should have the button, also the variants of one language: with only `en-US`, a user
whose interface is in `en-GB` gets no microphone button.

Set both variables with the same locales. If only the frontend one is set, the button shows but every recording is
refused (the backend answers 404). If only the backend one is set, nothing shows.

Without Docker, write the settings in your config file under `speech.speechToText`, as in
[`config/default.json`](../../config/default.json), and let the inject script write both variables:

```bash
cd config
python3 inject-config.py --config connect.json --namespaces speech
```

## Settings

All settings go in `BACKEND_SPEECH_TO_TEXT_CONFIG` (and in `speech.speechToText` of the config file).

| Setting | Default | What it does |
|---|---|---|
| `enabled` | `false` | Turns voice input on. It must have at least one locale. |
| `locales` | none | The locales voice input is offered in, for example `["en-US", "es-ES"]`. Use locales of your [languages](languages.md). The language of the user's interface decides which one is heard. |
| `fallbackLocales` | none | For a locale Chirp 3 does not support, the supported locale whose language to use, for example `{"es-AR": "es-ES"}`. The user keeps their own locale; only the language sent to Chirp 3 changes. The key must be one of `locales`. |
| `model` | `chirp_3` | The only model supported. |
| `maxRecordingSeconds` | `60` | The longest recording, from 1 to 60. The frontend stops recording when it is reached. |
| `maxAudioBytes` | `10485760` | The largest recording the backend accepts, at most 10 MB. |
| `rateLimitPerMinute` | `10` | Recordings per user per minute. |

`FRONTEND_SPEECH_CONFIG` needs only the switch, the locales and the recording limit:
`{"speechToText": {"enabled": true, "locales": ["en-US"], "maxRecordingSeconds": 60}}`. A feature with no locale is off.
The backend refuses to start with an invalid `BACKEND_SPEECH_TO_TEXT_CONFIG` (invalid JSON, an unknown setting, an
enabled feature without locales), so a typo shows in `docker compose logs backend` instead of silently turning the
feature off.

## Check That It Works

1. Reload the page and sign in. The message box has a **microphone button** ("Speak your message").
2. Click it, allow the microphone, say a sentence and click it again. The text appears in the message box.

If it does not work:

| What you see | Likely cause |
|---|---|
| No microphone button | `FRONTEND_SPEECH_CONFIG` is unset, invalid (the browser console reports it), has no locale, or does not include the user's locale. |
| "Voice input is not available in ..." | The backend `locales` do not include the user's locale. |
| "The speech-to-text service is unavailable" | Google refused the call. Most likely the Speech-to-Text API is not enabled, or the service account lacks `roles/speech.client`; `docker compose logs backend` has the reason. |
| "Too many recordings in a short time" | The user passed `rateLimitPerMinute`. |
| "We could not hear anything" | The recording had no recognizable speech. |
| "Microphone access is blocked" | The browser denied the microphone, or the page is not on HTTPS or `localhost`. |

## Read Aloud

Read aloud lets users listen to the messages. It uses Gemini text to speech on Vertex AI, which the role
`roles/aiplatform.user` already covers. It is configured the same way, with `BACKEND_TEXT_TO_SPEECH_CONFIG` for the
backend and the `textToSpeech` key of `FRONTEND_SPEECH_CONFIG` for the frontend. For each locale you choose the voice
and a short speaking style:

```bash
BACKEND_TEXT_TO_SPEECH_CONFIG={"enabled": true, "locales": {"en-US": {"enabled": true, "voice": "Kore", "style": "warm, clear and friendly, at a moderate pace"}}}
FRONTEND_SPEECH_CONFIG={"speechToText": {"enabled": true, "locales": ["en-US"]}, "textToSpeech": {"enabled": true, "locales": ["en-US"]}}
```

The other settings (`model`, `maxTextBytes`, `rateLimitPerMinute`, `fallbackLocales`) and their defaults are in the
`speech.textToSpeech` section of [`config/default.json`](../../config/default.json).
