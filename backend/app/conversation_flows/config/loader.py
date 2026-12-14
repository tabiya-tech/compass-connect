"""
Load spec YAML files, validate them and hash their raw bytes.

Specs are found by ID: ``<specs_dir>/<kind dir>/<id>.yaml``, and the ``id`` inside the file must equal
the file stem. The SHA-256 of the raw file bytes is kept next to each config so a session can pin the
exact spec it started with.

Loaded bundles are cached for the life of the process. A changed spec file is picked up after a restart
(a deploy), or after ``clear_spec_cache()`` in tests.
"""
import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Generic, TypeVar

import yaml
from pydantic import BaseModel, ValidationError

from app.conversation_flows.config.schemas import (
    SPEC_ID_PATTERN,
    ExperienceTypesConfig,
    FlowConfig,
    FlowSpecError,
    RegionContextConfig,
)
from app.conversation_flows.config.validation import validate_flow_against_experience_types

SPECS_DIR = Path(__file__).parent.parent / "specs"
"""The specs bundled with the app."""

SPEC_FILE_SUFFIX = ".yaml"

FLOWS_DIR_NAME = "flows"
EXPERIENCE_TYPES_DIR_NAME = "experience_types"
REGION_CONTEXTS_DIR_NAME = "region_contexts"

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class LoadedSpec(Generic[T]):
    """A validated spec and the SHA-256 hex digest of the file it was read from."""
    config: T
    hash: str


@dataclass(frozen=True)
class FlowBundle:
    """A flow and the experience types and region context it runs with."""
    flow: LoadedSpec[FlowConfig]
    experience_types: LoadedSpec[ExperienceTypesConfig]
    region_context: LoadedSpec[RegionContextConfig]


def load_spec(path: Path, model: type[T]) -> LoadedSpec[T]:
    """
    Read one spec file, validate it against ``model`` and hash its raw bytes.

    :raises FlowSpecError: when the file is missing, is not valid YAML, does not match ``model``,
        or its ``id`` does not equal its file stem.
    """
    try:
        raw = path.read_bytes()
    except OSError as e:
        raise FlowSpecError(f"cannot read spec file {path}: {e}") from e

    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as e:
        raise FlowSpecError(f"spec file {path} is not valid YAML: {e}") from e
    if not isinstance(data, dict):
        raise FlowSpecError(f"spec file {path} must contain a YAML mapping, got {type(data).__name__}")

    try:
        config = model.model_validate(data)
    except ValidationError as e:
        raise FlowSpecError(f"spec file {path} is not a valid {model.__name__}:\n{e}") from e

    spec_id = getattr(config, "id")
    if spec_id != path.stem:
        raise FlowSpecError(f"spec file {path} declares id '{spec_id}', which must equal its file name '{path.stem}'")

    return LoadedSpec(config=config, hash=hashlib.sha256(raw).hexdigest())


def load_flow_bundle(flow_id: str, region_context_id: str, *, specs_dir: Path = SPECS_DIR) -> FlowBundle:
    """
    Load a flow, the experience types it uses and a region context, and check that they fit together.

    :param flow_id: ID of a file in ``<specs_dir>/flows/``.
    :param region_context_id: ID of a file in ``<specs_dir>/region_contexts/``.
    :param specs_dir: Root of the specs. Tests and evaluations pass a temporary folder.
    :raises FlowSpecError: when a spec is missing or invalid, or the flow refers to experience types that do not exist.
    """
    return _load_flow_bundle_cached(flow_id, region_context_id, specs_dir)


def list_flow_ids(*, specs_dir: Path = SPECS_DIR) -> list[str]:
    """The IDs of every flow in ``<specs_dir>/flows/``, sorted."""
    flows_dir = specs_dir / FLOWS_DIR_NAME
    if not flows_dir.is_dir():
        return []
    return sorted(path.stem for path in flows_dir.glob(f"*{SPEC_FILE_SUFFIX}") if path.is_file())


def clear_spec_cache() -> None:
    """Forget every loaded bundle, so the next load reads the files again."""
    _load_flow_bundle_cached.cache_clear()


@lru_cache(maxsize=32)
def _load_flow_bundle_cached(flow_id: str, region_context_id: str, specs_dir: Path) -> FlowBundle:
    flow = load_spec(_spec_path(specs_dir, FLOWS_DIR_NAME, flow_id, "flow"), FlowConfig)
    experience_types = load_spec(
        _spec_path(specs_dir, EXPERIENCE_TYPES_DIR_NAME, flow.config.experience_types, "experience types"),
        ExperienceTypesConfig)
    region_context = load_spec(
        _spec_path(specs_dir, REGION_CONTEXTS_DIR_NAME, region_context_id, "region context"),
        RegionContextConfig)

    validate_flow_against_experience_types(flow.config, experience_types.config)

    return FlowBundle(flow=flow, experience_types=experience_types, region_context=region_context)


def _spec_path(specs_dir: Path, kind_dir_name: str, spec_id: str, kind_label: str) -> Path:
    if not re.fullmatch(SPEC_ID_PATTERN, spec_id):
        raise FlowSpecError(f"invalid {kind_label} id {spec_id!r}: ids must match {SPEC_ID_PATTERN}")
    path = specs_dir / kind_dir_name / f"{spec_id}{SPEC_FILE_SUFFIX}"
    if not path.is_file():
        available = sorted(p.stem for p in (specs_dir / kind_dir_name).glob(f"*{SPEC_FILE_SUFFIX}"))
        raise FlowSpecError(f"unknown {kind_label} id '{spec_id}': no file {path} (available: {available})")
    return path
