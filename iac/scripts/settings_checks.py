"""
Checks of an environment's settings, run by prepare.py before anything is deployed.

Every check returns a list of problems, one per setting, that names the setting and says why it is wrong.
A problem never contains the value of a setting, because the environment variables hold secrets and the
messages end up in the deployment log.

This module only uses the standard library, so that it can be tested without the deployment's dependencies.
"""

import json
import re
from typing import Any, Callable, Mapping, Optional

# The countries the backend knows, see backend/app/countries.py (Country). The backend accepts the value or the name
# of a country in any case, and silently falls back to "Unspecified" for anything else.
SUPPORTED_COUNTRIES = ["South Africa", "Kenya", "Zambia", "France", "Argentina", "Honduras", "Unspecified"]

# The locales the backend knows, see backend/app/i18n/types.py (Locale).
BACKEND_LOCALES = ["en-US", "en-GB", "es-AR", "es-ES", "sw-KE", "pt-MZ"]

# The locales the frontend supports, see frontend/src/i18n/constants.ts (SupportedLocales).
FRONTEND_LOCALES = ["en-GB", "en-US", "es-ES", "es-AR", "sw-KE", "ny-ZM", "pt-MZ"]

# Same pattern as the backend's date formats, see backend/app/i18n/language_config.py.
_DATE_FORMAT_REGEX = re.compile(r"^(YYYY|YY|MM|DD)(?:([-/.])(YYYY|YY|MM|DD)(\2(YYYY|YY|MM|DD))?)?$", re.IGNORECASE)

# Flags that the backend or the frontend read as "true" or "false" in any case.
BOOLEAN_SETTINGS = ["BACKEND_ENABLE_METRICS", "FRONTEND_ENABLE_METRICS", "FRONTEND_ENABLE_SENTRY"]

# Settings the deployment reads as required, exactly as they are set, see getenv in iac/lib/std_pulumi.py.
# The deployment trims every other setting, and treats "none" or "null" in any case as unset.
REQUIRED_SETTINGS = ["BACKEND_ENABLE_METRICS", "BACKEND_ENABLE_SENTRY", "DEFAULT_COUNTRY_OF_USER",
                     "BACKEND_LANGUAGE_CONFIG", "FRONTEND_DEFAULT_LOCALE", "FRONTEND_SUPPORTED_LOCALES"]

# Optional settings that hold JSON. The applications ignore invalid JSON with a warning, or fail to start.
JSON_SETTINGS = [
    "BACKEND_SENTRY_CONFIG",
    "BACKEND_TRACING_CONFIG",
    "BACKEND_FEATURES",
    "BACKEND_EXPERIENCE_PIPELINE_CONFIG",
    "CAREER_EXPLORER_CONFIG",
    "BACKEND_AB_TESTS",
    "BACKEND_SPEECH_TO_TEXT_CONFIG",
    "BACKEND_TEXT_TO_SPEECH_CONFIG",
    "FRONTEND_SENTRY_CONFIG",
    "FRONTEND_FEATURES",
    "FRONTEND_SPEECH_CONFIG",
    "FRONTEND_DISABLED_MODULES",
    "FRONTEND_LOCALE_TEXT_OVERRIDES",
]


def is_regex_template_value(template_value: str) -> bool:
    """
    A template value between / and / is a regular expression the actual value must match, /.*/ meaning optional.
    """
    return template_value.startswith("/") and template_value.endswith("/")


def find_template_mismatches(*, template: Mapping[str, Any], actual_cfg: Mapping[str, Any], parent: str = "root") -> list[str]:
    """
    Compare an actual configuration with its template and return every key that is missing or has the wrong format.

    - A template value between / and / is a regular expression the actual value must fully match.
    - Any other template value means the key is required: the actual value must not be empty.
    - A template value that is a dictionary must be a dictionary in the actual configuration too, checked recursively.
    - Keys that are not in the template are allowed.
    """
    problems: list[str] = []
    for key, template_value in template.items():
        path = f"{parent}.{key}"
        actual_value = actual_cfg.get(key)

        if isinstance(template_value, dict):
            if not isinstance(actual_value, dict):
                problems.append(f"{path} is missing or is not a section of settings.")
                continue
            problems.extend(find_template_mismatches(template=template_value, actual_cfg=actual_value, parent=path))
            continue

        if not isinstance(template_value, str):
            continue

        actual_str = "" if actual_value is None else str(actual_value)
        if is_regex_template_value(template_value):
            pattern = template_value[1:-1]
            if not re.fullmatch(pattern, actual_str, re.DOTALL):
                if actual_str == "":
                    problems.append(f"{path} is missing or empty, and it must match {template_value}.")
                else:
                    problems.append(f"{path} does not match the expected format {template_value}.")
        elif actual_str == "":
            problems.append(f"{path} is required but is missing or empty.")
    return problems


def find_keys_not_in_template(*, template: Mapping[str, Any], actual_cfg: Mapping[str, Any], parent: str = "root") -> list[str]:
    """
    Return the paths of the keys of an actual configuration that its template does not have, checked recursively.
    They are allowed, so that a key added on one branch does not block the deployments of the others.
    """
    extra_keys: list[str] = []
    for key, actual_value in actual_cfg.items():
        path = f"{parent}.{key}"
        if key not in template:
            extra_keys.append(path)
        elif isinstance(template[key], dict) and isinstance(actual_value, dict):
            extra_keys.extend(find_keys_not_in_template(template=template[key], actual_cfg=actual_value, parent=path))
    return extra_keys


def _value(env: Mapping[str, Optional[str]], key: str) -> str:
    """
    The value of a setting as the deployment passes it on: a required setting exactly as it is set,
    an optional one trimmed, and empty when it is "none" or "null" in any case.
    """
    value = env.get(key) or ""
    if key in REQUIRED_SETTINGS:
        return value
    value = value.strip()
    return "" if value.lower() in ("none", "null") else value


def _has_spaces_around(key: str, value: str, problems: list[str]) -> bool:
    """The applications compare these values exactly, so spaces around a value make it unknown to them."""
    if value != value.strip():
        problems.append(f"{key} has spaces around its value, which the applications do not remove.")
        return True
    return False


def _check_booleans(env: Mapping[str, Optional[str]]) -> list[str]:
    problems: list[str] = []
    for key in BOOLEAN_SETTINGS:
        value = _value(env, key)
        if not value or _has_spaces_around(key, value, problems):
            continue
        if value.lower() not in ("true", "false"):
            problems.append(f"{key} must be True or False.")

    # The backend turns Sentry on only for exactly "True", so "true" would silently leave it off.
    sentry = _value(env, "BACKEND_ENABLE_SENTRY")
    if sentry and not _has_spaces_around("BACKEND_ENABLE_SENTRY", sentry, problems) and sentry not in ("True", "False"):
        problems.append("BACKEND_ENABLE_SENTRY must be exactly True or False: the backend turns Sentry on only for True.")
    return problems


def _check_country(env: Mapping[str, Optional[str]]) -> list[str]:
    problems: list[str] = []
    country = _value(env, "DEFAULT_COUNTRY_OF_USER")
    if country:
        _has_spaces_around("DEFAULT_COUNTRY_OF_USER", country, problems)
    return problems


def _is_supported_country(country: str) -> bool:
    known = {name.lower() for name in SUPPORTED_COUNTRIES} | {name.lower().replace(" ", "_") for name in SUPPORTED_COUNTRIES}
    return country.lower() in known


def _warn_about_country(env: Mapping[str, Optional[str]]) -> list[str]:
    """
    A country the backend does not know is allowed, so that a partner in a new country can deploy: the backend
    then runs as "Unspecified", with no country's terms or labour market context. A conversation flow's region context
    does not depend on the country: _warn_about_region_context covers it.
    """
    country = _value(env, "DEFAULT_COUNTRY_OF_USER")
    if not country or country != country.strip() or _is_supported_country(country):
        return []
    return [f"DEFAULT_COUNTRY_OF_USER is not one of the countries the backend knows ({', '.join(SUPPORTED_COUNTRIES)}), "
            f"so the backend runs as Unspecified: what depends on the country is neutral, with no country-specific terms or "
            f"labour market context. A conversation flow (BACKEND_CONVERSATION_FLOW_ID) takes its region context from "
            f"BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID instead."]


# The region context a conversation flow runs with when none is set, see backend/app/app_config.py.
DEFAULT_REGION_CONTEXT_ID = "kenya_en"


def _warn_about_region_context(env: Mapping[str, Optional[str]]) -> list[str]:
    """
    A conversation flow (BACKEND_CONVERSATION_FLOW_ID) runs with a region context, which is Kenyan unless one is set.
    The legacy flow, used when no conversation flow is set, does not use one.
    """
    if not _value(env, "BACKEND_CONVERSATION_FLOW_ID"):
        return []
    region_context = _value(env, "BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID") or DEFAULT_REGION_CONTEXT_ID
    country = _value(env, "DEFAULT_COUNTRY_OF_USER").strip().lower()
    if region_context != DEFAULT_REGION_CONTEXT_ID or country == "kenya":
        return []
    return [f"BACKEND_CONVERSATION_FLOW_ID runs with the Kenyan region context {DEFAULT_REGION_CONTEXT_ID} "
            f"(the default when BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID is empty), but DEFAULT_COUNTRY_OF_USER is not Kenya, "
            f"so the conversation uses Kenyan terms and context. Set BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID to a region "
            f"context in backend/app/conversation_flows/specs/region_contexts/ to change it."]


# Returned by _parse_json when the value is not valid JSON, so that a valid JSON null is told apart from it.
_INVALID_JSON = object()


def _parse_json(env: Mapping[str, Optional[str]], key: str, problems: list[str]) -> Any:
    try:
        return json.loads(_value(env, key))
    except json.JSONDecodeError as e:
        # The position is safe to log, the message of the error is not: it can quote the value.
        problems.append(f"{key} is not valid JSON (line {e.lineno}, column {e.colno}).")
        return _INVALID_JSON


def _check_json_settings(env: Mapping[str, Optional[str]]) -> list[str]:
    problems: list[str] = []
    for key in JSON_SETTINGS:
        if _value(env, key):
            _parse_json(env, key, problems)
    return problems


def _check_backend_language_config(env: Mapping[str, Optional[str]]) -> list[str]:
    key = "BACKEND_LANGUAGE_CONFIG"
    if not _value(env, key):
        return []  # Required by the template, reported there.

    problems: list[str] = []
    config = _parse_json(env, key, problems)
    if config is _INVALID_JSON:
        return problems
    if not isinstance(config, dict):
        return [f"{key} must be a JSON object with default_locale and available_locales."]

    supported = ", ".join(BACKEND_LOCALES)
    default_locale = config.get("default_locale")
    if default_locale not in BACKEND_LOCALES:
        problems.append(f"{key}.default_locale is not a supported locale. Supported: {supported}.")

    available = config.get("available_locales")
    if not isinstance(available, list) or len(available) == 0:
        problems.append(f"{key}.available_locales must be a non-empty list.")
        return problems

    available_locales = []
    for index, entry in enumerate(available):
        path = f"{key}.available_locales[{index}]"
        if not isinstance(entry, dict):
            problems.append(f"{path} must be an object with locale and date_format.")
            continue
        locale = entry.get("locale")
        available_locales.append(locale)
        if locale not in BACKEND_LOCALES:
            problems.append(f"{path}.locale is not a supported locale. Supported: {supported}.")
        date_format = entry.get("date_format")
        if not isinstance(date_format, str) or not _is_valid_date_format(date_format):
            problems.append(f"{path}.date_format must combine YYYY or YY, MM and DD, separated by -, / or ., e.g. DD/MM/YYYY.")

    if default_locale in BACKEND_LOCALES and default_locale not in available_locales:
        problems.append(f"{key}.default_locale must be one of its available_locales.")
    return problems


def _is_valid_date_format(date_format: str) -> bool:
    value = date_format.strip()
    if not _DATE_FORMAT_REGEX.match(value):
        return False
    tokens = re.split(r"[-/.]", value.upper())
    token_types = ["year" if token in ("YYYY", "YY") else token for token in tokens]
    return len(token_types) == len(set(token_types))


def _check_frontend_locales(env: Mapping[str, Optional[str]]) -> list[str]:
    problems: list[str] = []
    supported = ", ".join(FRONTEND_LOCALES)

    default_locale = _value(env, "FRONTEND_DEFAULT_LOCALE")
    if default_locale and not _has_spaces_around("FRONTEND_DEFAULT_LOCALE", default_locale, problems) \
            and default_locale not in FRONTEND_LOCALES:
        problems.append(f"FRONTEND_DEFAULT_LOCALE is not a supported locale. Supported: {supported}.")

    key = "FRONTEND_SUPPORTED_LOCALES"
    if not _value(env, key):
        return problems  # Required by the template, reported there.
    locales = _parse_json(env, key, problems)
    if locales is _INVALID_JSON:
        return problems
    if not isinstance(locales, list) or len(locales) == 0:
        problems.append(f"{key} must be a non-empty JSON list of locales, e.g. [\"en-GB\"].")
        return problems
    for index, locale in enumerate(locales):
        if locale not in FRONTEND_LOCALES:
            problems.append(f"{key}[{index}] is not a supported locale. Supported: {supported}.")
    return problems


def _check_telegram_bot(env: Mapping[str, Optional[str]]) -> list[str]:
    if _value(env, "BACKEND_ENABLE_TELEGRAM_BOT").lower() != "true":
        return []
    problems = []
    if _value(env, "BACKEND_ENABLE_CHANNELS").lower() != "true":
        problems.append("BACKEND_ENABLE_TELEGRAM_BOT is true, so BACKEND_ENABLE_CHANNELS must be true too.")
    if not _value(env, "BACKEND_TELEGRAM_BOT_TOKEN"):
        problems.append("BACKEND_TELEGRAM_BOT_TOKEN is required when BACKEND_ENABLE_TELEGRAM_BOT is true.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", _value(env, "BACKEND_TELEGRAM_WEBHOOK_SECRET")):
        problems.append("BACKEND_TELEGRAM_WEBHOOK_SECRET is required when BACKEND_ENABLE_TELEGRAM_BOT is true: "
                        "1 to 256 characters, letters, digits, _ and -.")
    return problems


_ENV_CHECKS: list[Callable[[Mapping[str, Optional[str]]], list[str]]] = [
    _check_booleans,
    _check_country,
    _check_json_settings,
    _check_backend_language_config,
    _check_frontend_locales,
    _check_telegram_bot,
]


def check_environment_variables(env: Mapping[str, Optional[str]]) -> list[str]:
    """
    Check the values of an environment's variables beyond what the template checks:
    flags, the country, locales, JSON settings and the settings that depend on each other.
    Empty optional settings, and optional settings set to "none" or "null", are not checked:
    the deployment treats them as unset, and the template decides which settings are required.
    """
    problems: list[str] = []
    for check in _ENV_CHECKS:
        problems.extend(check(env))
    return problems


def warn_about_environment_variables(env: Mapping[str, Optional[str]]) -> list[str]:
    """
    Settings that are allowed but worth knowing about before going live. They do not stop the deployment.
    Like the problems, the warnings never contain a setting's value.
    """
    return _warn_about_country(env) + _warn_about_region_context(env)
