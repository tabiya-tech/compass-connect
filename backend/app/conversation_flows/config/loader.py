"""
Load spec YAML files, validate them and hash their raw bytes.

Specs are found by ID: ``<specs_dir>/<kind dir>/<id>.yaml``, and the ``id`` inside the file must equal
the file stem. The SHA-256 of the raw file bytes is kept next to each config so a session can pin the
exact spec it started with.

A deployment can add region contexts in its partner package (see ``app/partner_package.py``), in
``<partner dir>/private/conversation/region_contexts/``. Their IDs must differ from the bundled ones.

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
from app.partner_package import get_partner_dir

SPECS_DIR = Path(__file__).parent.parent / "specs"
"""The specs bundled with the app."""

SPEC_FILE_SUFFIX = ".yaml"

FLOWS_DIR_NAME = "flows"
EXPERIENCE_TYPES_DIR_NAME = "experience_types"
REGION_CONTEXTS_DIR_NAME = "region_contexts"

PARTNER_SPECS_DIR = Path("private") / "conversation"
"""The specs of a partner package, relative to its folder."""

T = TypeVar("T", bound=BaseModel)


class _UniqueKeySafeLoader(yaml.SafeLoader):  # pylint: disable=too-many-ancestors  # PyYAML's own hierarchy
    """
    ``yaml.SafeLoader`` that rejects a mapping with the same key twice, at any depth.

    Plain ``safe_load`` silently keeps the last value, so ``max_questions: 30`` followed by
    ``max_questions: 1`` would load as ``1`` with nothing to show the spec was ambiguous.
    """

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        seen: set = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping", node.start_mark,
                    f"found duplicate key {key!r}", key_node.start_mark)
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _safe_load_unique_keys(raw: bytes) -> object:
    """``yaml.safe_load``, except that a duplicate mapping key is an error."""
    loader = _UniqueKeySafeLoader(raw)
    try:
        return loader.get_single_data()
    finally:
        loader.dispose()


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
        data = _safe_load_unique_keys(raw)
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
    return _load_flow_bundle_cached(flow_id, region_context_id, specs_dir, get_partner_dir())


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
def _load_flow_bundle_cached(flow_id: str, region_context_id: str, specs_dir: Path,
                             partner_dir: Path | None) -> FlowBundle:
    flow = load_spec(_spec_path(specs_dir, FLOWS_DIR_NAME, flow_id, "flow"), FlowConfig)
    experience_types = load_spec(
        _spec_path(specs_dir, EXPERIENCE_TYPES_DIR_NAME, flow.config.experience_types, "experience types"),
        ExperienceTypesConfig)
    region_context = load_spec(
        _region_context_path(specs_dir, partner_dir, region_context_id),
        RegionContextConfig)

    validate_flow_against_experience_types(flow.config, experience_types.config)

    return FlowBundle(flow=flow, experience_types=experience_types, region_context=region_context)


def _region_context_path(specs_dir: Path, partner_dir: Path | None, region_context_id: str) -> Path:
    """
    The file of a region context: the partner package's when it has one with this ID, otherwise the bundled one.

    :raises FlowSpecError: when no file has this ID, or when both the partner package and the bundled specs have one.
        Sessions and transcripts name a region context by its ID, so one ID must never mean two files.
    """
    if partner_dir is not None:
        partner_specs_dir = partner_dir / PARTNER_SPECS_DIR
        file_name = f"{region_context_id}{SPEC_FILE_SUFFIX}"
        if (partner_specs_dir / REGION_CONTEXTS_DIR_NAME / file_name).is_file():
            if (specs_dir / REGION_CONTEXTS_DIR_NAME / file_name).is_file():
                raise FlowSpecError(f"the partner package's region context '{region_context_id}' has the id of a "
                                    f"bundled one: rename it")
            return _spec_path(partner_specs_dir, REGION_CONTEXTS_DIR_NAME, region_context_id, "region context")
    return _spec_path(specs_dir, REGION_CONTEXTS_DIR_NAME, region_context_id, "region context")


def _spec_path(specs_dir: Path, kind_dir_name: str, spec_id: str, kind_label: str) -> Path:
    if not re.fullmatch(SPEC_ID_PATTERN, spec_id):
        raise FlowSpecError(f"invalid {kind_label} id {spec_id!r}: ids must match {SPEC_ID_PATTERN}")
    path = specs_dir / kind_dir_name / f"{spec_id}{SPEC_FILE_SUFFIX}"
    if not path.is_file():
        available = sorted(p.stem for p in (specs_dir / kind_dir_name).glob(f"*{SPEC_FILE_SUFFIX}"))
        raise FlowSpecError(f"unknown {kind_label} id '{spec_id}': no file {path} (available: {available})")
    return path
