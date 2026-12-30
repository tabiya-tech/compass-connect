"""
Tests of check_deploy_secrets.py. Run from the iac directory: python3 -m unittest discover -s scripts -p "test_*.py"
"""
import json
import unittest

from check_deploy_secrets import find_missing_deploy_secrets

GIVEN_SERVICE_ACCOUNT_KEY = json.dumps({"type": "service_account", "project_id": "made-up-project",
                                        "private_key": "made-up-private-key"})


def _all_secrets(**overrides: str) -> dict[str, str]:
    """Made-up values for every secret and variable a deployment needs, with the given overrides."""
    env = {
        "GCP_UPPER_ENVS_SERVICE_ACCOUNT_JSON": GIVEN_SERVICE_ACCOUNT_KEY,
        "GCP_LOWER_ENVS_SERVICE_ACCOUNT_JSON": GIVEN_SERVICE_ACCOUNT_KEY,
        "PULUMI_ACCESS_TOKEN": "made-up-pulumi-token",
        "AWS_DNS_UPDATE_ACCESS_KEY": "made-up-access-key",
        "AWS_DNS_UPDATE_SECRET_ACCESS_KEY": "made-up-secret-key",
        "REALM_NAME": "made-up-realm",
    }
    env.update(overrides)
    return env


class TestFindMissingDeploySecrets(unittest.TestCase):
    def test_reports_nothing_when_every_secret_is_set(self):
        for given_env_type in ["dev", "test", "prod", ""]:
            with self.subTest(given_env_type=given_env_type):
                # WHEN the secrets are checked for an environment type with every secret set
                actual_problems = find_missing_deploy_secrets(env_type=given_env_type, env=_all_secrets())

                # THEN there are no problems
                self.assertEqual([], actual_problems)

    def test_reports_every_missing_secret_and_variable(self):
        # GIVEN no secrets or variables at all
        given_env = {}

        # WHEN they are checked for a dev deployment
        actual_problems = find_missing_deploy_secrets(env_type="dev", env=given_env)

        # THEN every secret and variable a dev deployment needs is reported by name
        self.assertEqual([
            "The GitHub Actions secret GCP_LOWER_ENVS_SERVICE_ACCOUNT_JSON is missing or empty.",
            "The GitHub Actions secret PULUMI_ACCESS_TOKEN is missing or empty.",
            "The GitHub Actions secret AWS_DNS_UPDATE_ACCESS_KEY is missing or empty.",
            "The GitHub Actions secret AWS_DNS_UPDATE_SECRET_ACCESS_KEY is missing or empty.",
            "The GitHub Actions variable REALM_NAME is missing or empty.",
        ], actual_problems)

    def test_production_needs_the_upper_environments_service_account(self):
        # GIVEN the lower environments' service account but not the upper one
        given_env = _all_secrets(GCP_UPPER_ENVS_SERVICE_ACCOUNT_JSON="")

        # WHEN the secrets are checked for a production deployment
        actual_problems = find_missing_deploy_secrets(env_type="prod", env=given_env)

        # THEN the upper environments' service account is reported, the lower one is not used instead
        self.assertEqual(["The GitHub Actions secret GCP_UPPER_ENVS_SERVICE_ACCOUNT_JSON is missing or empty."],
                         actual_problems)

    def test_other_environments_do_not_need_the_upper_environments_service_account(self):
        # GIVEN no upper environments' service account
        given_env = _all_secrets(GCP_UPPER_ENVS_SERVICE_ACCOUNT_JSON="")

        # WHEN the secrets are checked for a test deployment
        actual_problems = find_missing_deploy_secrets(env_type="test", env=given_env)

        # THEN there are no problems
        self.assertEqual([], actual_problems)

    def test_reports_a_service_account_secret_that_is_not_a_service_account_key(self):
        given_cases = {"not JSON": "made-up-secret-value-1234", "not a service account": '{"type": "authorized_user"}'}
        for given_case, given_value in given_cases.items():
            with self.subTest(given_case=given_case):
                # GIVEN a service account secret that is not a service account key
                given_env = _all_secrets(GCP_LOWER_ENVS_SERVICE_ACCOUNT_JSON=given_value)

                # WHEN the secrets are checked for a dev deployment
                actual_problems = find_missing_deploy_secrets(env_type="dev", env=given_env)

                # THEN the secret is reported by name, without its value
                self.assertEqual(1, len(actual_problems), actual_problems)
                self.assertIn("GCP_LOWER_ENVS_SERVICE_ACCOUNT_JSON", actual_problems[0])
                self.assertNotIn(given_value, actual_problems[0])


if __name__ == "__main__":
    unittest.main()
