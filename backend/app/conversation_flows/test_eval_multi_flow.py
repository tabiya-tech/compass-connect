# pylint: disable=missing-function-docstring  # test names describe each test
"""
Deterministic evaluation of the ticket's "the same harness can run a different flow" criterion.

The two bundled flows ask for the same three kinds of work but walk them differently: ``compass_lite``
finishes one topic before it starts the next, and ``compass_lite_breadth_first`` collects everything
first and only then goes deep. One scripted jobseeker goes through both. Both conversations must be
valid and finish, and they must not be the same conversation, or the strategy would not be doing
anything.
"""
import pytest

from app.conversation_flows._test_eval_support import ScriptedInterview, ScriptedJobseeker
from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.stages._test_fixtures import BREADTH_FIRST_FLOW_ID, LITE_FLOW_ID, make_bundle
from app.conversation_flows.test_eval_lite_trace import a_jobseeker_with_several_jobs

FLOW_IDS = (LITE_FLOW_ID, BREADTH_FIRST_FLOW_ID)


async def an_interview_through(flow_id: str) -> ScriptedInterview:
    """The same jobseeker, interviewed by ``flow_id``."""
    return await ScriptedInterview(make_bundle(flow_id), a_jobseeker_with_several_jobs()).run()


class TestTheSameOrchestratorRunsBothBundledFlows:
    """Tests that both flows produce a valid interview from the very same code and the very same person."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_flow_id", FLOW_IDS)
    async def test_the_interview_finishes_and_collects_every_piece_of_work(self, given_flow_id: str):
        # GIVEN one of the bundled flows
        # WHEN someone with work under each of its three topics is interviewed
        actual_interview = await an_interview_through(given_flow_id)

        # THEN expect the interview to have finished because it met its goals, inside its budget
        assert actual_interview.state.finished
        assert actual_interview.state.finish_reason == "all_goals_met"
        assert actual_interview.state.turn_tracking.questions_used <= \
               actual_interview.state.turn_tracking.max_questions

        # AND expect all three pieces of work to have been collected, explored and linked
        assert len(actual_interview.state.experiences) == 3
        for experience in actual_interview.state.experiences:
            assert experience.status == "COMPLETE"
            assert experience.responsibilities
            assert experience.skills_linked

        # AND expect every topic to have been resolved: covered, exhausted, or answered in passing
        # (PARTIAL) where the flow says such a topic need not be asked again
        policies = {topic.id: topic.policy for topic in make_bundle(given_flow_id).flow.config.topics}
        assert all(coverage.status in ("COVERED", "EXHAUSTED")
                   or (coverage.status == "PARTIAL" and policies[topic_id] == "skip_if_answered")
                   for topic_id, coverage in actual_interview.state.topic_coverage.items())

    @pytest.mark.asyncio
    async def test_the_two_flows_hold_different_conversations(self):
        # GIVEN the same jobseeker interviewed by each of the two flows
        actual_by_topic = await an_interview_through(LITE_FLOW_ID)
        actual_breadth_first = await an_interview_through(BREADTH_FIRST_FLOW_ID)

        # THEN expect the conversations to differ, because the strategy is what decides them
        assert actual_by_topic.actions != actual_breadth_first.actions

        # AND expect only the breadth-first flow to have a breadth phase
        assert "ASK_BREADTH" in actual_breadth_first.actions
        assert "ASK_BREADTH" not in actual_by_topic.actions
        assert "breadth" in {row.phase for row in actual_breadth_first.trace}
        assert "breadth" not in {row.phase for row in actual_by_topic.trace}

    @pytest.mark.asyncio
    async def test_the_breadth_first_flow_collects_everything_before_it_goes_deep(self):
        # GIVEN the breadth-first flow
        # WHEN someone with three pieces of work is interviewed
        actual_interview = await an_interview_through(BREADTH_FIRST_FLOW_ID)

        # THEN expect no depth question before the last of the discovery questions
        actual_last_discovery = max(index for index, row in enumerate(actual_interview.actions)
                                    if row in ("ASK_TOPIC", "ASK_BREADTH"))
        actual_first_depth = min(index for index, row in enumerate(actual_interview.actions)
                                 if row == "ASK_DEPTH")
        assert actual_first_depth > actual_last_discovery


class TestEveryBundledFlowIsRunnable:
    """A guard against a flow being added to the specs folder and never actually being run."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_flow_id", FLOW_IDS)
    async def test_a_jobseeker_with_no_work_at_all_is_still_closed_cleanly(self, given_flow_id: str):
        # GIVEN someone who has done none of the work the flow asks about
        given_bundle: FlowBundle = make_bundle(given_flow_id)
        given_interview = ScriptedInterview(given_bundle, ScriptedJobseeker(id="no_work_history"))

        # WHEN they are interviewed
        await given_interview.run()

        # THEN expect the interview to close on its own, with nothing collected and no error
        assert given_interview.state.finished
        assert given_interview.state.finish_reason == "all_goals_met"
        assert not given_interview.state.experiences
        assert not any(trace.is_error_turn for trace in given_interview.traces)

        # AND expect the last thing said to be the flow's closing message
        assert given_interview.messages[-1] == given_bundle.flow.config.closing.text
