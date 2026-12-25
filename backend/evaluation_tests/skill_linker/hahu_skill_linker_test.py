import asyncio
import csv
import logging
import random
import time
from typing import Awaitable, Optional

import pytest
from huggingface_hub import hf_hub_download
from pydantic import BaseModel, ConfigDict

from app.agent.experience.work_type import WorkType
from app.agent.skill_linker.classifier import ClassifierSkillLinkerConfig
from app.agent.skill_linker.llm_pipeline import ExperiencePipelineConfig
from app.countries import Country
from app.i18n.translation_service import get_i18n_manager
from app.i18n.types import Locale
from app.vector_search.esco_entities import SkillEntity
from app.vector_search.esco_search_service import OccupationSkillSearchService
from app.vector_search.vector_search_dependencies import SearchServices
from evaluation_tests.compass_test_case import CompassTestCase
from evaluation_tests.get_test_cases_to_run_func import get_test_cases_to_run
from evaluation_tests.skill_linker.skill_linker_under_test import ExperienceToLink, RerankerStatus, \
    SKILL_LINKER_VARIANTS, SkillLinkerUnderTest, SkillLinkerVariant, create_skill_linker_under_test, \
    get_skill_linker_variants_to_run

HAHU_DATASET_REPOSITORY_ID = "tabiya/hahu_test"
HAHU_DATASET_FILENAME = "redacted_hahu_test_with_id.csv"
HAHU_DATASET_REVISION = "a200e0b5490fbe75f7fcef62eef51c21e3a14861"
HAHU_SAMPLE_SIZE = 150
HAHU_SAMPLE_SEED = 42
CONCURRENT_SKILL_LINKINGS = 5

logger = logging.getLogger(__name__)


class HahuSkillLinkerTestCase(CompassTestCase):
    """
    A sample of the hahu test set.
    """

    hahu_id: int
    given_experience_title: str
    given_responsibilities: list[str]
    given_country_of_interest: Country = Country.UNSPECIFIED
    given_work_type: WorkType = WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT
    expected_occupation_code: str

    def to_experience_to_link(self) -> ExperienceToLink:
        return ExperienceToLink(experience_title=self.given_experience_title,
                                responsibilities=self.given_responsibilities,
                                country_of_interest=self.given_country_of_interest,
                                work_type=self.given_work_type)


class ExpectedOccupationSkills(BaseModel):
    """
    The skills of the expected occupation in the taxonomy, as the identifiers shared across taxonomy models.
    """

    occupation_label: str
    number_of_essential_skills: int
    essential_skill_identifiers: frozenset[str]
    all_skill_identifiers: frozenset[str]

    model_config = ConfigDict(frozen=True, extra="forbid")


class HahuSkillLinkerRunResult(BaseModel):
    """
    The result of linking one hahu test case with one skill linker variant.
    """

    test_case_name: str
    skill_linker_variant_name: str
    experience_title: str
    expected_occupation_code: str
    expected_occupation_label: str
    matched_occupation_codes: list[str]
    occupation_found_at_first_rank: bool
    occupation_found: bool
    top_skill_labels: list[str]
    top_skill_labels_of_expected_occupation: list[str]
    number_of_top_skills: int
    number_of_duplicate_top_skills: int
    """
    The same skill more than once in the top skills, with the UUIDs of different taxonomy models.
    """
    reranker_status: Optional[RerankerStatus]
    top_skills_precision: float
    essential_skills_recall: Optional[float]
    """
    None if the expected occupation has no essential skills.
    """
    duration_seconds: float

    model_config = ConfigDict(extra="forbid")


class HahuSkillLinkerVariantSummary(BaseModel):
    """
    The averages of the run results of one skill linker variant.
    """

    skill_linker_variant_name: str
    number_of_runs: int
    occupation_found_at_first_rank_rate: float
    occupation_found_rate: float
    top_skills_precision: float
    essential_skills_recall: float
    average_number_of_top_skills: float
    runs_with_duplicate_top_skills_rate: float
    reranker_succeeded_rate: Optional[float]
    """
    None if the skill linker variant does not rerank.
    """
    average_duration_seconds: float

    model_config = ConfigDict(extra="forbid")

    @staticmethod
    def from_run_results(skill_linker_variant_name: str,
                         run_results: list[HahuSkillLinkerRunResult]) -> "HahuSkillLinkerVariantSummary":
        number_of_runs = len(run_results)
        essential_skills_recalls = [run_result.essential_skills_recall for run_result in run_results
                                    if run_result.essential_skills_recall is not None]
        reranker_statuses = [run_result.reranker_status for run_result in run_results
                             if run_result.reranker_status is not None]
        return HahuSkillLinkerVariantSummary(
            skill_linker_variant_name=skill_linker_variant_name,
            number_of_runs=number_of_runs,
            occupation_found_at_first_rank_rate=_average(
                [float(run_result.occupation_found_at_first_rank) for run_result in run_results]),
            occupation_found_rate=_average([float(run_result.occupation_found) for run_result in run_results]),
            top_skills_precision=_average([run_result.top_skills_precision for run_result in run_results]),
            essential_skills_recall=_average(essential_skills_recalls),
            average_number_of_top_skills=_average(
                [float(run_result.number_of_top_skills) for run_result in run_results]),
            runs_with_duplicate_top_skills_rate=_average(
                [float(run_result.number_of_duplicate_top_skills > 0) for run_result in run_results]),
            reranker_succeeded_rate=(_average([float(status == "succeeded") for status in reranker_statuses])
                                     if reranker_statuses else None),
            average_duration_seconds=_average([run_result.duration_seconds for run_result in run_results]),
        )


def _average(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _get_skill_identifiers(skill: SkillEntity) -> set[str]:
    """
    The identifiers of the skill that are shared across taxonomy models: its UUID, origin UUID and UUID history.
    """
    skill_identifiers = {skill.UUID, *(skill.UUIDHistory or [])}
    if skill.originUUID:
        skill_identifiers.add(skill.originUUID)
    return skill_identifiers


def _get_skill_key(skill: SkillEntity) -> str:
    """
    A key that identifies the skill across taxonomy models.
    """
    return skill.originUUID or skill.UUID


def load_hahu_test_cases() -> list[HahuSkillLinkerTestCase]:
    """
    Load a random sample of the hahu test set, downloaded from Hugging Face if no local copy is given.
    """
    dataset_file = hf_hub_download(repo_id=HAHU_DATASET_REPOSITORY_ID, filename=HAHU_DATASET_FILENAME,
                                   repo_type="dataset", revision=HAHU_DATASET_REVISION)
    with open(dataset_file, newline="", encoding="utf-8") as dataset:
        dataset_rows = [row for row in csv.DictReader(dataset)
                        if row["title"] and row["synthetic_query"] and row["esco_code"]]
    sampled_rows = random.Random(HAHU_SAMPLE_SEED).sample(  # nosec B311 # reproducible sampling of test cases
        dataset_rows, k=min(HAHU_SAMPLE_SIZE, len(dataset_rows)))
    return [HahuSkillLinkerTestCase(name=f"hahu_{row['ID']}",
                                    hahu_id=int(row["ID"]),
                                    given_experience_title=row["title"],
                                    given_responsibilities=[row["synthetic_query"]],
                                    expected_occupation_code=row["esco_code"])
            for row in sampled_rows]


async def _get_expected_occupation_skills(occupation_skill_search_service: OccupationSkillSearchService,
                                          occupation_code: str) -> Optional[ExpectedOccupationSkills]:
    """
    :return: The skills of the occupation, None if the occupation is not in the taxonomy.
    """
    number_of_attempts = 3
    for attempt in range(number_of_attempts):
        try:
            occupation_skills = await occupation_skill_search_service.get_by_esco_code(code=occupation_code)
            break
        except Exception as e:  # pylint: disable=broad-except
            # a transient database error (e.g. a cancelled operation) should not fail the whole evaluation
            if attempt == number_of_attempts - 1:
                raise
            logger.warning("Retrying to get the skills of occupation %s after error: %s", occupation_code, e)
            await asyncio.sleep(2 ** attempt)
    if not occupation_skills:
        return None
    associated_skills = occupation_skills[0].associated_skills
    return ExpectedOccupationSkills(
        occupation_label=occupation_skills[0].occupation.preferredLabel,
        number_of_essential_skills=sum(1 for skill in associated_skills if skill.relationType == "essential"),
        essential_skill_identifiers=frozenset(skill_identifier
                                              for skill in associated_skills if skill.relationType == "essential"
                                              for skill_identifier in _get_skill_identifiers(skill)),
        all_skill_identifiers=frozenset(skill_identifier
                                        for skill in associated_skills
                                        for skill_identifier in _get_skill_identifiers(skill)),
    )


async def _run_test_case(*, test_case: HahuSkillLinkerTestCase,
                         expected_occupation_skills: ExpectedOccupationSkills,
                         skill_linker_under_test: SkillLinkerUnderTest,
                         maximum_number_of_top_skills: int) -> HahuSkillLinkerRunResult:
    start_time = time.monotonic()
    skill_linking_outcome = await skill_linker_under_test.link(test_case.to_experience_to_link())
    duration_seconds = time.monotonic() - start_time

    top_skills = skill_linking_outcome.response.top_skills
    top_skills_of_expected_occupation = [
        skill for skill in top_skills
        if _get_skill_identifiers(skill) & expected_occupation_skills.all_skill_identifiers]
    essential_skill_keys_found = {
        _get_skill_key(skill) for skill in top_skills
        if _get_skill_identifiers(skill) & expected_occupation_skills.essential_skill_identifiers}
    number_of_essential_skills_to_find = min(maximum_number_of_top_skills,
                                             expected_occupation_skills.number_of_essential_skills)
    matched_occupation_codes = skill_linking_outcome.matched_occupation_codes
    return HahuSkillLinkerRunResult(
        test_case_name=test_case.name,
        skill_linker_variant_name=skill_linker_under_test.variant.name,
        experience_title=test_case.given_experience_title,
        expected_occupation_code=test_case.expected_occupation_code,
        expected_occupation_label=expected_occupation_skills.occupation_label,
        matched_occupation_codes=matched_occupation_codes,
        occupation_found_at_first_rank=(bool(matched_occupation_codes)
                                        and matched_occupation_codes[0] == test_case.expected_occupation_code),
        occupation_found=test_case.expected_occupation_code in matched_occupation_codes,
        top_skill_labels=[skill.preferredLabel for skill in top_skills],
        top_skill_labels_of_expected_occupation=[skill.preferredLabel for skill in top_skills_of_expected_occupation],
        number_of_top_skills=len(top_skills),
        number_of_duplicate_top_skills=len(top_skills) - len({_get_skill_key(skill) for skill in top_skills}),
        reranker_status=skill_linking_outcome.reranker_status,
        top_skills_precision=len(top_skills_of_expected_occupation) / len(top_skills) if top_skills else 0.0,
        essential_skills_recall=(len(essential_skill_keys_found) / number_of_essential_skills_to_find
                                 if number_of_essential_skills_to_find else None),
        duration_seconds=round(duration_seconds, 2),
    )


def pytest_generate_tests(metafunc: pytest.Metafunc):
    """
    Parametrize the evaluation with the skill linker variants to run (see skip_force in SKILL_LINKER_VARIANTS).
    """
    if "skill_linker_variant" in metafunc.fixturenames:
        skill_linker_variants = get_skill_linker_variants_to_run(SKILL_LINKER_VARIANTS)
        metafunc.parametrize("skill_linker_variant", skill_linker_variants,
                             ids=[skill_linker_variant.name for skill_linker_variant in skill_linker_variants])


@pytest.fixture(scope="module")
def hahu_test_cases() -> list[HahuSkillLinkerTestCase]:
    return get_test_cases_to_run(load_hahu_test_cases())


@pytest.fixture(scope="module")
def expected_occupation_skills_by_code() -> dict[str, Optional[ExpectedOccupationSkills]]:
    """
    The skills of the expected occupations, shared by the variants so that they are fetched only once.
    """
    return {}


@pytest.fixture(scope="module")
def hahu_variant_summaries(request: pytest.FixtureRequest):
    """
    Collects the summary of every skill linker variant, and reports them side by side at the end of the module.
    """
    variant_summaries: list[HahuSkillLinkerVariantSummary] = []
    yield variant_summaries

    report_lines = ["", "Hahu skill linker evaluation (rates are averages over the runs of each variant):",
                    f"{'variant':45} {'runs':>5} {'occupation@1':>13} {'occupation':>11} {'precision':>10} {'essential recall':>17} "
                    f"{'top skills':>11} {'duplicates':>11} {'reranked':>9} {'seconds':>8}"]
    for variant_summary in variant_summaries:
        reranker_succeeded_rate = (f"{variant_summary.reranker_succeeded_rate:.0%}"
                                   if variant_summary.reranker_succeeded_rate is not None else "n/a")
        report_lines.append(
            f"{variant_summary.skill_linker_variant_name:45} {variant_summary.number_of_runs:>5} "
            f"{variant_summary.occupation_found_at_first_rank_rate:>13.1%} {variant_summary.occupation_found_rate:>11.1%} "
            f"{variant_summary.top_skills_precision:>10.1%} "
            f"{variant_summary.essential_skills_recall:>17.1%} {variant_summary.average_number_of_top_skills:>11.1f} "
            f"{variant_summary.runs_with_duplicate_top_skills_rate:>11.1%} {reranker_succeeded_rate:>9} "
            f"{variant_summary.average_duration_seconds:>8.1f}")
    logging.info("\n".join(report_lines))
    terminal_reporter = request.config.pluginmanager.get_plugin("terminalreporter")
    if terminal_reporter is not None:
        terminal_reporter.write_line("\n".join(report_lines))


@pytest.mark.asyncio
@pytest.mark.evaluation_test("gemini-3.5-flash-lite/")
async def test_hahu_skill_linker(skill_linker_variant: SkillLinkerVariant,
                                 hahu_test_cases: list[HahuSkillLinkerTestCase],
                                 expected_occupation_skills_by_code: dict[str, Optional[ExpectedOccupationSkills]],
                                 hahu_variant_summaries: list[HahuSkillLinkerVariantSummary],
                                 setup_search_services: Awaitable[SearchServices],
                                 common_folder_path: str):
    search_services = await setup_search_services
    # GIVEN the skill linker variant, configured to return the same number of top skills as in the application
    given_pipeline_config = ExperiencePipelineConfig()
    maximum_number_of_top_skills = (given_pipeline_config.number_of_clusters
                                    * given_pipeline_config.number_of_top_skills_to_pick_per_cluster)
    skill_linker_under_test = create_skill_linker_under_test(
        variant=skill_linker_variant,
        search_services=search_services,
        pipeline_config=given_pipeline_config,
        classifier_config=ClassifierSkillLinkerConfig(number_of_top_skills=maximum_number_of_top_skills))

    # AND the hahu test cases whose expected occupation is in the taxonomy
    for test_case in hahu_test_cases:
        if test_case.expected_occupation_code not in expected_occupation_skills_by_code:
            expected_occupation_skills_by_code[test_case.expected_occupation_code] = \
                await _get_expected_occupation_skills(search_services.occupation_skill_search_service,
                                                      test_case.expected_occupation_code)
    test_cases_to_run = [test_case for test_case in hahu_test_cases
                         if expected_occupation_skills_by_code[test_case.expected_occupation_code] is not None]
    logging.info("Running %d of the %d hahu test cases, the others have an occupation that is not in the taxonomy",
                 len(test_cases_to_run), len(hahu_test_cases))

    # AND the locale of the test cases (the hahu test set is in English), the concurrent runs inherit it
    get_i18n_manager().set_locale(Locale.EN_US)

    # WHEN the skill linker links every test case
    concurrency_limit = asyncio.Semaphore(CONCURRENT_SKILL_LINKINGS)
    run_results: list[HahuSkillLinkerRunResult] = []
    failed_test_case_names: list[str] = []
    results_file_path = f"{common_folder_path}hahu_skill_linker_{skill_linker_variant.name}.jsonl"

    async def _run_and_record(test_case: HahuSkillLinkerTestCase):
        async with concurrency_limit:
            try:
                run_result = await _run_test_case(
                    test_case=test_case,
                    expected_occupation_skills=expected_occupation_skills_by_code[test_case.expected_occupation_code],
                    skill_linker_under_test=skill_linker_under_test,
                    maximum_number_of_top_skills=maximum_number_of_top_skills)
            except Exception as e:  # pylint: disable=broad-except
                logging.exception("The %s skill linker failed on %s: %s", skill_linker_variant.name, test_case.name, e)
                failed_test_case_names.append(test_case.name)
                return
            run_results.append(run_result)

    await asyncio.gather(*(_run_and_record(test_case) for test_case in test_cases_to_run))

    # record the results, for comparing the variants per test case
    with open(results_file_path, "w", encoding="utf-8") as results_file:
        for run_result in sorted(run_results, key=lambda result: result.test_case_name):
            results_file.write(run_result.model_dump_json() + "\n")
    hahu_variant_summaries.append(HahuSkillLinkerVariantSummary.from_run_results(skill_linker_variant.name, run_results))
    logging.info("The run results of the %s skill linker are in %s", skill_linker_variant.name, results_file_path)

    # THEN the skill linker linked every test case without failing
    assert failed_test_case_names == []
    # AND the reranker never failed, otherwise the variant was partly evaluated with the classifier ranking
    failed_reranking_test_case_names = [run_result.test_case_name for run_result in run_results
                                        if run_result.reranker_status == "failed"]
    assert failed_reranking_test_case_names == []
