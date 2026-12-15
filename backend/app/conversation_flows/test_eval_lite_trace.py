# pylint: disable=missing-function-docstring  # test names describe each test
"""
Deterministic evaluation: does the lite flow hold the conversation its spec describes?

Three scripted jobseekers run the whole interview through the real orchestrator. Each one's directive
trace is compared against a committed snapshot, so any planner or spec change that moves a conversation
turns up in review as a readable diff rather than as a surprise in production. The assertions next to
each snapshot spell out the parts of the spec that must hold whatever the wording becomes.
"""
import pytest

from app.conversation_flows._test_eval_support import (
    ReportedExperience,
    ScriptedInterview,
    ScriptedJobseeker,
    assert_matches_snapshot,
)
from app.conversation_flows.stages._test_fixtures import (
    OWN_ACCOUNT_TOPIC,
    PAID_TOPIC,
    SELF,
    UNPAID,
    UNPAID_TOPIC,
    WAGED,
    make_bundle,
)

UNKNOWN = "UNKNOWN"

WASHING_CARS = ReportedExperience(
    title="Washing cars at a garage",
    experience_type=WAGED,
    tasks=("I rinsed the cars with a hose", "I dried them with a cloth", "I swept the yard at closing"))
SELLING_TOMATOES = ReportedExperience(
    title="Selling tomatoes at the market",
    experience_type=SELF,
    tasks=("I bought stock from the wholesaler", "I set out the table each morning", "I counted the money at night"))
CARING_FOR_GRANDMOTHER = ReportedExperience(
    title="Caring for my grandmother",
    experience_type=UNPAID,
    tasks=("I cooked her meals", "I helped her wash", "I collected her medicine from the clinic"))
HELPING_IN_THE_FAMILY_SHOP = ReportedExperience(
    title="Helping in my aunt's shop",
    experience_type=UNKNOWN,
    reveals_type=UNPAID,
    tasks=("I served the customers", "I restocked the shelves", "I counted the stock on Sundays"))


def a_jobseeker_with_several_jobs() -> ScriptedJobseeker:
    """Someone with one piece of work under each of the three topics."""
    return ScriptedJobseeker(id="several_jobs", by_topic={
        PAID_TOPIC: [WASHING_CARS],
        OWN_ACCOUNT_TOPIC: [SELLING_TOMATOES],
        UNPAID_TOPIC: [CARING_FOR_GRANDMOTHER],
    })


def a_jobseeker_with_unpaid_work_only() -> ScriptedJobseeker:
    """Someone who says no to both paid topics and only reports care work."""
    return ScriptedJobseeker(id="unpaid_only", by_topic={UNPAID_TOPIC: [CARING_FOR_GRANDMOTHER]})


def a_jobseeker_who_stops_early() -> ScriptedJobseeker:
    """Someone who asks to stop after four answers, with work still uncovered."""
    return ScriptedJobseeker(id="stops_early",
                             by_topic={PAID_TOPIC: [WASHING_CARS], UNPAID_TOPIC: [CARING_FOR_GRANDMOTHER]},
                             stops_after_questions=4)


def a_jobseeker_whose_work_is_ambiguous() -> ScriptedJobseeker:
    """Someone whose first answer does not say whether the work was paid, so the type is UNKNOWN."""
    return ScriptedJobseeker(id="ambiguous_type", by_topic={OWN_ACCOUNT_TOPIC: [HELPING_IN_THE_FAMILY_SHOP]})


class TestTheLiteFlowFollowsItsSpec:
    """Tests that the shape of a lite conversation is the one the spec describes."""

    @pytest.mark.asyncio
    async def test_someone_with_several_jobs_is_asked_every_topic_and_every_job_in_depth(self):
        # GIVEN someone with one piece of work under each topic of the lite flow
        given_interview = ScriptedInterview(make_bundle(), a_jobseeker_with_several_jobs())

        # WHEN they are interviewed to the end
        await given_interview.run()

        # THEN expect the conversation to be the one the snapshot records
        assert_matches_snapshot("lite_several_jobs", given_interview.snapshot_payload())

        # AND expect every topic to have been resolved, and the interview to have closed on its own
        assert all(coverage.status in ("COVERED", "EXHAUSTED")
                   for coverage in given_interview.state.topic_coverage.values())
        assert given_interview.state.finished
        assert given_interview.state.finish_reason == "all_goals_met"

        # AND expect each piece of work to have been explored to the depth the spec asks for, and linked
        assert len(given_interview.state.experiences) == 3
        questions_per_experience = make_bundle().flow.config.depth.questions_per_experience
        for experience in given_interview.state.experiences:
            assert experience.status == "COMPLETE"
            assert len(experience.responsibilities) == questions_per_experience
            assert experience.skills_linked
            assert experience.top_skills

    @pytest.mark.asyncio
    async def test_someone_with_only_unpaid_work_is_still_asked_the_paid_topics(self):
        # GIVEN someone whose only work is unpaid
        given_interview = ScriptedInterview(make_bundle(), a_jobseeker_with_unpaid_work_only())

        # WHEN they are interviewed to the end
        await given_interview.run()

        # THEN expect the conversation to be the one the snapshot records
        assert_matches_snapshot("lite_unpaid_only", given_interview.snapshot_payload())

        # AND expect the two paid topics to have been asked and found empty, rather than skipped
        assert given_interview.state.topic_coverage[PAID_TOPIC].status == "EXHAUSTED"
        assert given_interview.state.topic_coverage[OWN_ACCOUNT_TOPIC].status == "EXHAUSTED"

        # AND expect their care work to be the one experience, explored and linked
        assert [experience.title for experience in given_interview.state.experiences] == \
               [CARING_FOR_GRANDMOTHER.title]
        assert given_interview.state.experiences[0].skills_linked

    @pytest.mark.asyncio
    async def test_someone_who_asks_to_stop_is_closed_at_once_and_still_gets_their_skills(self):
        # GIVEN someone who asks to stop part-way through
        given_interview = ScriptedInterview(make_bundle(), a_jobseeker_who_stops_early())

        # WHEN they are interviewed
        await given_interview.run()

        # THEN expect the conversation to be the one the snapshot records
        assert_matches_snapshot("lite_stops_early", given_interview.snapshot_payload())

        # AND expect the interview to have closed for the reason they gave, well inside the budget
        assert given_interview.state.finished
        assert given_interview.state.finish_reason == "user_requested_stop"
        assert given_interview.state.turn_tracking.questions_used < \
               given_interview.state.turn_tracking.max_questions

        # AND expect the closing message to be the flow's own, and the last thing said
        assert given_interview.messages[-1] == make_bundle().flow.config.closing.text

        # AND expect what they did tell us to have been linked to skills anyway
        assert given_interview.state.experiences
        assert all(experience.skills_linked for experience in given_interview.state.experiences)

    @pytest.mark.asyncio
    async def test_work_that_could_be_paid_or_unpaid_is_clarified_once_and_only_once(self):
        # GIVEN someone whose first answer does not say whether their work was paid
        given_interview = ScriptedInterview(make_bundle(), a_jobseeker_whose_work_is_ambiguous())

        # WHEN they are interviewed to the end
        await given_interview.run()

        # THEN expect the conversation to be the one the snapshot records
        assert_matches_snapshot("lite_ambiguous_type", given_interview.snapshot_payload())

        # AND expect exactly one clarifying question, as the spec allows one per experience
        assert given_interview.actions.count("CLARIFY_TYPE") == 1

        # AND expect the type they gave in answer to have replaced the UNKNOWN
        assert [experience.experience_type for experience in given_interview.state.experiences] == \
               [HELPING_IN_THE_FAMILY_SHOP.reveals_type]


class TestTheBudgetAndTheCloseHold:
    """Tests for the limits the spec puts on every lite conversation, whoever is being interviewed."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_jobseeker", [
        a_jobseeker_with_several_jobs(),
        a_jobseeker_with_unpaid_work_only(),
        a_jobseeker_who_stops_early(),
        a_jobseeker_whose_work_is_ambiguous(),
    ], ids=lambda jobseeker: jobseeker.id)
    async def test_every_interview_closes_within_its_question_budget(self, given_jobseeker: ScriptedJobseeker):
        # GIVEN any of the scripted jobseekers
        given_interview = ScriptedInterview(make_bundle(), given_jobseeker)

        # WHEN they are interviewed to the end
        await given_interview.run()

        # THEN expect the interview to have finished, with a reason, inside the budget
        assert given_interview.state.finished
        assert given_interview.state.finish_reason is not None
        assert given_interview.state.turn_tracking.questions_used <= \
               given_interview.state.turn_tracking.max_questions

        # AND expect exactly one close, as the last turn
        assert given_interview.actions.count("CLOSE") == 1
        assert given_interview.actions[-1] == "CLOSE"

        # AND expect no turn to have failed
        assert not any(trace.is_error_turn for trace in given_interview.traces)
