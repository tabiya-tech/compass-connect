import logging
from typing import Optional, Awaitable

import pytest
from pydantic import BaseModel, ConfigDict, Field

from app.agent.experience.work_type import WorkType
from app.agent.skill_linker.classifier import ClassifierSkillLinkerConfig
from app.agent.skill_linker.config import SkillLinkerType
from app.agent.skill_linker.llm_pipeline import ExperiencePipelineConfig
from app.countries import Country
from app.i18n.translation_service import get_i18n_manager
from app.i18n.types import Locale
from app.vector_search.vector_search_dependencies import SearchServices
from common_libs.test_utilities.guard_caplog import guard_caplog, assert_log_error_warnings
from evaluation_tests.compass_test_case import CompassTestCase
from evaluation_tests.get_test_cases_to_run_func import get_test_cases_to_run
from evaluation_tests.skill_linker.skill_linker_under_test import ExperienceToLink, SkillLinkerVariant, \
    create_skill_linker_under_test, get_skill_linker_variants_to_run, SKILL_LINKER_VARIANTS


class ExperiencePipelineTestCase(CompassTestCase):
    given_experience_title: str
    given_responsibilities: list[str]
    given_company_name: Optional[str]
    given_country_of_interest: Country
    given_work_type: WorkType
    expected_top_skills: list[str]


test_cases = [
    ExperiencePipelineTestCase(
        name="Baker (I sell bread)",
        given_experience_title="Baker",
        given_company_name="Baker's Delight",
        given_responsibilities=["I sell bread"],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.FORMAL_SECTOR_UNPAID_TRAINEE_WORK,
        expected_top_skills=["advise customers on bread"]
    ),
    ExperiencePipelineTestCase(
        name="Baker",
        given_experience_title="Baker",
        given_company_name="Baker's Delight",
        given_responsibilities=["I bake bread", "I clean my work place", "I order supplies", "I sell bread", "I talk to customers"],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.FORMAL_SECTOR_UNPAID_TRAINEE_WORK,
        expected_top_skills=['communicate with customers',
                             'maintain work area cleanliness',
                             'order supplies',
                             'prepare bakery products',
                             'prepare bread products']
    ),
    ExperiencePipelineTestCase(
        name="Help Parents",
        given_experience_title="Help parents",
        given_company_name="",
        given_responsibilities=["I help my parents with the house chores", "I do cleaning", "I do the laundry",
                                "I do the shopping", "I do the cooking",
                                "I drive them to the doctor", "I help them with their medication",
                                ],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=[]
    ),
    ExperiencePipelineTestCase(
        name="Project manager",
        given_experience_title="PM",
        given_company_name="University of Greenwich",
        given_responsibilities=["I manage the project",
                                "I make sure the project is on time",
                                "I make sure the project is on budget",
                                "I remove obstacles for the team",
                                "I talk to the team",
                                "I talk to the client",
                                "I write reports",
                                "I present the status to the client",
                                "I make sure stay on scope",
                                "I ensure the quality",
                                "I manage risks",
                                "I handle communication with stakeholders",
                                ],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT,
        expected_top_skills=[]
    ),
    ExperiencePipelineTestCase(
        name="GDE Brigade member",
        given_experience_title="GDE Brigade member",
        given_company_name="Gauteng Department of Education",
        given_responsibilities=["I make sure everyone follows the Covid-19 rules.",
                                "I keep an eye on the kids to make sure they stay apart from each other.",
                                "I check and record temperatures and other health signs.",
                                "I clean and disinfect students, teachers, and visitors.",
                                "I put together weekly and monthly reports."],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT,
        expected_top_skills=['communicate health and safety measures',
                             'disinfect surfaces',
                             'measure temperature',
                             'supervise children',
                             'write work-related reports']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I42_3",
        given_experience_title="I fill my grandma’s taxes",
        given_company_name="Home",
        given_responsibilities=['Maintain accurate financial records for dependent adults.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['maintain statutory books']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I42_2",
        given_experience_title="I give my uncle his medication ",
        given_company_name="Home",
        given_responsibilities=['Maintain a clean and sanitary environment to ensure my uncle\'s well-being.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['hygiene in a health care setting']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I42_5",
        given_experience_title="I keep an eye on my Grandpa",
        given_company_name="Home",
        given_responsibilities=["Maintain Grandpa's laundry needs."],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['wash the laundry']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I34_2",
        given_experience_title="I dry the laundry ",
        given_company_name="Home",
        given_responsibilities=['Inspect clothing to determine appropriate drying methods.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['evaluate garment quality']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I34_1",
        given_experience_title="I clean the sheets ",
        given_company_name="Home",
        given_responsibilities=['Inspect garments for damage before washing.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['evaluate garment quality']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I34_4",
        given_experience_title="I clean my shoes",
        given_company_name="Home",
        given_responsibilities=['Repair and restore damaged clothing and footwear to a presentable condition.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['manufacture wearing apparel products']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I32_1",
        given_experience_title="I clean the windows ",
        given_company_name="Home",
        given_responsibilities=['Maintain an adequate supply of cleaning materials.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['maintain inventory of cleaning supplies']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I32_2",
        given_experience_title="I take away the snow around the house",
        given_company_name="Home",
        given_responsibilities=['Efficiently manage time to complete outdoor cleaning tasks.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['manage time in landscaping']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I31_1",
        given_experience_title="I make cookies for my daughter",
        given_company_name="Home",
        given_responsibilities=['Prepare meals and snacks while adhering to strict food safety standards.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['comply with food safety and hygiene']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I31_4",
        given_experience_title="I put fruits in bocals to store them for the winter.",
        given_company_name="Home",
        given_responsibilities=['Maintain food safety and hygiene standards when storing and preserving food.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['comply with food safety and hygiene']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I35_1",
        given_experience_title="I pay my bills online. ",
        given_company_name="Home",
        given_responsibilities=['Track and reconcile financial transactions to ensure timely bill payments.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['trace financial transactions']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I37_2",
        given_experience_title="I look for a hairdresser for my mom and pay for an appointment.",
        given_company_name="Home",
        given_responsibilities=['Negotiate pricing and services with potential hairdressers to find the best value for your mother.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['sales argumentation']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I52_4",
        given_experience_title="I help my church with accounting. ",
        given_company_name="Home",
        given_responsibilities=['Maintain accurate financial records in compliance with legal requirements.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['maintain statutory books']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I52_2",
        given_experience_title="I sell cake at my dauther’s school baking parties",
        given_company_name="Home",
        given_responsibilities=['Maintain a consistent supply of cleaning materials for the kitchen.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['maintain inventory of cleaning supplies']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I52_1",
        given_experience_title="I help clean the beach after a storm. ",
        given_company_name="Home",
        given_responsibilities=['Remove debris and debris-laden surfaces to restore the beach to a clean and safe condition.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['remove road surface']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I51_4",
        given_experience_title="I check on my eldery neighboor when it’s very hot outside. ",
        given_company_name="Home",
        given_responsibilities=['Assist with laundry tasks to maintain a clean and comfortable environment.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['wash the laundry']
    ),
    ExperiencePipelineTestCase(
        name="Icatus I51_5",
        given_experience_title="I replace my uncle in his shop when he is away. ",
        given_company_name="Home",
        given_responsibilities=['Provide excellent customer service to ensure a positive shopping experience.'],
        given_country_of_interest=Country.SOUTH_AFRICA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=['guarantee customer satisfaction']
    ),
    ExperiencePipelineTestCase(
        name="argentina_asistente_ventas",
        given_experience_title="Asistente de ventas",
        locale=Locale.ES_AR,
        given_company_name="Local de mi viejo",
        given_responsibilities=["Limpiar el lugar", "Manejar la guita", "Tratar con proveedores", "Contabilidad básica", "Venta de productos", "Empaquetar pedidos"],
        given_country_of_interest=Country.ARGENTINA,
        given_work_type=WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT,
        expected_top_skills=[]
    ),
    ExperiencePipelineTestCase(
        name="argentina_casa_madre",
        locale=Locale.ES_AR,
        given_experience_title="Trabajo en casa",
        given_company_name="Casa de mi madre",
        given_responsibilities=["Limpiar", "Comprar suministros", "Preparar la comida", "Barrer la casa", "Lavar la loza"],
        given_country_of_interest=Country.ARGENTINA,
        given_work_type=WorkType.UNSEEN_UNPAID,
        expected_top_skills=[]
    ),
]


class SkillLinkerVariantResults(BaseModel):
    """
    The results of the runs of one skill linker variant.
    """
    number_of_runs: int = 0
    number_of_passed_runs: int = 0
    number_of_expected_skills: int = 0
    number_of_expected_skills_found: int = 0
    failed_test_case_names: list[str] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


def pytest_generate_tests(metafunc: pytest.Metafunc):
    """
    Parametrize the evaluation with the skill linker variants to run (see skip_force in SKILL_LINKER_VARIANTS).
    """
    if "skill_linker_variant" in metafunc.fixturenames:
        skill_linker_variants = get_skill_linker_variants_to_run(SKILL_LINKER_VARIANTS)
        metafunc.parametrize("skill_linker_variant", skill_linker_variants,
                             ids=[skill_linker_variant.name for skill_linker_variant in skill_linker_variants])


@pytest.fixture(scope="module")
def skill_linker_results(request: pytest.FixtureRequest):
    """
    Collects the results of every run per skill linker variant (keyed by its name), and reports the success rate
    of each linker at the end of the module, so that the linkers can be compared on the same test cases.
    """
    results_by_variant_name: dict[str, SkillLinkerVariantResults] = {}
    yield results_by_variant_name

    report_lines = ["", "Experience pipeline success rate per skill linker:"]
    for skill_linker_variant_name, variant_results in results_by_variant_name.items():
        pass_rate = (variant_results.number_of_passed_runs / variant_results.number_of_runs
                     if variant_results.number_of_runs else 0.0)
        expected_skills_recall = (variant_results.number_of_expected_skills_found / variant_results.number_of_expected_skills
                                  if variant_results.number_of_expected_skills else 1.0)
        report_lines.append(
            f" - {skill_linker_variant_name}: {variant_results.number_of_passed_runs}/{variant_results.number_of_runs} "
            f"runs passed ({pass_rate:.0%}), expected skills found: {variant_results.number_of_expected_skills_found}/"
            f"{variant_results.number_of_expected_skills} ({expected_skills_recall:.0%})")
        if variant_results.failed_test_case_names:
            report_lines.append(f"     failed: {', '.join(sorted(set(variant_results.failed_test_case_names)))}")
    logging.info("\n".join(report_lines))
    terminal_reporter = request.config.pluginmanager.get_plugin("terminalreporter")
    if terminal_reporter is not None:
        terminal_reporter.write_line("\n".join(report_lines))


@pytest.mark.asyncio
@pytest.mark.evaluation_test("gemini-3.5-flash-lite/")
@pytest.mark.repeat(3)
@pytest.mark.parametrize("test_case", get_test_cases_to_run(test_cases), ids=[test_case.name for test_case in get_test_cases_to_run(test_cases)])
async def test_skill_linker(test_case: ExperiencePipelineTestCase,
                            skill_linker_variant: SkillLinkerVariant,
                            setup_search_services: Awaitable[SearchServices],
                            skill_linker_results: dict[str, SkillLinkerVariantResults],
                            caplog: pytest.LogCaptureFixture):
    search_services = await setup_search_services
    given_pipeline_config = ExperiencePipelineConfig()
    given_classifier_config = ClassifierSkillLinkerConfig()
    skill_linker_under_test = create_skill_linker_under_test(variant=skill_linker_variant,
                                                             search_services=search_services,
                                                             pipeline_config=given_pipeline_config,
                                                             classifier_config=given_classifier_config)
    get_i18n_manager().set_locale(test_case.locale)
    variant_results = skill_linker_results.setdefault(skill_linker_variant.name, SkillLinkerVariantResults())

    # Set the capl-og at the level in question - 1 to ensure that the root logger is set to the correct level.
    # However, this is not enough as a logger can be set up in the agent in such a way that it does not propagate
    # the log messages to the root logger. For this reason, we add additional guards.
    with caplog.at_level(logging.INFO):
        # Guards to ensure that the loggers are correctly set up,
        guard_caplog(logger=skill_linker_under_test.logger, caplog=caplog)
        # When the skill linker is called with the given experience and responsibilities
        skill_linking_outcome = await skill_linker_under_test.link(ExperienceToLink(
            experience_title=test_case.given_experience_title,
            responsibilities=test_case.given_responsibilities,
            company_name=test_case.given_company_name,
            country_of_interest=test_case.given_country_of_interest,
            work_type=test_case.given_work_type,
        ))
        response = skill_linking_outcome.response

        # Then the expected top skills are returned
        actual_top_skill_preferred_labels = [skill.preferredLabel for skill in response.top_skills]

        logging.log(logging.INFO, "Skill linker: %s", skill_linker_variant.name)
        logging.log(logging.INFO, "Found Skills Occupations (labels): \n -%s", "\n -".join(sorted(actual_top_skill_preferred_labels)))
        logging.log(logging.INFO, "Expected Skills (labels): \n -%s", "\n -".join(sorted(test_case.expected_top_skills)))

        # record the run for the success rate of the skill linker
        found_expected_skills = set(test_case.expected_top_skills) & set(actual_top_skill_preferred_labels)
        is_success = len(found_expected_skills) == len(set(test_case.expected_top_skills))
        variant_results.number_of_runs += 1
        variant_results.number_of_passed_runs += int(is_success)
        variant_results.number_of_expected_skills += len(set(test_case.expected_top_skills))
        variant_results.number_of_expected_skills_found += len(found_expected_skills)
        if not is_success:
            variant_results.failed_test_case_names.append(test_case.name)

        # AND the expected top skills are in the actual top skills
        if not is_success:
            # do the assertion in a way that the test fails and the diff can be shown in the IDE
            assert sorted(actual_top_skill_preferred_labels) == sorted(test_case.expected_top_skills)

        # AND the number of top skills returned matches the configuration of the skill linker
        if skill_linker_variant.skill_linker_type == SkillLinkerType.CLASSIFIER:
            # the classifier returns at most the configured number of top skills, depending on the entities it extracted
            assert 0 < len(actual_top_skill_preferred_labels) <= given_classifier_config.number_of_top_skills
        else:
            assert len(actual_top_skill_preferred_labels) == given_pipeline_config.number_of_clusters

        # AND the logs should not contain any errors
        assert_log_error_warnings(caplog=caplog, expect_errors_in_logs=False, expect_warnings_in_logs=True)
