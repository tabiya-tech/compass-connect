# pylint: disable=missing-function-docstring  # test names describe each test
"""
Tests that the evaluations can still read the harness's turn traces out of its logs.

This is the one join between the evaluations and the harness that is not a function call. The
orchestrator logs each turn's trace under an ``extra`` field; the collector reads it from there, so
that nothing in ``app/conversation_flows`` has to know an evaluation exists. The cost of that is a
contract nobody would notice breaking, until a nightly run scored every conversation on no turns at
all. These tests are what notices.

The interview below is the deterministic one, so no model is called and this runs in CI.
"""
import io
import logging

import pytest

from app.logger import SessionIdLogFilter
from app.conversation_flows._test_eval_support import (
    ReportedExperience,
    ScriptedInterview,
    ScriptedJobseeker,
)
from app.conversation_flows.stages._test_fixtures import PAID_TOPIC, WAGED, make_bundle
from evaluation_tests.conversation_flows.harness_chat_executor import HarnessTraceCollector

ANOTHER_SESSION_ID = 99

WASHING_CARS = ReportedExperience(title="Washing cars at a garage",
                                  experience_type=WAGED,
                                  tasks=("I rinse them with a hose", "I dry them with a cloth"))


def a_jobseeker() -> ScriptedJobseeker:
    """Someone with one piece of paid work, which is enough to produce every kind of turn but breadth."""
    return ScriptedJobseeker(id="trace_collector", by_topic={PAID_TOPIC: [WASHING_CARS]})


class TestReadingTheTracesOutOfTheLogs:
    """Tests for the contract between what the orchestrator logs and what the evaluations read."""

    @pytest.mark.asyncio
    async def test_every_turn_of_an_interview_is_collected(self):
        # GIVEN a collector listening for the traces of one session
        given_interview = ScriptedInterview(make_bundle(), a_jobseeker())

        # WHEN a whole interview is run while it listens
        with HarnessTraceCollector(given_interview.state.session_id) as actual_collector:
            await given_interview.run()

        # THEN expect one trace per turn, in the order the turns happened
        assert len(actual_collector.traces) == len(given_interview.traces)
        assert [trace.directive.action for trace in actual_collector.traces] == given_interview.actions

        # AND expect what the metrics read off a trace to have survived the round trip through the logs
        assert [trace.directive.reason for trace in actual_collector.traces] == \
               [trace.directive.reason for trace in given_interview.traces]
        assert [trace.guardrail.message for trace in actual_collector.traces] == given_interview.messages
        assert [len(trace.llm_calls) for trace in actual_collector.traces] == \
               [len(trace.llm_calls) for trace in given_interview.traces]

    @pytest.mark.asyncio
    async def test_the_extraction_of_each_turn_survives_the_round_trip(self):
        # GIVEN a collector listening for the traces of one session
        given_interview = ScriptedInterview(make_bundle(), a_jobseeker())

        # WHEN a whole interview is run while it listens
        with HarnessTraceCollector(given_interview.state.session_id) as actual_collector:
            await given_interview.run()

        # THEN expect the intents the Extractor reported to be readable, which is what the
        # extraction metrics and the per-stage evaluations are built on
        actual_intents = [trace.extraction.intent for trace in actual_collector.traces
                          if trace.extraction is not None]
        assert actual_intents == [trace.extraction.intent for trace in given_interview.traces
                                  if trace.extraction is not None]
        assert actual_intents, "no turn reported an extraction, so the trace contract has changed"

    @pytest.mark.asyncio
    async def test_the_traces_are_collected_when_the_app_logging_config_is_loaded(self):
        # GIVEN the app's console handler on the root logger ahead of the collector, as it is once
        # anything imports app.server, with the filter that rewrites session_id on every record
        given_app_handler = logging.StreamHandler(io.StringIO())
        given_app_handler.addFilter(SessionIdLogFilter())
        logging.getLogger().addHandler(given_app_handler)
        # AND a collector listening for the traces of one session
        given_interview = ScriptedInterview(make_bundle(), a_jobseeker())

        try:
            # WHEN a whole interview is run while it listens
            with HarnessTraceCollector(given_interview.state.session_id) as actual_collector:
                await given_interview.run()
        finally:
            logging.getLogger().removeHandler(given_app_handler)

        # THEN expect every turn to have been collected all the same
        assert len(actual_collector.traces) == len(given_interview.traces)

    @pytest.mark.asyncio
    async def test_the_traces_of_another_session_are_left_alone(self):
        # GIVEN a collector listening for a session that is not the one being run
        given_interview = ScriptedInterview(make_bundle(), a_jobseeker())

        # WHEN an interview of a different session is run while it listens
        with HarnessTraceCollector(ANOTHER_SESSION_ID) as actual_collector:
            await given_interview.run()

        # THEN expect it to have collected nothing, so two conversations never mix
        assert not actual_collector.traces

    @pytest.mark.asyncio
    async def test_the_collector_stops_listening_once_the_conversation_is_over(self):
        # GIVEN a collector that has already listened to one interview
        given_interview = ScriptedInterview(make_bundle(), a_jobseeker())
        with HarnessTraceCollector(given_interview.state.session_id) as given_collector:
            await given_interview.run()
        given_collected = len(given_collector.traces)

        # WHEN another interview of the same session runs after it
        await ScriptedInterview(make_bundle(), a_jobseeker()).run()

        # THEN expect nothing more to have been collected, and the handler to be off the root logger
        assert len(given_collector.traces) == given_collected
        assert given_collector not in logging.getLogger().handlers

    def test_a_log_record_the_collector_cannot_read_does_not_break_the_conversation(self, caplog):
        # GIVEN a collector listening for one session
        given_collector = HarnessTraceCollector(1)

        # WHEN something logs a turn it cannot make sense of
        # (the level is set to INFO, not to ERROR: the bad record is logged at INFO, and raising the
        #  capture level would filter it out before the collector ever saw it)
        caplog.set_level(logging.INFO)
        with given_collector:
            logging.getLogger(__name__).info("a turn", extra={"harness_turn": {"not": "a turn"},
                                                              "harness_session_id": 1})

        # THEN expect it to be left out of the scoring and said so, rather than to end the run
        assert not given_collector.traces
        assert "Could not read a harness turn trace" in caplog.text
