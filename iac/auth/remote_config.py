"""
Custom Pulumi resource for Firebase Remote Config parameters.

pulumi-gcp has no Remote Config resource, so this one talks to the Remote Config REST API directly:
https://firebase.google.com/docs/reference/remote-config/rest/v1/projects/getRemoteConfig

It only manages the parameters it is given. Everything else in the project's template (parameters, conditions,
and the A/B Testing experiments created in the console) is left as it is: on every change the live template is
read, our parameters are merged in, and it is written back using its etag, so concurrent edits are not overwritten.
"""

from dataclasses import dataclass
from typing import Any, Dict, Optional

import google.auth
import pulumi
from google.auth.transport.requests import AuthorizedSession
from pulumi.dynamic import CheckFailure, CheckResult, CreateResult, DiffResult, Resource, ResourceProvider, UpdateResult

_SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]


@dataclass(frozen=True)
class RemoteConfigParameterArgs:
    """
    A Remote Config parameter.
    @see: https://firebase.google.com/docs/reference/remote-config/rest/v1/RemoteConfig#remoteconfigparameter
    """
    default_value: str
    description: Optional[str] = None
    value_type: str = "STRING"

    def to_dict(self) -> dict[str, Any]:
        return {"default_value": self.default_value, "description": self.description, "value_type": self.value_type}


def _to_api_parameter(parameter: dict[str, Any]) -> dict[str, Any]:
    api_parameter = {"defaultValue": {"value": parameter["default_value"]}, "valueType": parameter["value_type"]}
    if parameter.get("description"):
        api_parameter["description"] = parameter["description"]
    return api_parameter


def _template_url(project: str) -> str:
    return f"https://firebaseremoteconfig.googleapis.com/v1/projects/{project}/remoteConfig"


def _session(project: str) -> AuthorizedSession:
    credentials, _ = google.auth.default(scopes=_SCOPES)
    session = AuthorizedSession(credentials)
    # Firebase APIs need a quota project when called with user credentials
    session.headers["x-goog-user-project"] = project
    return session


def _update_template(project: str, *, upsert: dict[str, dict[str, Any]], remove: list[str]) -> None:
    """
    Read the live template, upsert/remove the given parameters, and write it back (guarded by the template's etag).
    """
    session = _session(project)
    url = _template_url(project)

    response = session.get(url)
    if response.status_code == 404:
        # no template was ever published in this project: start from an empty one
        etag, template = "*", {}
    else:
        response.raise_for_status()
        etag = response.headers["ETag"]
        template = response.json()

    parameters = template.setdefault("parameters", {})
    for key in remove:
        parameters.pop(key, None)
    for key, parameter in upsert.items():
        # merge into the existing parameter, so what was added in the console (conditional values, and the
        # experiment/rollout/personalization values) is kept: dropping an experiment value stops the experiment.
        parameters[key] = {**parameters.get(key, {}), **_to_api_parameter(parameter)}

    # the version is read-only, sending it back is rejected
    template.pop("version", None)

    response = session.put(url, json=template, headers={"If-Match": etag, "Content-Type": "application/json; UTF8"})
    if not response.ok:
        raise RuntimeError(f"Failed to update the Remote Config template of {project}: "
                           f"{response.status_code} {response.text}")


class RemoteConfigParametersProvider(ResourceProvider):
    def check(self, _olds: Dict[str, Any], news: Dict[str, Any]) -> CheckResult:
        failures = []
        if not news.get("project"):
            failures.append(CheckFailure("project", "project is required"))
        for key, parameter in (news.get("parameters") or {}).items():
            if parameter.get("default_value") is None:
                failures.append(CheckFailure("parameters", f"parameter '{key}' needs a default_value"))
        return CheckResult(news, failures)

    def create(self, props: Dict[str, Any]) -> CreateResult:
        pulumi.info(f"Creating the Remote Config parameters: {list(props['parameters'])}")
        _update_template(props["project"], upsert=props["parameters"], remove=[])
        return CreateResult(id_=f"{props['project']}/remote-config", outs=props)

    def diff(self, _id: str, olds: Dict[str, Any], news: Dict[str, Any]) -> DiffResult:
        if olds.get("project") != news.get("project"):
            return DiffResult(changes=True, replaces=["project"], delete_before_replace=True)
        return DiffResult(changes=olds.get("parameters") != news.get("parameters"))

    def update(self, _id: str, olds: Dict[str, Any], news: Dict[str, Any]) -> UpdateResult:
        removed = [key for key in olds.get("parameters", {}) if key not in news["parameters"]]
        pulumi.info(f"Updating the Remote Config parameters: {list(news['parameters'])}, removing: {removed}")
        _update_template(news["project"], upsert=news["parameters"], remove=removed)
        return UpdateResult(outs=news)

    def delete(self, _id: str, props: Dict[str, Any]) -> None:
        pulumi.info(f"Removing the Remote Config parameters: {list(props['parameters'])}")
        _update_template(props["project"], upsert={}, remove=list(props["parameters"]))


class RemoteConfigParameters(Resource):
    """
    A set of Firebase Remote Config parameters with their default values.

    Only the defaults live here. Variants and splits are managed by the A/B Testing experiments in the Firebase console,
    which have no public API.
    """

    parameters: pulumi.Output[dict]

    def __init__(self, name: str, *, project: pulumi.Input[str], parameters: dict[str, RemoteConfigParameterArgs],
                 opts: Optional[pulumi.ResourceOptions] = None):
        props = {
            "project": project,
            "parameters": {key: parameter.to_dict() for key, parameter in parameters.items()},
        }
        super().__init__(RemoteConfigParametersProvider(), name=name, props=props, opts=opts)
