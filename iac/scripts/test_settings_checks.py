"""
Tests of settings_checks.py. Run from the iac directory: python3 -m unittest discover -s scripts -p "test_*.py"
"""
import ast
import json
import re
import unittest
from pathlib import Path

from settings_checks import (BACKEND_LOCALES, BOOLEAN_SETTINGS, FRONTEND_LOCALES, JSON_SETTINGS, SUPPORTED_COUNTRIES,
                             check_environment_variables, find_keys_not_in_template, find_template_mismatches,
                             warn_about_environment_variables, DEFAULT_REGION_CONTEXT_ID)

REPO_ROOT = Path(__file__).resolve().parents[2]

# A made-up secret value, used to check that no problem ever quotes a setting's value.
GIVEN_SECRET = "made-up-secret-value-1234"


def _valid_env(**overrides: str) -> dict[str, str]:
    """Made-up environment variables that pass every check, with the given overrides."""
    env = {
        "BACKEND_ENABLE_METRICS": "True",
        "BACKEND_ENABLE_SENTRY": "False",
        "FRONTEND_ENABLE_METRICS": "false",
        "FRONTEND_ENABLE_SENTRY": "true",
        "DEFAULT_COUNTRY_OF_USER": "Kenya",
        "BACKEND_LANGUAGE_CONFIG": json.dumps({
            "default_locale": "en-GB",
            "available_locales": [{"locale": "en-GB", "date_format": "DD/MM/YYYY"},
                                  {"locale": "sw-KE", "date_format": "DD-MM-YYYY"}]}),
        "FRONTEND_DEFAULT_LOCALE": "en-GB",
        "FRONTEND_SUPPORTED_LOCALES": '["en-GB", "sw-KE"]',
        "BACKEND_FEATURES": '{"some_feature": {"enabled": true}}',
        "BACKEND_SENTRY_CONFIG": "{}",
        "FRONTEND_SENTRY_CONFIG": "{}",
        "BACKEND_ENABLE_CHANNELS": "",
        "BACKEND_ENABLE_TELEGRAM_BOT": "",
    }
    env.update(overrides)
    return env


class TestFindTemplateMismatches(unittest.TestCase):
    """
    Tests of the comparison of a configuration with its template.
    """

    def test_reports_nothing_when_the_configuration_matches_the_template(self):
        # GIVEN a template with a required key, a key with a format, an optional key and a section
        given_template = {"REQUIRED": "<value>", "DIGITS": "/^[0-9]+$/", "OPTIONAL": "/.*/", "section": {"region": "<region>"}}
        # AND a configuration that matches it, with an extra key
        given_cfg = {"REQUIRED": "foo", "DIGITS": "42", "section": {"region": "europe-west1"}, "EXTRA": "bar"}

        # WHEN it is compared with the template
        actual_problems = find_template_mismatches(template=given_template, actual_cfg=given_cfg)

        # THEN there are no problems
        self.assertEqual([], actual_problems)

    def test_reports_every_missing_or_malformed_key_without_its_value(self):
        # GIVEN a template with required keys, a key with a format and a section
        given_template = {"REQUIRED": "<value>", "ALSO_REQUIRED": "<value>", "SECRET": "/^[a-z]{1,4}$/",
                          "section": {"region": "<region>"}}
        # AND a configuration that misses one required key, has another empty, a secret in the wrong format
        # and no section
        given_cfg = {"ALSO_REQUIRED": "", "SECRET": GIVEN_SECRET}

        # WHEN it is compared with the template
        actual_problems = find_template_mismatches(template=given_template, actual_cfg=given_cfg, parent="env")

        # THEN every problem is reported, naming the key
        self.assertEqual(4, len(actual_problems))
        self.assertIn("env.REQUIRED is required but is missing or empty.", actual_problems)
        self.assertIn("env.ALSO_REQUIRED is required but is missing or empty.", actual_problems)
        self.assertIn("env.SECRET does not match the expected format /^[a-z]{1,4}$/.", actual_problems)
        self.assertIn("env.section is missing or is not a section of settings.", actual_problems)
        # AND no problem quotes the value of a key
        self.assertFalse(any(GIVEN_SECRET in problem for problem in actual_problems))

    def test_reports_a_missing_key_whose_format_requires_a_value(self):
        # GIVEN a template with a key whose format does not allow an empty value
        given_template = {"DIGITS": "/^[0-9]+$/"}

        # WHEN a configuration without that key is compared with the template
        actual_problems = find_template_mismatches(template=given_template, actual_cfg={})

        # THEN the key is reported as missing
        self.assertEqual(["root.DIGITS is missing or empty, and it must match /^[0-9]+$/."], actual_problems)

    def test_checks_nested_sections(self):
        # GIVEN a template with a nested section
        given_template = {"backend": {"config": {"gcp:region": "<region>"}}}

        # WHEN a configuration whose nested section misses a key is compared with the template
        actual_problems = find_template_mismatches(template=given_template, actual_cfg={"backend": {"config": {}}},
                                                   parent="stack_config")

        # THEN the full path of the key is reported
        self.assertEqual(["stack_config.backend.config.gcp:region is required but is missing or empty."], actual_problems)

    def test_reports_numbers_as_present(self):
        # GIVEN a template with a required key
        given_template = {"cloudrun:min_instance_count": "<min_instance_count>"}

        # WHEN a configuration with a number for that key, as YAML parses it, is compared with the template
        actual_problems = find_template_mismatches(template=given_template, actual_cfg={"cloudrun:min_instance_count": 0})

        # THEN there are no problems
        self.assertEqual([], actual_problems)


class TestFindKeysNotInTemplate(unittest.TestCase):
    def test_returns_the_paths_of_keys_the_template_does_not_have(self):
        # GIVEN a template with a section
        given_template = {"KNOWN": "<value>", "section": {"region": "<region>"}}

        # WHEN a configuration with extra keys, at the top and in the section, is checked
        actual_keys = find_keys_not_in_template(template=given_template,
                                                actual_cfg={"KNOWN": "a", "NEW": "b", "section": {"region": "c", "zone": "d"}})

        # THEN both extra keys are returned with their paths
        self.assertEqual(["root.NEW", "root.section.zone"], actual_keys)


class TestCheckEnvironmentVariables(unittest.TestCase):
    """
    Tests of the checks of the values of the environment variables.
    """

    def assert_one_problem_about(self, setting: str, actual_problems: list[str]):
        self.assertEqual(1, len(actual_problems), actual_problems)
        self.assertTrue(actual_problems[0].startswith(setting), actual_problems)

    def test_reports_nothing_for_valid_settings(self):
        # GIVEN valid settings
        given_env = _valid_env()

        # WHEN they are checked
        actual_problems = check_environment_variables(given_env)

        # THEN there are no problems
        self.assertEqual([], actual_problems)

    def test_does_not_check_empty_optional_settings(self):
        # GIVEN settings where every checked setting is empty
        given_env = {key: "" for key in _valid_env()}

        # WHEN they are checked
        actual_problems = check_environment_variables(given_env)

        # THEN there are no problems, the template decides which settings are required
        self.assertEqual([], actual_problems)

    def test_does_not_check_optional_settings_the_deployment_treats_as_unset(self):
        for given_value in ["None", "NONE", "null", "Null", "  "]:
            with self.subTest(given_value=given_value):
                # GIVEN every optional flag and JSON setting set to a value the deployment treats as unset
                given_env = _valid_env(**{key: given_value for key in ["FRONTEND_ENABLE_METRICS", "FRONTEND_ENABLE_SENTRY", *JSON_SETTINGS]})

                # WHEN the settings are checked
                actual_problems = check_environment_variables(given_env)

                # THEN there are no problems
                self.assertEqual([], actual_problems)

    def test_reports_required_flags_set_to_none(self):
        for given_setting in ["BACKEND_ENABLE_METRICS", "BACKEND_ENABLE_SENTRY"]:
            with self.subTest(given_setting=given_setting):
                # GIVEN a required backend flag set to None, which the deployment passes on as it is
                given_env = _valid_env(**{given_setting: "None"})

                # WHEN the settings are checked
                actual_problems = check_environment_variables(given_env)

                # THEN the flag is reported
                self.assert_one_problem_about(given_setting, actual_problems)

    def test_reports_spaces_around_values_the_applications_compare_exactly(self):
        given_cases = {"BACKEND_ENABLE_METRICS": "True ", "BACKEND_ENABLE_SENTRY": " True",
                       "DEFAULT_COUNTRY_OF_USER": "Kenya ", "FRONTEND_DEFAULT_LOCALE": " en-GB"}
        for given_setting, given_value in given_cases.items():
            with self.subTest(given_setting=given_setting):
                # GIVEN a required setting with spaces around its value, which the deployment passes on as it is
                given_env = _valid_env(**{given_setting: given_value})

                # WHEN the settings are checked
                actual_problems = check_environment_variables(given_env)

                # THEN the setting is reported for its spaces
                self.assertEqual([f"{given_setting} has spaces around its value, which the applications do not remove."],
                                 actual_problems)

    def test_reports_json_null_where_an_object_or_a_list_is_required(self):
        for given_setting in ["BACKEND_LANGUAGE_CONFIG", "FRONTEND_SUPPORTED_LOCALES"]:
            with self.subTest(given_setting=given_setting):
                # GIVEN a required JSON setting set to JSON null
                given_env = _valid_env(**{given_setting: "null"})

                # WHEN the settings are checked
                actual_problems = check_environment_variables(given_env)

                # THEN the setting is reported
                self.assert_one_problem_about(given_setting, actual_problems)

    def test_accepts_every_supported_country_by_value_or_name_in_any_case(self):
        for given_country in [*SUPPORTED_COUNTRIES, "south_africa", "SOUTH AFRICA", "kenya"]:
            with self.subTest(given_country=given_country):
                # GIVEN a supported country, written as its value or its name
                given_env = _valid_env(DEFAULT_COUNTRY_OF_USER=given_country)

                # WHEN the settings are checked
                actual_problems = check_environment_variables(given_env)

                # THEN there are no problems
                self.assertEqual([], actual_problems)
                # AND no warnings
                self.assertEqual([], warn_about_environment_variables(given_env))

    def test_warns_about_a_country_the_backend_does_not_know_without_stopping_the_deployment(self):
        # GIVEN a partner in a country the backend does not know yet
        given_env = _valid_env(DEFAULT_COUNTRY_OF_USER="Mexico")

        # WHEN the settings are checked
        actual_problems = check_environment_variables(given_env)
        actual_warnings = warn_about_environment_variables(given_env)

        # THEN there are no problems, so the deployment carries on
        self.assertEqual([], actual_problems)
        # AND one warning says the backend uses neutral content, with the countries it knows
        self.assertEqual(1, len(actual_warnings), actual_warnings)
        self.assertTrue(actual_warnings[0].startswith("DEFAULT_COUNTRY_OF_USER is not one of the countries the backend knows"))
        self.assertIn("runs as Unspecified: what depends on the country is neutral", actual_warnings[0])
        # AND it points to the region context setting, which a conversation flow uses instead
        self.assertIn("BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID", actual_warnings[0])
        self.assertIn("Kenya", actual_warnings[0])
        # AND the warning does not quote the value
        self.assertNotIn("Mexico", actual_warnings[0])

    def test_warns_when_a_conversation_flow_would_use_the_kenyan_region_context_outside_kenya(self):
        for given_region_context in ["", "kenya_en"]:
            with self.subTest(given_region_context=given_region_context):
                # GIVEN a conversation flow in a deployment outside Kenya, with the Kenyan region context or none
                given_env = _valid_env(DEFAULT_COUNTRY_OF_USER="Zambia", BACKEND_CONVERSATION_FLOW_ID="compass_lite",
                                       BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID=given_region_context)

                # WHEN the settings are checked
                actual_problems = check_environment_variables(given_env)
                actual_warnings = warn_about_environment_variables(given_env)

                # THEN the deployment carries on
                self.assertEqual([], actual_problems)
                # AND one warning names the region context in use and the setting that changes it
                self.assertEqual(1, len(actual_warnings), actual_warnings)
                self.assertIn("Kenyan region context kenya_en", actual_warnings[0])
                self.assertIn("Set BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID", actual_warnings[0])

    def test_warns_about_both_a_new_country_and_the_kenyan_region_context(self):
        # GIVEN a partner in a new country that runs a conversation flow without a region context
        given_env = _valid_env(DEFAULT_COUNTRY_OF_USER="Mexico", BACKEND_CONVERSATION_FLOW_ID="compass_lite")

        # WHEN the settings are checked for warnings
        actual_warnings = warn_about_environment_variables(given_env)

        # THEN there is a warning about the country and one about the region context
        self.assertEqual(2, len(actual_warnings), actual_warnings)
        self.assertTrue(actual_warnings[0].startswith("DEFAULT_COUNTRY_OF_USER"))
        self.assertTrue(actual_warnings[1].startswith("BACKEND_CONVERSATION_FLOW_ID"))

    def test_does_not_warn_about_the_region_context_when_it_fits(self):
        given_cases = {
            "the legacy flow, which uses no region context": {"DEFAULT_COUNTRY_OF_USER": "Mexico"},
            "a conversation flow in Kenya": {"DEFAULT_COUNTRY_OF_USER": "Kenya", "BACKEND_CONVERSATION_FLOW_ID": "compass_lite"},
            "a conversation flow with another region context": {"DEFAULT_COUNTRY_OF_USER": "Zambia",
                                                                "BACKEND_CONVERSATION_FLOW_ID": "compass_lite",
                                                                "BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID": "zambia_en"},
        }
        for given_case, given_overrides in given_cases.items():
            with self.subTest(given_case=given_case):
                # GIVEN settings where the region context fits the deployment
                given_env = _valid_env(**given_overrides)

                # WHEN the settings are checked for warnings
                actual_warnings = warn_about_environment_variables(given_env)

                # THEN there is no warning about the region context
                self.assertFalse(any(w.startswith("BACKEND_CONVERSATION_FLOW_ID") for w in actual_warnings), actual_warnings)

    def test_default_region_context_matches_the_backend(self):
        # GIVEN the backend's default region context
        app_config = (REPO_ROOT / "backend/app/app_config.py").read_text(encoding="utf-8")

        # THEN it is the one the warning names
        self.assertIn(f'DEFAULT_CONVERSATION_FLOW_REGION_CONTEXT_ID = "{DEFAULT_REGION_CONTEXT_ID}"', app_config)

    def test_does_not_warn_without_a_country(self):
        # GIVEN no country, which the template reports as missing
        given_env = _valid_env(DEFAULT_COUNTRY_OF_USER="")

        # WHEN the settings are checked for warnings
        actual_warnings = warn_about_environment_variables(given_env)

        # THEN there are none
        self.assertEqual([], actual_warnings)

    def test_reports_a_flag_that_is_not_true_or_false(self):
        for given_setting in BOOLEAN_SETTINGS:
            with self.subTest(given_setting=given_setting):
                # GIVEN a flag that is neither true nor false
                given_env = _valid_env(**{given_setting: "yes"})

                # WHEN the settings are checked
                actual_problems = check_environment_variables(given_env)

                # THEN the flag is reported
                self.assert_one_problem_about(given_setting, actual_problems)

    def test_reports_a_backend_sentry_flag_the_backend_would_not_turn_on(self):
        # GIVEN BACKEND_ENABLE_SENTRY in lower case, which the backend does not read as True
        given_env = _valid_env(BACKEND_ENABLE_SENTRY="true")

        # WHEN the settings are checked
        actual_problems = check_environment_variables(given_env)

        # THEN the flag is reported
        self.assert_one_problem_about("BACKEND_ENABLE_SENTRY", actual_problems)

    def test_reports_invalid_json_with_its_position_but_not_its_value(self):
        for given_setting in JSON_SETTINGS:
            with self.subTest(given_setting=given_setting):
                # GIVEN a JSON setting with invalid JSON that contains a secret
                given_env = _valid_env(**{given_setting: '{"key": "' + GIVEN_SECRET + '",}'})

                # WHEN the settings are checked
                actual_problems = check_environment_variables(given_env)

                # THEN the setting is reported with the position of the error
                self.assert_one_problem_about(given_setting, actual_problems)
                self.assertIn("is not valid JSON (line 1, column", actual_problems[0])
                # AND the value is not quoted
                self.assertNotIn(GIVEN_SECRET, actual_problems[0])

    def test_reports_problems_in_the_backend_language_config(self):
        given_cases = {
            "invalid JSON": "{",
            "not an object": "[]",
            "an unsupported default locale": json.dumps({"default_locale": "fr-FR",
                                                         "available_locales": [{"locale": "en-GB", "date_format": "DD/MM/YYYY"}]}),
            "no available locales": json.dumps({"default_locale": "en-GB", "available_locales": []}),
            "an unsupported available locale": json.dumps({"default_locale": "en-GB", "available_locales": [
                {"locale": "en-GB", "date_format": "DD/MM/YYYY"}, {"locale": "ny-ZM", "date_format": "DD/MM/YYYY"}]}),
            "a wrong date format": json.dumps({"default_locale": "en-GB",
                                               "available_locales": [{"locale": "en-GB", "date_format": "MM/MM/YYYY"}]}),
            "a default locale that is not available": json.dumps({"default_locale": "en-US",
                                                                  "available_locales": [{"locale": "en-GB", "date_format": "DD/MM/YYYY"}]}),
        }
        for given_case, given_config in given_cases.items():
            with self.subTest(given_case=given_case):
                # GIVEN a backend language config with a problem
                given_env = _valid_env(BACKEND_LANGUAGE_CONFIG=given_config)

                # WHEN the settings are checked
                actual_problems = check_environment_variables(given_env)

                # THEN the language config is reported
                self.assert_one_problem_about("BACKEND_LANGUAGE_CONFIG", actual_problems)

    def test_reports_unsupported_frontend_locales(self):
        given_cases = {
            "FRONTEND_DEFAULT_LOCALE": {"FRONTEND_DEFAULT_LOCALE": "fr-FR"},
            "FRONTEND_SUPPORTED_LOCALES[1]": {"FRONTEND_SUPPORTED_LOCALES": '["en-GB", "fr-FR"]'},
            "FRONTEND_SUPPORTED_LOCALES must": {"FRONTEND_SUPPORTED_LOCALES": "[]"},
            "FRONTEND_SUPPORTED_LOCALES is not valid JSON": {"FRONTEND_SUPPORTED_LOCALES": "en-GB"},
        }
        for given_expected_start, given_overrides in given_cases.items():
            with self.subTest(given_expected_start=given_expected_start):
                # GIVEN frontend locale settings with a problem
                given_env = _valid_env(**given_overrides)

                # WHEN the settings are checked
                actual_problems = check_environment_variables(given_env)

                # THEN the locale setting is reported
                self.assert_one_problem_about(given_expected_start, actual_problems)

    def test_accepts_a_complete_telegram_bot_configuration(self):
        # GIVEN channels and the Telegram bot enabled, with a token and a webhook secret
        given_env = _valid_env(BACKEND_ENABLE_CHANNELS="true", BACKEND_ENABLE_TELEGRAM_BOT="true",
                               BACKEND_TELEGRAM_BOT_TOKEN="123:made-up-token", BACKEND_TELEGRAM_WEBHOOK_SECRET="made_up-secret")

        # WHEN the settings are checked
        actual_problems = check_environment_variables(given_env)

        # THEN there are no problems
        self.assertEqual([], actual_problems)

    def test_reports_every_missing_telegram_bot_setting(self):
        # GIVEN the Telegram bot enabled without channels, a token or a webhook secret
        given_env = _valid_env(BACKEND_ENABLE_TELEGRAM_BOT="true")

        # WHEN the settings are checked
        actual_problems = check_environment_variables(given_env)

        # THEN the three missing settings are reported
        self.assertEqual(3, len(actual_problems), actual_problems)
        self.assertTrue(actual_problems[0].startswith("BACKEND_ENABLE_TELEGRAM_BOT is true, so BACKEND_ENABLE_CHANNELS"))
        self.assertTrue(actual_problems[1].startswith("BACKEND_TELEGRAM_BOT_TOKEN"))
        self.assertTrue(actual_problems[2].startswith("BACKEND_TELEGRAM_WEBHOOK_SECRET"))


class TestSupportedValuesMatchTheApplications(unittest.TestCase):
    """
    The supported values are copied from the applications, so that the checks run without their code.
    These tests fail when the applications change and the copies do not.
    """

    @staticmethod
    def _enum_values(python_file: Path, enum_name: str) -> list[str]:
        tree = ast.parse(python_file.read_text(encoding="utf-8"))
        enum_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == enum_name)
        return [statement.value.value for statement in enum_class.body
                if isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Constant)]

    def test_countries_match_the_backend(self):
        # GIVEN the countries of the backend
        backend_countries = self._enum_values(REPO_ROOT / "backend/app/countries.py", "Country")

        # THEN the supported countries are the same
        self.assertCountEqual(backend_countries, SUPPORTED_COUNTRIES)

    def test_backend_locales_match_the_backend(self):
        # GIVEN the locales of the backend
        backend_locales = self._enum_values(REPO_ROOT / "backend/app/i18n/types.py", "Locale")

        # THEN the backend locales are the same
        self.assertCountEqual(backend_locales, BACKEND_LOCALES)

    def test_frontend_locales_match_the_frontend(self):
        # GIVEN the locales the frontend supports
        constants = (REPO_ROOT / "frontend/src/i18n/constants.ts").read_text(encoding="utf-8")
        locale_values = dict(re.findall(r'^\s*([A-Z_]+)\s*=\s*"([^"]+)"', constants.split("export enum Locale", 1)[1].split("}", 1)[0], re.MULTILINE))
        supported_names = re.findall(r"Locale\.([A-Z_]+)", constants.split("export const SupportedLocales", 1)[1].split("= [", 1)[1].split("]", 1)[0])

        # THEN the frontend locales are the same
        self.assertCountEqual([locale_values[name] for name in supported_names], FRONTEND_LOCALES)

    def test_checked_settings_are_in_the_env_template(self):
        # GIVEN the names of the settings in the env template
        template = (REPO_ROOT / "iac/templates/env.template").read_text(encoding="utf-8")
        template_keys = set(re.findall(r"^([A-Z0-9_]+)=", template, re.MULTILINE))

        # THEN every setting the checks name is in the template
        self.assertEqual(set(), set(BOOLEAN_SETTINGS + JSON_SETTINGS) - template_keys)


if __name__ == "__main__":
    unittest.main()
