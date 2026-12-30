# pylint: disable=missing-function-docstring  # test names describe each test
import hashlib
import shutil
from pathlib import Path

import pytest

from app.conversation_flows.config.loader import (
    SPECS_DIR,
    clear_spec_cache,
    list_flow_ids,
    load_flow_bundle,
    load_spec,
)
from app.conversation_flows.config.schemas import FlowConfig, FlowSpecError, RegionContextConfig
from app.partner_package import PARTNER_DIR_ENV_VAR

LITE_FLOW_ID = "compass_lite"
REGION_CONTEXT_ID = "kenya_en"


@pytest.fixture(autouse=True)
def _fresh_spec_cache():
    clear_spec_cache()
    yield
    clear_spec_cache()


@pytest.fixture(name="given_specs_dir")
def _given_specs_dir(tmp_path: Path) -> Path:
    """A writable copy of the bundled specs."""
    specs_dir = tmp_path / "specs"
    shutil.copytree(SPECS_DIR, specs_dir)
    return specs_dir


def _flow_path(specs_dir: Path, flow_id: str) -> Path:
    return specs_dir / "flows" / f"{flow_id}.yaml"


def _replace_in_file(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, f"test setup: {old!r} not found in {path}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


class TestLoadFlowBundle:
    """Tests for loading a flow with its experience types and region context."""

    def test_loads_the_lite_flow_with_the_kenya_region_context(self):
        # GIVEN the bundled lite flow and Kenya region context
        given_flow_id = LITE_FLOW_ID
        given_region_context_id = REGION_CONTEXT_ID

        # WHEN the bundle is loaded
        actual_bundle = load_flow_bundle(given_flow_id, given_region_context_id)

        # THEN expect the flow, its experience types and the region context to be loaded
        assert actual_bundle.flow.config.id == given_flow_id
        assert actual_bundle.experience_types.config.id == actual_bundle.flow.config.experience_types
        assert actual_bundle.region_context.config.id == given_region_context_id
        # AND expect each hash to be the sha256 of the raw file bytes
        expected_flow_hash = hashlib.sha256(_flow_path(SPECS_DIR, given_flow_id).read_bytes()).hexdigest()
        assert actual_bundle.flow.hash == expected_flow_hash
        expected_region_hash = hashlib.sha256((SPECS_DIR / "region_contexts" / f"{given_region_context_id}.yaml").read_bytes()).hexdigest()
        assert actual_bundle.region_context.hash == expected_region_hash

    def test_hash_is_stable_across_loads(self, given_specs_dir: Path):
        # GIVEN the lite flow was loaded once
        given_first_bundle = load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID, specs_dir=given_specs_dir)
        # AND the cache was cleared, so the files are read again
        clear_spec_cache()

        # WHEN the same unchanged files are loaded again
        actual_second_bundle = load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID, specs_dir=given_specs_dir)

        # THEN expect every hash to be the same
        assert actual_second_bundle.flow.hash == given_first_bundle.flow.hash
        assert actual_second_bundle.experience_types.hash == given_first_bundle.experience_types.hash
        assert actual_second_bundle.region_context.hash == given_first_bundle.region_context.hash

    def test_changing_one_byte_of_the_flow_changes_its_hash_and_config(self, given_specs_dir: Path):
        # GIVEN the lite flow was loaded once
        given_first_bundle = load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID, specs_dir=given_specs_dir)
        # AND one byte of the flow file is changed (the budget goes from 30 to 31 questions)
        _replace_in_file(_flow_path(given_specs_dir, LITE_FLOW_ID), "max_questions: 30", "max_questions: 31")
        clear_spec_cache()

        # WHEN the flow is loaded again
        actual_second_bundle = load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID, specs_dir=given_specs_dir)

        # THEN expect the flow hash to change
        assert actual_second_bundle.flow.hash != given_first_bundle.flow.hash
        # AND expect the change to be in the loaded flow
        assert given_first_bundle.flow.config.strategy.max_questions == 30
        assert actual_second_bundle.flow.config.strategy.max_questions == 31
        # AND expect the files that did not change to keep their hashes
        assert actual_second_bundle.experience_types.hash == given_first_bundle.experience_types.hash
        assert actual_second_bundle.region_context.hash == given_first_bundle.region_context.hash

    def test_repeated_loads_are_cached(self, given_specs_dir: Path):
        # GIVEN the lite flow was loaded once
        given_first_bundle = load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID, specs_dir=given_specs_dir)
        # AND the flow file changes afterwards
        _replace_in_file(_flow_path(given_specs_dir, LITE_FLOW_ID), "max_questions: 30", "max_questions: 31")

        # WHEN it is loaded again without clearing the cache
        actual_second_bundle = load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID, specs_dir=given_specs_dir)

        # THEN expect the cached bundle to be returned
        assert actual_second_bundle is given_first_bundle

    def test_experience_types_default_when_the_flow_does_not_name_them(self, given_specs_dir: Path):
        # GIVEN the lite flow without its experience_types reference
        _replace_in_file(_flow_path(given_specs_dir, LITE_FLOW_ID), "experience_types: compass_work_types", "")

        # WHEN the bundle is loaded
        actual_bundle = load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID, specs_dir=given_specs_dir)

        # THEN expect the default experience types to be loaded
        assert actual_bundle.experience_types.config.id == "compass_work_types"

    def test_unknown_flow_id_raises(self, given_specs_dir: Path):
        # GIVEN a flow id with no file
        given_flow_id = "no_such_flow"

        # WHEN the bundle is loaded
        # THEN expect a FlowSpecError that names the id and the flows that exist
        with pytest.raises(FlowSpecError, match=f"unknown flow id '{given_flow_id}'.*{LITE_FLOW_ID}"):
            load_flow_bundle(given_flow_id, REGION_CONTEXT_ID, specs_dir=given_specs_dir)

    def test_unknown_region_context_id_raises(self, given_specs_dir: Path):
        # GIVEN a region context id with no file
        given_region_context_id = "atlantis_en"

        # WHEN the bundle is loaded
        # THEN expect a FlowSpecError that names the id
        with pytest.raises(FlowSpecError, match=f"unknown region context id '{given_region_context_id}'"):
            load_flow_bundle(LITE_FLOW_ID, given_region_context_id, specs_dir=given_specs_dir)

    def test_unknown_experience_types_reference_raises(self, given_specs_dir: Path):
        # GIVEN a flow that uses experience types with no file
        _replace_in_file(_flow_path(given_specs_dir, LITE_FLOW_ID),
                         "experience_types: compass_work_types", "experience_types: missing_types")

        # WHEN the bundle is loaded
        # THEN expect a FlowSpecError that names the missing experience types
        with pytest.raises(FlowSpecError, match="unknown experience types id 'missing_types'"):
            load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID, specs_dir=given_specs_dir)

    @pytest.mark.parametrize("given_flow_id", ["../flows/compass_lite", "Compass_Lite", ""])
    def test_flow_id_that_is_not_snake_case_raises(self, given_specs_dir: Path, given_flow_id: str):
        # GIVEN a flow id that is not snake_case (for example a path)
        # WHEN the bundle is loaded
        # THEN expect a FlowSpecError before any file is read
        with pytest.raises(FlowSpecError, match="invalid flow id"):
            load_flow_bundle(given_flow_id, REGION_CONTEXT_ID, specs_dir=given_specs_dir)

    def test_topic_covering_an_undeclared_type_raises(self, given_specs_dir: Path):
        # GIVEN a flow whose topic covers a type the experience types do not declare
        _replace_in_file(_flow_path(given_specs_dir, LITE_FLOW_ID),
                         "covers: [SELF_EMPLOYMENT]", "covers: [MADE_UP_TYPE]")

        # WHEN the bundle is loaded
        # THEN expect a FlowSpecError that names the topic and the type
        with pytest.raises(FlowSpecError, match=r"topics\[own_account\]\.covers: 'MADE_UP_TYPE' is not declared"):
            load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID, specs_dir=given_specs_dir)

    def test_topic_covering_the_reserved_unknown_type_raises(self, given_specs_dir: Path):
        # GIVEN a flow whose topic covers the reserved UNKNOWN type
        _replace_in_file(_flow_path(given_specs_dir, LITE_FLOW_ID),
                         "covers: [SELF_EMPLOYMENT]", "covers: [UNKNOWN]")

        # WHEN the bundle is loaded
        # THEN expect a FlowSpecError
        with pytest.raises(FlowSpecError, match="'UNKNOWN' is reserved"):
            load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID, specs_dir=given_specs_dir)

    def test_undeclared_depth_priority_type_raises(self, given_specs_dir: Path):
        # GIVEN a flow whose depth phase prioritizes a type the experience types do not declare
        _replace_in_file(_flow_path(given_specs_dir, LITE_FLOW_ID),
                         "order: order_found", "order: priority_types\n  priority_types: [SELF_EMPLOYMENT, MADE_UP_TYPE]")

        # WHEN the bundle is loaded
        # THEN expect a FlowSpecError that names the type
        with pytest.raises(FlowSpecError, match=r"depth\.priority_types: 'MADE_UP_TYPE' is not declared"):
            load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID, specs_dir=given_specs_dir)

    def test_invalid_flow_raises_with_the_file_path(self, given_specs_dir: Path):
        # GIVEN a flow file that breaks a schema invariant
        _replace_in_file(_flow_path(given_specs_dir, LITE_FLOW_ID),
                         "reserve_questions_after_topics: 2", "reserve_questions_after_topics: 30")

        # WHEN the bundle is loaded
        # THEN expect a FlowSpecError that names the file and the problem
        with pytest.raises(FlowSpecError, match=r"compass_lite\.yaml is not a valid FlowConfig(.|\n)*less than max_questions"):
            load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID, specs_dir=given_specs_dir)

    def test_the_breadth_first_flow_loads_from_its_own_spec(self):
        # GIVEN the bundled breadth-first flow
        given_flow_id = "compass_lite_breadth_first"

        # WHEN the bundle is loaded
        actual_bundle = load_flow_bundle(given_flow_id, REGION_CONTEXT_ID)

        # THEN expect a different flow, with a different order, from the same loader
        assert actual_bundle.flow.config.strategy.order == "breadth_first"
        assert actual_bundle.flow.config.breadth_active is True
        assert actual_bundle.flow.hash != load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID).flow.hash


class TestLoadSpec:
    """Tests for reading and validating a single spec file."""

    def test_id_that_does_not_match_the_file_name_raises(self, given_specs_dir: Path):
        # GIVEN a flow file whose id differs from its file name
        given_path = _flow_path(given_specs_dir, LITE_FLOW_ID)
        _replace_in_file(given_path, "id: compass_lite", "id: another_flow")

        # WHEN the file is loaded
        # THEN expect a FlowSpecError that names both
        with pytest.raises(FlowSpecError, match="declares id 'another_flow'.*'compass_lite'"):
            load_spec(given_path, FlowConfig)

    def test_file_of_another_kind_raises(self, given_specs_dir: Path):
        # GIVEN a flow file
        given_path = _flow_path(given_specs_dir, LITE_FLOW_ID)

        # WHEN it is loaded as a region context
        # THEN expect a FlowSpecError
        with pytest.raises(FlowSpecError, match="not a valid RegionContextConfig"):
            load_spec(given_path, RegionContextConfig)

    @pytest.mark.parametrize("given_content, expected_message", [
        ("kind: flow\n  bad: [indent", "not valid YAML"),
        ("- just\n- a list\n", "must contain a YAML mapping"),
        ("", "must contain a YAML mapping"),
    ], ids=["invalid_yaml", "list", "empty"])
    def test_file_that_is_not_a_yaml_mapping_raises(self, tmp_path: Path, given_content: str, expected_message: str):
        # GIVEN a spec file that is not a YAML mapping
        given_path = tmp_path / "broken.yaml"
        given_path.write_text(given_content, encoding="utf-8")

        # WHEN it is loaded
        # THEN expect a FlowSpecError
        with pytest.raises(FlowSpecError, match=expected_message):
            load_spec(given_path, FlowConfig)

    @pytest.mark.parametrize("given_content", [
        "kind: flow\nkind: region_context\n",
        "strategy:\n  max_questions: 30\n  max_questions: 1\n",
    ], ids=["top_level", "nested"])
    def test_duplicate_mapping_keys_are_rejected(self, tmp_path: Path, given_content: str):
        # GIVEN a spec file that sets the same key twice
        given_path = tmp_path / "duplicate.yaml"
        given_path.write_text(given_content, encoding="utf-8")

        # WHEN it is loaded
        # THEN expect a FlowSpecError naming the duplicate, rather than the last value silently winning
        with pytest.raises(FlowSpecError, match="duplicate key"):
            load_spec(given_path, FlowConfig)

    def test_python_specific_yaml_tags_are_not_executed(self, tmp_path: Path):
        # GIVEN a spec file that tries to build a Python object
        given_path = tmp_path / "unsafe.yaml"
        given_path.write_text("!!python/object/apply:os.system ['echo unsafe']\n", encoding="utf-8")

        # WHEN it is loaded
        # THEN expect a FlowSpecError, because only safe YAML is read
        with pytest.raises(FlowSpecError, match="not valid YAML"):
            load_spec(given_path, FlowConfig)


class TestListFlowIds:
    """Tests for listing the flows in a specs folder."""

    def test_lists_the_bundled_flows(self):
        # GIVEN the bundled specs
        # WHEN the flow ids are listed
        actual_flow_ids = list_flow_ids()

        # THEN expect both lite flows, sorted
        assert actual_flow_ids == sorted(actual_flow_ids)
        assert {"compass_lite", "compass_lite_breadth_first"} <= set(actual_flow_ids)

    def test_lists_flows_added_to_a_custom_specs_dir(self, given_specs_dir: Path):
        # GIVEN a custom specs dir with one extra flow and a file that is not a spec
        given_new_flow_id = "another_flow"
        given_new_flow_path = _flow_path(given_specs_dir, given_new_flow_id)
        shutil.copyfile(_flow_path(given_specs_dir, LITE_FLOW_ID), given_new_flow_path)
        _replace_in_file(given_new_flow_path, "id: compass_lite", f"id: {given_new_flow_id}")
        (given_specs_dir / "flows" / "README.md").write_text("not a spec", encoding="utf-8")

        # WHEN the flow ids are listed
        actual_flow_ids = list_flow_ids(specs_dir=given_specs_dir)

        # THEN expect the extra flow to be listed and the other file to be ignored
        assert actual_flow_ids == sorted(["compass_lite", "compass_lite_breadth_first", given_new_flow_id])
        # AND expect the extra flow to load
        assert load_flow_bundle(given_new_flow_id, REGION_CONTEXT_ID, specs_dir=given_specs_dir).flow.config.id == given_new_flow_id

    def test_missing_flows_dir_lists_nothing(self, tmp_path: Path):
        # GIVEN a specs dir with no flows folder
        # WHEN the flow ids are listed
        actual_flow_ids = list_flow_ids(specs_dir=tmp_path)

        # THEN expect an empty list
        assert not actual_flow_ids


class TestPartnerRegionContext:
    """Tests for a region context that comes from the partner package."""

    @pytest.fixture(name="given_partner_region_contexts_dir")
    def _given_partner_region_contexts_dir(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        region_contexts_dir = tmp_path / "partner" / "private" / "conversation" / "region_contexts"
        region_contexts_dir.mkdir(parents=True)
        monkeypatch.setenv(PARTNER_DIR_ENV_VAR, str(tmp_path / "partner"))
        return region_contexts_dir

    def test_loads_a_region_context_of_the_partner_package(self, given_partner_region_contexts_dir: Path):
        # GIVEN a partner package with a region context that is not bundled
        given_file = given_partner_region_contexts_dir / "example_es.yaml"
        given_file.write_text(
            'kind: region_context\nschema_version: 1\nid: example_es\nversion: "1.0.0"\nlocale: es-MX\nregion: Example\n',
            encoding="utf-8")

        # WHEN the bundled lite flow is loaded with it
        actual_bundle = load_flow_bundle(LITE_FLOW_ID, "example_es")

        # THEN expect the partner's region context with the hash of its file
        assert actual_bundle.region_context.config.region == "Example"
        assert actual_bundle.region_context.hash == hashlib.sha256(given_file.read_bytes()).hexdigest()

    @pytest.mark.usefixtures("given_partner_region_contexts_dir")
    def test_still_loads_the_bundled_region_contexts(self):
        # GIVEN a partner package without region contexts
        # WHEN the lite flow is loaded with a bundled one
        actual_bundle = load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID)
        # THEN expect the bundled region context
        assert actual_bundle.region_context.config.id == REGION_CONTEXT_ID

    def test_raises_when_the_id_is_bundled_too(self, given_partner_region_contexts_dir: Path):
        # GIVEN a partner package that reuses the id of a bundled region context
        shutil.copy(SPECS_DIR / "region_contexts" / f"{REGION_CONTEXT_ID}.yaml", given_partner_region_contexts_dir)
        # WHEN it is loaded
        # THEN expect an error that asks to rename it
        with pytest.raises(FlowSpecError, match="rename it"):
            load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID)
