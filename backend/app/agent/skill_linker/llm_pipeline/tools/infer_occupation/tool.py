import asyncio
import logging
import re
import time
from typing import Awaitable, Optional

from app.agent.experience.work_type import WorkType
from app.context_vars import user_language_ctx_var
from app.countries import Country
from app.i18n.swahili_mapping import SwahiliMappingService
from app.i18n.types import Locale
from app.vector_search.esco_entities import OccupationEntity, OccupationSkillEntity
from app.vector_search.esco_search_service import OccupationSkillSearchService, OccupationSearchService
from app.vector_search.similarity_search_service import FilterSpec
from ._contextualization_llm import _ContextualizationLLM
from ._occupation_ranker import _OccupationRanker
from .types import InferOccupationToolOutput


class InferOccupationTool:

    def __init__(
            self, *,
            occupation_skill_search_service: OccupationSkillSearchService,
            occupation_search_service: Optional[OccupationSearchService]
    ):
        self._logger = logging.getLogger(self.__class__.__name__)
        self._occupation_skill_search_service = occupation_skill_search_service
        self._occupation_search_service = occupation_search_service

    async def execute(self, *,
                      experience_title: str,
                      company: Optional[str] = None,
                      work_type: Optional[WorkType] = None,
                      responsibilities: list[str],
                      country_of_interest: Country,
                      number_of_titles: int,
                      top_k: int,
                      top_p: int
                      ) -> InferOccupationToolOutput:
        """
        Finds the top_k matching occupations to the experience title, company, work type and responsibilities and country of interest.
        1. Contextualize the experience title based on the country of interest, company, work type and responsibilities
          and infer the contextual title.
        2. Search for the top_p occupations matching the title
        2.1 Search for the top_p occupations matching the experience title
        2.2 Search for the top_p occupations matching the contextual title
        3. Filter out the irrelevant occupations based on the responsibilities and keep the top_k most relevant ones
        4. Load the associated skills of the top_k occupations only. Loading the skills of every candidate takes
          enough memory to crash the backend.
        """
        start_time = time.time()
        last_time = time.time()
        llm_stats = []
        
        # 1. Contextualize the experience title based on the country of interest, company, work type and responsibilities
        #    and infer the contextual title.
        contextualization_llm = _ContextualizationLLM(
            country_of_interest=country_of_interest,
            logger=self._logger)
        contextualization_response = await contextualization_llm.execute(
            experience_title=experience_title,
            company=company,
            work_type=work_type,
            responsibilities=responsibilities,
            number_of_titles=number_of_titles
        )
        llm_stats.extend(contextualization_response.llm_stats)
        
        # 2. Search for the top_p occupations matching the title
        #  creates a set to remove duplicates and convert to lowercase as the esco titles in the db are lowercase, and
        #  using a different case yields imprecise results
        titles: set[str] = {experience_title.strip().lower()}.union(
            {title.strip().lower() for title in contextualization_response.contextual_titles})

        # Dual-query retrieval for Swahili input (M3):
        # When the active locale is Swahili, normalize Swahili titles and add the
        # English-normalized versions to the search set alongside the originals.
        try:
            is_swahili = user_language_ctx_var.get() == Locale.SW_KE
        except LookupError:
            is_swahili = False
        if is_swahili:
            mapping_service = SwahiliMappingService.get_instance()
            normalized_titles: set[str] = set()
            for title in list(titles):
                result = mapping_service.normalize(title)
                if result.matched and result.normalized.lower() != title:
                    normalized_titles.add(result.normalized.strip().lower())
            if normalized_titles:
                self._logger.info(
                    "Dual-query: adding %d normalized titles for Swahili input: %s",
                    len(normalized_titles), normalized_titles
                )
                titles = titles.union(normalized_titles)

        # Filter out empty titles to avoid calling embeddings with empty text
        titles_before_filtering = len(titles)
        titles = {t for t in titles if t}
        titles_after_filtering = len(titles)
        # log warnings for titles that were filtered out for being empty
        if titles_after_filtering < titles_before_filtering:
            self._logger.warning("Filtered out empty titles during Occupation inference",
                                 extra={"experience_title": experience_title, "company": company,
                                        "work_type": work_type, "responsibilities": responsibilities,
                                        "country_of_interest": country_of_interest,
                                        "titles_before_filtering": titles_before_filtering,
                                        "titles_after_filtering": titles_after_filtering,
                                        "number_of_titles": number_of_titles, "top_p": top_p})

        self._logger.debug("Contextualizing the experience title took %.2f seconds", time.time() - last_time)
        last_time = time.time()
        
        # create a task for each title
        # search for the top_p matching occupations for each title initially, and later filter out the irrelevant ones
        tasks = [(title, self._occupation_skill_search_service.search_occupations(query=title, k=top_p))
                 for title in titles]
        if work_type == WorkType.UNSEEN_UNPAID or work_type is None:
            # get the UUIDs of the unseen occupations from the taxonomy domain
            unseen_occupations = await self._occupation_search_service.get_by_esco_code(code=re.compile("^I.*"))
            filter_spec = FilterSpec(UUID=[occupation.UUID for occupation in unseen_occupations])
            unseen_tasks = [
                (f"{title} (unseen occupations)",
                 self._occupation_skill_search_service.search_occupations(query=title, k=top_p, filter_spec=filter_spec))
                for title in titles
            ]
            tasks.extend(unseen_tasks)

        found_occupations = await self._gather_successful(tasks, action="search the occupations for title")
        candidate_occupations = _flatten_unique(found_occupations)

        self._logger.debug("Finding the top_p occupations for the contextualized titles took %.2f seconds",
                           time.time() - last_time)
        last_time = time.time()

        # 3. Filter out the irrelevant occupations based on the responsibilities and keep the top_k most relevant ones
        occupation_ranker = _OccupationRanker()
        relevant_occupations_output = await occupation_ranker.execute(
            job_titles=list(titles),
            occupations=candidate_occupations,
            responsibilities=responsibilities,
            top_k=top_k
        )
        llm_stats.extend(relevant_occupations_output.llm_stats)
        relevant_occupations_uuids = {occupation.UUID for occupation in relevant_occupations_output.most_relevant}
        relevant_occupations = [occupation for occupation in candidate_occupations
                                if occupation.UUID in relevant_occupations_uuids]
        self._logger.debug("Filter out the irrelevant occupations took %.2f seconds", time.time() - last_time)
        last_time = time.time()

        # 4. Load the associated skills of the most relevant occupations only.
        #    Each occupation is loaded in its own call, so that if one fails, the others keep their skills.
        loaded_occupations_skills = await self._gather_successful(
            [(occupation.preferredLabel,
              self._occupation_skill_search_service.get_skills_of_occupations(occupations=[occupation]))
             for occupation in relevant_occupations],
            action="load the skills of occupation")
        relevant_occupations_skills: list[OccupationSkillEntity] = [
            occupation_skills for loaded in loaded_occupations_skills for occupation_skills in loaded]
        self._logger.debug("Loading the skills of the relevant occupations took %.2f seconds", time.time() - last_time)

        result = InferOccupationToolOutput(
            contextual_titles=contextualization_response.contextual_titles,
            esco_occupations=relevant_occupations_skills,
            responsibilities=responsibilities,
            llm_stats=llm_stats
        )
        self._logger.info("Occupation inference took %.2f seconds in total", time.time() - start_time)
        return result

    async def _gather_successful[T](self, tasks: list[tuple[str, Awaitable[T]]], *, action: str) -> list[T]:
        """
        Run the tasks concurrently and return the results of the ones that succeed, in order.
        A failed task is logged and skipped, so that it does not fail the others.
        :param tasks: The tasks to run, each with the name of what it works on, to identify it in the logs.
        :param action: What the tasks do, for the logs.
        """
        results = await asyncio.gather(*(task for _, task in tasks), return_exceptions=True)
        successful_results: list[T] = []
        for (name, _), result in zip(tasks, results):
            if isinstance(result, BaseException):
                if not isinstance(result, Exception):
                    raise result
                self._logger.error("Failed to %s '%s'. Error: %s", action, name, result, exc_info=result)
            else:
                successful_results.append(result)
        return successful_results


def _flatten_unique(occupation_lists: list[list[OccupationEntity]]) -> list[OccupationEntity]:
    """Flatten the lists, keeping the first occurrence of each occupation based on its UUID."""
    unique_occupations: dict[str, OccupationEntity] = {}
    for occupations in occupation_lists:
        for occupation in occupations:
            unique_occupations.setdefault(occupation.UUID, occupation)
    return list(unique_occupations.values())
