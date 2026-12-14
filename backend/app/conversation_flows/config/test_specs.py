"""
CI guard: every spec bundled under ``specs/`` loads and validates.

A new spec file is picked up automatically. A broken spec fails here, in CI, instead of at server start.
"""
# pylint: disable=missing-function-docstring  # test names describe each test
from pathlib import Path

import pytest
from pydantic import BaseModel

from app.conversation_flows.config.loader import (
    EXPERIENCE_TYPES_DIR_NAME,
    FLOWS_DIR_NAME,
    REGION_CONTEXTS_DIR_NAME,
    SPECS_DIR,
    clear_spec_cache,
    list_flow_ids,
    load_flow_bundle,
    load_spec,
)
from app.conversation_flows.config.schemas import ExperienceTypesConfig, FlowConfig, RegionContextConfig
from app.countries import Country, get_country_glossary

_MODEL_BY_DIR_NAME: dict[str, type[BaseModel]] = {
    FLOWS_DIR_NAME: FlowConfig,
    EXPERIENCE_TYPES_DIR_NAME: ExperienceTypesConfig,
    REGION_CONTEXTS_DIR_NAME: RegionContextConfig,
}

_ALL_SPEC_FILES = sorted(SPECS_DIR.rglob("*.y*ml"))
_REGION_CONTEXT_IDS = sorted(path.stem for path in (SPECS_DIR / REGION_CONTEXTS_DIR_NAME).glob("*.yaml"))


def _relative(path: Path) -> str:
    return str(path.relative_to(SPECS_DIR))


@pytest.fixture(autouse=True)
def _fresh_spec_cache():
    clear_spec_cache()
    yield
    clear_spec_cache()


def test_specs_dir_has_every_kind_of_spec():
    # GIVEN the bundled specs dir
    # WHEN the spec files are collected
    actual_dir_names = {path.parent.name for path in _ALL_SPEC_FILES}

    # THEN expect at least one spec of every kind
    assert actual_dir_names == set(_MODEL_BY_DIR_NAME)


@pytest.mark.parametrize("given_path", _ALL_SPEC_FILES, ids=_relative)
def test_every_spec_file_loads_and_validates(given_path: Path):
    # GIVEN a spec file bundled under specs/
    # AND it sits in a folder the loader knows, with the .yaml suffix it looks for
    assert given_path.parent.name in _MODEL_BY_DIR_NAME, f"{_relative(given_path)} is not in a known spec folder"
    assert given_path.parent.parent == SPECS_DIR, f"{_relative(given_path)} must sit directly in its kind folder"
    assert given_path.suffix == ".yaml", f"{_relative(given_path)} must use the .yaml suffix to be found by id"
    given_model = _MODEL_BY_DIR_NAME[given_path.parent.name]

    # WHEN it is loaded with the model for its folder
    actual_spec = load_spec(given_path, given_model)

    # THEN expect it to validate, with an id equal to its file name
    assert getattr(actual_spec.config, "id") == given_path.stem


@pytest.mark.parametrize("given_region_context_id", _REGION_CONTEXT_IDS)
@pytest.mark.parametrize("given_flow_id", list_flow_ids())
def test_every_flow_loads_as_a_bundle_with_every_region_context(given_flow_id: str, given_region_context_id: str):
    # GIVEN a bundled flow and a bundled region context
    # WHEN they are loaded together
    actual_bundle = load_flow_bundle(given_flow_id, given_region_context_id)

    # THEN expect the flow's experience-type references to resolve
    actual_declared_type_ids = set(actual_bundle.experience_types.config.type_ids)
    for actual_topic in actual_bundle.flow.config.topics:
        assert set(actual_topic.covers) <= actual_declared_type_ids


def test_both_lite_flows_are_bundled():
    # GIVEN the bundled specs
    # WHEN the flow ids are listed
    actual_flow_ids = list_flow_ids()

    # THEN expect the lite flow and its breadth-first variant
    assert "compass_lite" in actual_flow_ids
    assert "compass_lite_breadth_first" in actual_flow_ids


def test_kenya_glossary_matches_the_legacy_country_glossary():
    # GIVEN the legacy Kenya glossary, one "Term - Meaning." per line
    given_legacy_lines = [line.strip() for line in get_country_glossary(Country.KENYA).splitlines() if line.strip()]

    # WHEN the kenya_en region context is loaded
    actual_glossary = load_spec(SPECS_DIR / REGION_CONTEXTS_DIR_NAME / "kenya_en.yaml", RegionContextConfig).config.glossary

    # THEN expect every legacy entry to be in the region context, and nothing else
    expected_glossary = dict(_split_legacy_glossary_line(line) for line in given_legacy_lines)
    assert actual_glossary == expected_glossary


def _split_legacy_glossary_line(line: str) -> tuple[str, str]:
    # Most lines are "Term - Meaning."; one ("Kinyozi / Barber.") has no dash and uses "/" instead.
    separator = " - " if " - " in line else " / "
    term, meaning = line.split(separator, 1)
    return term.strip(), meaning.strip()
