import logging
import os
from abc import ABC, abstractmethod
from typing import Literal, Optional

import pytest
from pydantic import BaseModel, ConfigDict

from app.agent.experience.work_type import WorkType
from app.agent.skill_linker.classifier import ClassifierApiVersion, ClassifierClient, ClassifierSkillLinkerConfig
from app.agent.skill_linker.classifier.adapters.adapter import ClassifierMatches
from app.agent.skill_linker.classifier.linker import ClassifierSkillLinker
from app.agent.skill_linker.classifier.overview_generator import ExperienceOverviewGenerator
from app.agent.skill_linker.config import SkillLinkerType
from app.agent.skill_linker.linker import SkillLinkerResponse
from app.agent.skill_linker.llm_pipeline import ExperiencePipelineConfig, PipelineSkillLinker
from app.agent.skill_linker.llm_pipeline.types import ExperiencePipelineResponse
from app.agent.skill_linker.reranker import GoogleIdTokenProvider, LlmRerankerClient, SkillReranker
from app.countries import Country
from app.vector_search.esco_entities import SkillEntity
from app.vector_search.vector_search_dependencies import SearchServices


class SkillLinkerVariant(BaseModel):
    """
    A skill linker configuration to evaluate.
    """

    skill_linker_type: SkillLinkerType

    classifier_api_version: Optional[ClassifierApiVersion] = None
    """
    The classifier API version, only for the classifier skill linker.
    """

    reranked: bool = False
    """
    Whether the classifier candidates are reranked by the LLM reranker.
    """

    with_experience_overview: bool = False
    """
    Whether an experience overview is generated for the classifier and the reranker.
    """

    with_occupation_skill_expansion: bool = False
    """
    Whether the skills of the occupations matched by the classifier are added to the candidates.
    """

    skip_force: Optional[Literal["skip", "force", ""]] = None
    """
    If set to "skip", the variant is not run.
    If set to "force", only the forced variants are run.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    @property
    def name(self) -> str:
        if self.classifier_api_version is None:
            return self.skill_linker_type.value
        name = f"{self.skill_linker_type.value}_{self.classifier_api_version.value}"
        if self.reranked:
            name += "_reranked"
        if self.with_experience_overview:
            name += "_overview"
        if self.with_occupation_skill_expansion:
            name += "_expansion"
        return name


SKILL_LINKER_VARIANTS: list[SkillLinkerVariant] = [
    SkillLinkerVariant(skill_linker_type=SkillLinkerType.LLM_PIPELINE),
    SkillLinkerVariant(skill_linker_type=SkillLinkerType.CLASSIFIER,
                       classifier_api_version=ClassifierApiVersion.V1),
    SkillLinkerVariant(skill_linker_type=SkillLinkerType.CLASSIFIER,
                       classifier_api_version=ClassifierApiVersion.V2),
    # The reranked classifier, without and with the experience overview and the occupation skill expansion,
    # to measure what each of them adds.
    SkillLinkerVariant(skill_linker_type=SkillLinkerType.CLASSIFIER,
                       classifier_api_version=ClassifierApiVersion.V2,
                       reranked=True),
    SkillLinkerVariant(skill_linker_type=SkillLinkerType.CLASSIFIER,
                       classifier_api_version=ClassifierApiVersion.V2,
                       reranked=True,
                       with_experience_overview=True),
    SkillLinkerVariant(skill_linker_type=SkillLinkerType.CLASSIFIER,
                       classifier_api_version=ClassifierApiVersion.V2,
                       reranked=True,
                       with_occupation_skill_expansion=True),
    SkillLinkerVariant(skill_linker_type=SkillLinkerType.CLASSIFIER,
                       classifier_api_version=ClassifierApiVersion.V2,
                       reranked=True,
                       with_experience_overview=True,
                       with_occupation_skill_expansion=True),
]


def get_skill_linker_variants_to_run(skill_linker_variants: list[SkillLinkerVariant]) -> list[SkillLinkerVariant]:
    """
    :return: Only the forced variants if any variant is forced, otherwise the variants that are not skipped
             (the same rules as get_test_cases_to_run for the test cases).
    """
    forced_variants = [variant for variant in skill_linker_variants if variant.skip_force == "force"]
    if forced_variants:
        return forced_variants
    return [variant for variant in skill_linker_variants if variant.skip_force != "skip"]


class ExperienceToLink(BaseModel):
    """
    The experience information a skill linker gets.
    """

    experience_title: str
    responsibilities: list[str]
    company_name: Optional[str] = None
    country_of_interest: Country = Country.UNSPECIFIED
    work_type: WorkType

    model_config = ConfigDict(extra="forbid")


RerankerStatus = Literal["succeeded", "picked_no_skills", "failed"]


class SkillLinkingOutcome(BaseModel):
    """
    The response of a skill linker, with what the evaluations need to know about how it was produced.
    """

    response: SkillLinkerResponse

    matched_occupation_codes: list[str]
    """
    The codes of the occupations the skill linker matched the experience to, best first.
    """

    reranker_status: Optional[RerankerStatus] = None
    """
    The outcome of the LLM reranking, None if the skill linker does not rerank.
    A failed reranking silently falls back to the classifier ranking, so the evaluations must report it.
    """

    model_config = ConfigDict(extra="forbid")


class SkillLinkerUnderTest(ABC):
    """
    Runs a skill linker variant on an experience, and reports what the evaluations need beyond the skill linker
    response. A skill linker is created for every experience, so that experiences can be linked concurrently.
    """

    def __init__(self, variant: SkillLinkerVariant):
        self.variant = variant

    @property
    @abstractmethod
    def logger(self) -> logging.Logger:
        """
        The logger of the skill linker, to guard that the evaluations capture its logs.
        """
        raise NotImplementedError()

    @abstractmethod
    async def link(self, experience: ExperienceToLink) -> SkillLinkingOutcome:
        raise NotImplementedError()


class PipelineSkillLinkerUnderTest(SkillLinkerUnderTest):
    def __init__(self, *, variant: SkillLinkerVariant, search_services: SearchServices,
                 pipeline_config: ExperiencePipelineConfig):
        super().__init__(variant)
        self._search_services = search_services
        self._pipeline_config = pipeline_config

    @property
    def logger(self) -> logging.Logger:
        return logging.getLogger("ExperiencePipeline")

    async def link(self, experience: ExperienceToLink) -> SkillLinkingOutcome:
        skill_linker = PipelineSkillLinker(config=self._pipeline_config, search_services=self._search_services)
        # capture the pipeline response for the occupations it inferred
        pipeline = skill_linker._pipeline  # pylint: disable=protected-access
        execute_pipeline = pipeline.execute
        captured_pipeline_responses: list[ExperiencePipelineResponse] = []

        async def _execute_and_capture(**kwargs) -> ExperiencePipelineResponse:
            pipeline_response = await execute_pipeline(**kwargs)
            captured_pipeline_responses.append(pipeline_response)
            return pipeline_response

        pipeline.execute = _execute_and_capture
        response = await skill_linker.execute(**experience.model_dump())
        matched_occupation_codes = [occupation_skill.occupation.code
                                    for pipeline_response in captured_pipeline_responses
                                    for cluster_result in pipeline_response.cluster_results
                                    for occupation_skill in cluster_result.esco_occupations]
        return SkillLinkingOutcome(response=response, matched_occupation_codes=matched_occupation_codes)


class _RerankerStatusRecorder:
    """
    Wraps the reranker of one skill linker to record the outcome of the reranking.
    """

    def __init__(self, reranker: SkillReranker):
        self._reranker = reranker
        self.status: Optional[RerankerStatus] = None

    async def rerank(self, **kwargs) -> list[SkillEntity]:
        try:
            reranked_skills = await self._reranker.rerank(**kwargs)
        except Exception:
            self.status = "failed"
            raise
        self.status = "succeeded" if reranked_skills else "picked_no_skills"
        return reranked_skills


class ClassifierSkillLinkerUnderTest(SkillLinkerUnderTest):
    def __init__(self, *, variant: SkillLinkerVariant, search_services: SearchServices,
                 classifier_client: ClassifierClient, classifier_config: ClassifierSkillLinkerConfig,
                 reranker: Optional[SkillReranker]):
        super().__init__(variant)
        self._search_services = search_services
        self._classifier_client = classifier_client
        self._classifier_config = classifier_config
        self._reranker = reranker
        self._experience_overview_generator = ExperienceOverviewGenerator()

    @property
    def logger(self) -> logging.Logger:
        return logging.getLogger(ClassifierSkillLinker.__name__)

    async def link(self, experience: ExperienceToLink) -> SkillLinkingOutcome:
        reranker_status_recorder = _RerankerStatusRecorder(self._reranker) if self._reranker else None
        skill_linker = ClassifierSkillLinker(
            version=self.variant.classifier_api_version,
            client=self._classifier_client,
            skill_search_service=self._search_services.skill_search_service,
            occupation_skill_search_service=(self._search_services.occupation_skill_search_service
                                             if self.variant.with_occupation_skill_expansion else None),
            config=self._classifier_config,
            reranker=reranker_status_recorder,  # type: ignore[arg-type]
            overview_generator=(self._experience_overview_generator
                                if self.variant.with_experience_overview else None),
        )
        # capture the classifier matches for the occupations it matched
        adapter = skill_linker._adapter  # pylint: disable=protected-access
        classify = adapter.classify
        captured_classifier_matches: list[ClassifierMatches] = []

        async def _classify_and_capture(**kwargs) -> ClassifierMatches:
            classifier_matches = await classify(**kwargs)
            captured_classifier_matches.append(classifier_matches)
            return classifier_matches

        adapter.classify = _classify_and_capture
        response = await skill_linker.execute(**experience.model_dump())
        matched_occupation_codes = [occupation_match.esco_code
                                    for classifier_matches in captured_classifier_matches
                                    for occupation_match in classifier_matches.occupation_matches
                                    if occupation_match.esco_code]
        return SkillLinkingOutcome(response=response,
                                   matched_occupation_codes=matched_occupation_codes,
                                   reranker_status=reranker_status_recorder.status if reranker_status_recorder else None)


def create_skill_linker_under_test(*, variant: SkillLinkerVariant,
                                   search_services: SearchServices,
                                   pipeline_config: Optional[ExperiencePipelineConfig] = None,
                                   classifier_config: Optional[ClassifierSkillLinkerConfig] = None) -> SkillLinkerUnderTest:
    """
    Create the skill linker of the variant. The classifier variants call the real Tabiya classifier API and LLM
    reranker, the test is skipped if their configuration (CLASSIFIER_API_URL, CLASSIFIER_API_KEY, LLM_RERANKER_URL)
    is not set.
    """
    if variant.skill_linker_type == SkillLinkerType.LLM_PIPELINE:
        return PipelineSkillLinkerUnderTest(variant=variant, search_services=search_services,
                                            pipeline_config=pipeline_config or ExperiencePipelineConfig())

    classifier_api_url = os.getenv("CLASSIFIER_API_URL")
    classifier_api_key = os.getenv("CLASSIFIER_API_KEY")
    if not classifier_api_url or not classifier_api_key:
        pytest.skip(f"CLASSIFIER_API_URL and CLASSIFIER_API_KEY must be set to evaluate the {variant.name} skill linker")
    reranker: Optional[SkillReranker] = None
    if variant.reranked:
        # The reranker is called with the Google ID token of the current credentials.
        llm_reranker_url = os.getenv("LLM_RERANKER_URL")
        if not llm_reranker_url:
            pytest.skip(f"LLM_RERANKER_URL must be set to evaluate the {variant.name} skill linker")
        reranker = SkillReranker(client=LlmRerankerClient(
            base_url=llm_reranker_url, token_provider=GoogleIdTokenProvider(audience=llm_reranker_url)))
    return ClassifierSkillLinkerUnderTest(
        variant=variant,
        search_services=search_services,
        classifier_client=ClassifierClient(base_url=classifier_api_url, api_key=classifier_api_key),
        classifier_config=classifier_config or ClassifierSkillLinkerConfig(),
        reranker=reranker,
    )
