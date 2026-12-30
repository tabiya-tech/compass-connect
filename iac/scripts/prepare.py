#!/usr/bin/env python3

import io
import os
import sys
import uuid
import datetime
from dataclasses import dataclass
from textwrap import dedent

import yaml
import argparse

from dotenv import dotenv_values


# Determine the absolute path to the 'iac' directory
iac_folder = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
# Add this directory to sys.path,
# so that we can import the iac/lib module when we run pulumi from withing the iac/scripts directory.
sys.path.insert(0, iac_folder)

from frontend.prepare_frontend import download_frontend_bundle
from admin_frontend.prepare_admin_frontend import download_admin_frontend_bundle

from environment.env_types import EnvironmentTypes
from _iac_types import IaCModules, Environment, StackConfigs, Secret
from scripts.formatters import construct_artifacts_version
from lib import get_pulumi_stack_outputs, MAIN_SECRET_VERSION, construct_artifacts_dir, \
    download_generic_artifacts_file, get_file_as_string, Version
from _common import add_select_environments_arguments, write_config_to_pulumi_yaml_file, \
    get_environment_stack_configurations, get_environment_environment_variables, find_environments
from scripts.settings_checks import find_template_mismatches, find_keys_not_in_template, check_environment_variables, \
    warn_about_environment_variables


base_templates_dir = os.path.join(iac_folder, "templates")
templates_dir = os.path.join(iac_folder, "scripts", "_tmp")


def _download_templates(*,
                        realm_name: str,
                        deployment_number: str,
                        version: Version) -> None:
    """
    Download the templates necessary for this configuration.
    """
    formatted_artifacts_version = construct_artifacts_version(
        git_branch_name=version.git_branch_name,
        git_sha=version.git_sha
    )

    realm_outputs = get_pulumi_stack_outputs(stack_name=realm_name, module="realm")
    realm_generic_repository = realm_outputs["generic_repository"].value

    current_templates_dir = construct_artifacts_dir(
        deployment_number=deployment_number,
        fully_qualified_version=formatted_artifacts_version)

    # artifacts dir, the folder to store the templates files.
    artifacts_destination_dir = os.path.join(templates_dir, current_templates_dir)
    os.makedirs(artifacts_destination_dir, exist_ok=False)

    download_generic_artifacts_file(
        repository=realm_generic_repository,
        output_dir=artifacts_destination_dir,
        version=formatted_artifacts_version,
        file_name="env.template",
    )

    download_generic_artifacts_file(
        repository=realm_generic_repository,
        output_dir=artifacts_destination_dir,
        version=formatted_artifacts_version,
        file_name="stack_config.template.yaml",
    )


def _download_artifacts_and_config(_realm_name: str, _artifacts_version: Version, _deployment_number: str):
    """
    Download the necessary configurations and artifacts.
    """

    _download_templates(
        realm_name=_realm_name,
        version=_artifacts_version,
        deployment_number=_deployment_number)

    download_frontend_bundle(
        realm_name=_realm_name,
        artifacts_version=_artifacts_version,
        deployment_number=_deployment_number
    )

    download_admin_frontend_bundle(
        realm_name=_realm_name,
        artifacts_version=_artifacts_version,
        deployment_number=_deployment_number
    )


@dataclass(frozen=True)
class _EnvironmentSettings:
    """
    The settings of an environment, downloaded once, so that the deployment is prepared with the settings that were checked.
    """
    stack_configs_secret: Secret
    env_vars_secret: Secret


def _download_environment_settings(environment: Environment, artifacts_version: Version) -> _EnvironmentSettings:
    return _EnvironmentSettings(
        stack_configs_secret=get_environment_stack_configurations(environment.stack_name, artifacts_version),
        env_vars_secret=get_environment_environment_variables(environment.stack_name, artifacts_version),
    )


def _prepare_env_file(
        stack_name: str,
        deployment_run_number: str,
        artifacts_version: Version,
        settings: _EnvironmentSettings):
    env_file_content_secret = settings.env_vars_secret
    stack_configs_secret = settings.stack_configs_secret

    # add environment variables to prepare the deployment.
    env_file_content = env_file_content_secret.value
    env_file_content += dedent(f'''\n
        ######################
        # Added by prepare.py
        ######################
        TARGET_GIT_BRANCH_NAME={artifacts_version.git_branch_name}
        TARGET_GIT_SHA={artifacts_version.git_sha}
        DEPLOYMENT_RUN_NUMBER={deployment_run_number}
        
        # Configurations used details.
        PREPARE_TIME={datetime.datetime.now(tz=datetime.timezone.utc).isoformat()}
        ENV_VARS_SECRETS_PATH={env_file_content_secret.name}
        STACK_CONFIG_SECRET_PATH={stack_configs_secret.name}
        ''')
    env_file_path = os.path.join(iac_folder, f".env.{stack_name}")
    with open(env_file_path, "w", encoding="utf-8") as file:
        file.write(env_file_content)

    print(f"Environment vars written to file: {env_file_path}")

    return env_file_path


def _warn_about_keys_not_in_template(*, template: dict, actual_cfg: dict, parent: str) -> None:
    for path in find_keys_not_in_template(template=template, actual_cfg=actual_cfg, parent=parent):
        print(f"Warning: {path} is not in the template configuration.")


def _check_environment_settings(*, environment: Environment, settings: _EnvironmentSettings) -> list[str]:
    """
    Check the stack config and the environment variables of an environment against the templates,
    and check the values of the environment variables.

    :return: the problems, each prefixed with the environment's stack name. Never contains a setting's value.
    """
    print(f"info: Checking the settings of environment: {environment.stack_name}")
    problems: list[str] = []

    stack_configs_secret = settings.stack_configs_secret
    try:
        stack_config = yaml.safe_load(stack_configs_secret.value)
    except yaml.YAMLError as e:
        # The position is safe to log, the message of the error is not: it can quote the value.
        mark = getattr(e, "problem_mark", None)
        position = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        problems.append(f"stack config ({stack_configs_secret.name}) is not valid YAML{position}.")
        stack_config = None
    else:
        if not isinstance(stack_config, dict):
            problems.append(f"stack config ({stack_configs_secret.name}) is not a YAML mapping.")
            stack_config = None
    if stack_config is not None:
        stack_config_template = yaml.safe_load(get_file_as_string(os.path.join(base_templates_dir, "stack_config.template.yaml")))
        problems.extend(find_template_mismatches(template=stack_config_template, actual_cfg=stack_config, parent="stack_config"))
        _warn_about_keys_not_in_template(template=stack_config_template, actual_cfg=stack_config, parent="stack_config")

    env_values = dotenv_values(stream=io.StringIO(settings.env_vars_secret.value))
    env_vars_template = dotenv_values(os.path.join(base_templates_dir, "env.template"))

    # Keys missing from the template are allowed: if they were not, a key added on a branch would block deployments
    # of other branches until it is merged, see find_template_mismatches.
    problems.extend(find_template_mismatches(template=env_vars_template, actual_cfg=env_values, parent="env"))
    _warn_about_keys_not_in_template(template=env_vars_template, actual_cfg=env_values, parent="env")
    problems.extend(check_environment_variables(env_values))
    for warning in warn_about_environment_variables(env_values):
        print(f"::warning::{environment.stack_name}: {warning}")

    if not problems:
        print(f"info: The settings of environment {environment.stack_name} passed all checks.")
    return [f"{environment.stack_name}: {problem}" for problem in problems]


def _prepare_environment_deployment(*,
                                    environment: Environment,
                                    deployment_run_number: str,
                                    artifacts_version: Version,
                                    settings: _EnvironmentSettings):
    """
    Prepares the deployment of an environment
     -> creating the required yaml files for the environment in the sub iac-projects,
     -> and the .env file for the environment.
    """

    print(f"info: Preparing environment: {environment.stack_name}")

    # 1. Use the configs/Environment variables that _check_environment_settings checked.
    stack_configs = StackConfigs.from_dict(environment, yaml.safe_load(settings.stack_configs_secret.value))

    _prepare_env_file(
        environment.stack_name,
        deployment_run_number,
        artifacts_version,
        settings,
    )

    # 2. Save the modules yaml configs.
    write_config_to_pulumi_yaml_file(
        stack_name=environment.stack_name,
        module=IaCModules.ENVIRONMENT,
        content=stack_configs.environment.config)

    write_config_to_pulumi_yaml_file(
        stack_name=environment.stack_name,
        module=IaCModules.DNS,
        content=stack_configs.dns)

    write_config_to_pulumi_yaml_file(
        stack_name=environment.stack_name,
        module=IaCModules.AUTH,
        content=stack_configs.auth)

    write_config_to_pulumi_yaml_file(
        stack_name=environment.stack_name,
        module=IaCModules.BACKEND,
        content=stack_configs.backend)

    write_config_to_pulumi_yaml_file(
        stack_name=environment.stack_name,
        module=IaCModules.FRONTEND,
        content=stack_configs.frontend)

    write_config_to_pulumi_yaml_file(
        stack_name=environment.stack_name,
        module=IaCModules.ADMIN_FRONTEND,
        content=stack_configs.admin_frontend)

    write_config_to_pulumi_yaml_file(
        stack_name=environment.stack_name,
        module=IaCModules.COMMON,
        content=stack_configs.common)

    print(f"Environment deployment prepared: {environment.stack_name}")


def _main(*, realm_name: str, env_name: str, env_type: EnvironmentTypes, target_git_branch: str, target_git_sha: str):
    # get all the required stacks to prepare matching the criteria.

    # Get the environments that match the selection criteria.
    targeted_environments: list[Environment] = find_environments(realm_name=realm_name,
                                                                 environment_name=env_name,
                                                                 environment_type=env_type)

    if len(targeted_environments) == 0:
        print(f"error: No environments found to prepare for the given selection criteria "
              f"environment_name: {realm_name}, environment_type: {env_name} "
              f"in realm: {env_type}")
        exit(1)

    # Download the artifacts and configurations for version to be deployed.
    target_version = Version(
        git_branch_name=target_git_branch,
        git_sha=target_git_sha
    )
    # Generate a random deployment id and store it in the environment variables.
    # This ensures the relevant artifacts and configurations are downloaded
    # and prepared for the correct deployment run, if different deployments occur concurrently,
    deployment_number = uuid.uuid4().__str__()

    # Check the settings of every targeted environment before anything is downloaded or deployed,
    # and report every problem at once, so that they can all be fixed before running the deployment again.
    print("info: Downloading the configurations and environment variables")
    settings_by_stack_name = {environment.stack_name: _download_environment_settings(environment, target_version)
                              for environment in targeted_environments}
    problems: list[str] = []
    for environment in targeted_environments:
        problems.extend(_check_environment_settings(environment=environment,
                                                    settings=settings_by_stack_name[environment.stack_name]))
    if problems:
        for problem in problems:
            print(f"::error::{problem}")
        print(f"error: {len(problems)} setting(s) failed the checks. Fix them in the environment's configurations "
              f"and run the deployment again. Nothing was deployed.")
        exit(1)

    print(f"Preparing the deployment of version: {target_version}, deployment number: {deployment_number}")
    _download_artifacts_and_config(realm_name, target_version, deployment_number)

    # 2.3 prepare the deployment of each environment in the target list.
    for environment in targeted_environments:
        _prepare_environment_deployment(
            environment=environment,
            deployment_run_number=deployment_number,
            artifacts_version=target_version,
            settings=settings_by_stack_name[environment.stack_name])


if __name__ == "__main__":
    # enable_debugger(5678)
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawTextHelpFormatter,
        description="Prepares deployment of environment(s)"
    )

    # add the arguments to select multiple environments
    # a) by realm name and environment name
    # b) by realm name and environment type.
    add_select_environments_arguments(parser=parser)

    version_group = parser.add_argument_group(
        title="Artifacts/Configuration version",
        description="- The inputs will be used to construct artifacts/config version ie: <branch-name>.<git-sha>.\n"
                    "- Where some characters have been escaped to comply to naming conventions in the artifacts "
                    "repositories and secret IDs")

    version_group.add_argument(
        "--target-git-branch",
        type=str,
        required=True,
        default=MAIN_SECRET_VERSION,
        help=f"The target branch name. Default: {MAIN_SECRET_VERSION}"
    )

    version_group.add_argument(
        "--target-git-sha",
        type=str,
        required=True,
        help="The target git sha"
    )
    args = parser.parse_args()
    _main(realm_name=args.realm_name,
          env_name=args.env_name,
          env_type=args.env_type,
          target_git_branch=args.target_git_branch,
          target_git_sha=args.target_git_sha)
