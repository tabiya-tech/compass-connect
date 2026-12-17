"""
Layer B: whole conversations through the lite flow, against real models.

One test per persona. Each one interviews a simulated jobseeker end to end, scores the conversation
on every metric, saves the transcript and the turn trace, and fails on whichever thresholds were
missed. Nothing is mocked: this is the only layer that can tell you whether the harness is any good,
as opposed to whether it does what it was told.

    cd backend
    poetry run pytest -m "evaluation_test" evaluation_tests/conversation_flows/test_harness_lite_flow.py
    poetry run pytest -k lite_terse_answers evaluation_tests/conversation_flows/test_harness_lite_flow.py

To run every persona several times and get one report over the lot, use the CLI instead:
``poetry run python -m evaluation_tests.conversation_flows.run_harness_eval`` (see ``README.md``).
"""
import json
import logging
import os
from typing import Awaitable

import pytest

from app.agent.skill_linker.llm_pipeline import ExperiencePipelineConfig
from app.vector_search.vector_search_dependencies import SearchServices
from common_libs.test_utilities import get_random_session_id
from evaluation_tests.conversation_flows import thresholds
from evaluation_tests.conversation_flows.harness_chat_executor import ConversationRun, run_conversation
from evaluation_tests.conversation_flows.judges import Judge
from evaluation_tests.conversation_flows.personas import Persona, load_personas
from evaluation_tests.conversation_flows.reporting import save_run
from evaluation_tests.conversation_flows.scoring import score_conversation

logger = logging.getLogger(__name__)

PERSONAS = load_personas()

THRESHOLD_PROFILE = "harness_lite"


@pytest.mark.asyncio
@pytest.mark.evaluation_test("harness_lite")
@pytest.mark.parametrize("given_persona", PERSONAS, ids=[persona.id for persona in PERSONAS])
async def test_the_lite_flow_interviews_a_jobseeker_well(given_persona: Persona,
                                                          setup_search_services: Awaitable[SearchServices],
                                                          setup_multi_locale_app_config,  # pylint: disable=unused-argument
                                                          common_folder_path: str):
    """
    GIVEN a simulated jobseeker with a known work history
    WHEN the lite flow interviews them from the opener to the closing message
    THEN expect the conversation to follow the spec, capture what they said, ask good questions and
         leave them with their skills, all within the thresholds.
    """
    # GIVEN a jobseeker and the services a real session runs against
    given_search_services = await setup_search_services
    given_session_id = get_random_session_id()

    # WHEN they are interviewed end to end
    actual_run = await run_conversation(given_persona,
                                        search_services=given_search_services,
                                        experience_pipeline_config=ExperiencePipelineConfig(),
                                        session_id=given_session_id)

    # AND the conversation is scored
    judge = Judge()
    actual_metrics = await score_conversation(actual_run, judge=judge)

    # The transcript and the trace are saved before anything is asserted, so a failure can be read.
    actual_output_folder = os.path.join(f"{common_folder_path}harness_lite", given_persona.id)
    save_run(actual_run, metrics=actual_metrics, folder=actual_output_folder)
    logger.info("Scored '%s': %s", given_persona.id, json.dumps(actual_metrics, indent=2, sort_keys=True))

    # THEN expect the interview to have run at all, before any judgement of how well it ran
    _assert_the_conversation_actually_happened(actual_run)

    # AND expect every metric to be within its threshold
    given_profile = thresholds.load_profile(THRESHOLD_PROFILE)
    actual_failures = thresholds.failures(actual_metrics, given_profile)
    assert not actual_failures, (
        f"'{given_persona.id}' missed {len(actual_failures)} threshold(s): "
        + "; ".join(str(failure) for failure in actual_failures)
        + f". The transcript and the turn trace are in {actual_output_folder}."
        + (f" {judge.failures} judgement(s) failed, so some figures may be forgiving."
           if judge.failures else ""))


def _assert_the_conversation_actually_happened(run: ConversationRun) -> None:
    """
    Guard the scoring against a conversation that never ran.

    Several metrics are deliberately forgiving when there is nothing to measure, so an empty run
    would score perfectly. These assertions are what stop that passing for a good interview.
    """
    assert run.harness_state is not None, "the session never ran the flow; check the flow id on the persona"
    assert run.traces, "the harness logged no turns; check that the trace collector still matches the log format"
    assert run.records, "the conversation has no transcript"
    assert run.completed, (f"the conversation did not end within {run.persona.max_turns} turns; "
                           f"it got to turn {len(run.traces)}")
