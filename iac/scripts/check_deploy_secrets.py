#!/usr/bin/env python3
"""
Check that the GitHub Actions secrets and variables a deployment needs are set, before anything else runs.

The deploy workflow passes each secret in an environment variable of the same name. This script never prints a value:
GitHub masks secrets in the log, but not the parts of a secret that a message could quote.

Usage: check_deploy_secrets.py --env-type <dev|test|prod>
"""

import argparse
import json
import os
import sys
from typing import Mapping, Optional

# Used by every deployment, see .github/workflows/deploy.yml.
COMMON_SECRETS = [
    "PULUMI_ACCESS_TOKEN",
    "AWS_DNS_UPDATE_ACCESS_KEY",
    "AWS_DNS_UPDATE_SECRET_ACCESS_KEY",
]
COMMON_VARIABLES = ["REALM_NAME"]

# Production deployments use the upper environments' service account, every other deployment the lower one.
UPPER_ENVS_SERVICE_ACCOUNT = "GCP_UPPER_ENVS_SERVICE_ACCOUNT_JSON"
LOWER_ENVS_SERVICE_ACCOUNT = "GCP_LOWER_ENVS_SERVICE_ACCOUNT_JSON"


def service_account_secret_for(env_type: Optional[str]) -> str:
    return UPPER_ENVS_SERVICE_ACCOUNT if env_type == "prod" else LOWER_ENVS_SERVICE_ACCOUNT


def find_missing_deploy_secrets(*, env_type: Optional[str], env: Mapping[str, str]) -> list[str]:
    """
    :return: one problem per missing or malformed secret or variable, naming it and saying why.
    """
    problems: list[str] = []

    def is_set(name: str) -> bool:
        return bool((env.get(name) or "").strip())

    service_account = service_account_secret_for(env_type)
    for name in [service_account, *COMMON_SECRETS]:
        if not is_set(name):
            problems.append(f"The GitHub Actions secret {name} is missing or empty.")
    for name in COMMON_VARIABLES:
        if not is_set(name):
            problems.append(f"The GitHub Actions variable {name} is missing or empty.")

    if is_set(service_account):
        try:
            key = json.loads(env[service_account])
            if not isinstance(key, dict) or key.get("type") != "service_account":
                problems.append(f"The GitHub Actions secret {service_account} is not a service account key: "
                                f"its JSON has no \"type\": \"service_account\".")
        except json.JSONDecodeError:
            problems.append(f"The GitHub Actions secret {service_account} is not valid JSON. "
                            f"It must be the JSON key file of a Google Cloud service account.")
    return problems


def _main() -> int:
    parser = argparse.ArgumentParser(description="Check the secrets and variables a deployment needs.")
    parser.add_argument("--env-type", type=str, default="", help="The environment type to deploy: dev, test or prod.")
    args = parser.parse_args()

    problems = find_missing_deploy_secrets(env_type=args.env_type.strip(), env=os.environ)
    for problem in problems:
        print(f"::error::{problem}")
    if problems:
        print(f"error: {len(problems)} required secret(s) or variable(s) failed the checks. "
              f"Add them in the repository's GitHub Actions settings and run the deployment again. Nothing was deployed.")
        return 1

    print("info: All the secrets and variables the deployment needs are set.")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
