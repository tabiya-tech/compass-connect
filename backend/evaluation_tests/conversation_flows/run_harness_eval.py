#!/usr/bin/env python3
"""
Run the conversation evaluations over every persona and write one report.

    cd backend
    poetry run python -m evaluation_tests.conversation_flows.run_harness_eval \\
        --flow compass_lite --personas all --repeats 3 --out logs/harness_eval/$(date +%F)

This is the same code the pytest layer runs, over more conversations at once and with the results
gathered into a report a person can read. It exits non-zero when a threshold is missed, so it can
gate a nightly job without anything else being written.

An LLM gives a different conversation every time, so one run of one persona proves very little.
``--repeats`` is what makes a figure mean something: the report shows the mean against the threshold
and the worst case next to it.
"""
import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

from app.agent.skill_linker.llm_pipeline import ExperiencePipelineConfig
from app.app_config import ApplicationConfig, set_application_config
from app.countries import Country
from app.i18n.language_config import LanguageConfig, LocaleDateFormatEntry
from app.i18n.locale_date_format import reset_date_format_cache
from app.i18n.types import SUPPORTED_LOCALES, Locale
from app.version.types import Version
from common_libs.test_utilities import get_random_session_id
from evaluation_tests.conversation_flows import reporting, thresholds
from evaluation_tests.conversation_flows.harness_chat_executor import run_conversation
from evaluation_tests.conversation_flows.judges import Judge
from evaluation_tests.conversation_flows.personas import Persona, load_personas
from evaluation_tests.conversation_flows.scoring import score_conversation
from evaluation_tests.conversation_libs.search_service_fixtures import get_search_services

logger = logging.getLogger(__name__)

ALL_PERSONAS = "all"

DEFAULT_OUTPUT_DIR = "logs/harness_eval"


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--flow", default=None,
                        help="Only run personas pinned to this flow. Default: every persona, whichever flow.")
    parser.add_argument("--personas", default=ALL_PERSONAS,
                        help=f"Comma-separated persona ids, or '{ALL_PERSONAS}'. Default: {ALL_PERSONAS}.")
    parser.add_argument("--repeats", type=int, default=1,
                        help="How many times to interview each persona. Three is the usual baseline.")
    parser.add_argument("--out", default=None,
                        help=f"Where to write the report. Default: {DEFAULT_OUTPUT_DIR}/<flow>.")
    parser.add_argument("--baseline", default=None,
                        help="A report.json from an earlier run, to show the change against.")
    parser.add_argument("--profile", default=thresholds.DEFAULT_PROFILE,
                        help="Which threshold profile to check against.")
    return parser.parse_args(argv)


def _choose_personas(args: argparse.Namespace) -> list[Persona]:
    only = None if args.personas == ALL_PERSONAS else [name.strip() for name in args.personas.split(",")]
    personas = load_personas(only=only)
    if args.flow:
        personas = [persona for persona in personas if persona.flow_id == args.flow]
        if not personas:
            raise SystemExit(f"no persona runs flow '{args.flow}'. "
                             f"Add one, or copy an existing persona and change its flow_id.")
    return personas


def _baseline_means(path: str | None) -> dict[str, float] | None:
    """The means of an earlier run's ``report.json``, or ``None`` when there is no baseline."""
    if not path:
        return None
    import json  # pylint: disable=import-outside-toplevel  # only needed when a baseline is given
    report = json.loads(Path(path).read_text(encoding="utf-8"))
    return {metric: value["mean"] for metric, value in report.get("metrics", {}).items()}


def _set_up_application_config() -> None:
    """
    The configuration a conversation needs to run outside the server.

    The provider and the models come from the environment, exactly as the other evaluation runners
    read them, so a run can be pointed at another model without an edit here.
    """
    set_application_config(ApplicationConfig(
        environment_name="test",
        version_info=Version(date="test", branch="test", buildNumber="test", sha="test"),
        enable_metrics=False,
        default_country_of_user=Country.UNSPECIFIED,
        taxonomy_model_id="test",
        embeddings_service_name="test",
        embeddings_model_name="test",
        cv_storage_bucket="test",
        features={},
        language_config=LanguageConfig(
            default_locale=Locale.EN_US,
            available_locales=[LocaleDateFormatEntry(locale=locale, date_format="DD/MM/YYYY")
                               for locale in SUPPORTED_LOCALES]),
        app_name="Compass",
        llm_provider=os.getenv("LLM_PROVIDER") or "gemini",
        llm_default_model=os.getenv("LLM_DEFAULT_MODEL") or None,
        llm_reasoning_model=os.getenv("LLM_REASONING_MODEL") or None,
        llm_deep_reasoning_model=os.getenv("LLM_DEEP_REASONING_MODEL") or None,
        llm_decision_model=os.getenv("LLM_DECISION_MODEL") or None,
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
    ))
    reset_date_format_cache()


async def run(args: argparse.Namespace) -> int:
    """Run every chosen persona, write the report, and return the exit code."""
    _set_up_application_config()
    personas = _choose_personas(args)
    profile = thresholds.load_profile(args.profile)
    output_dir = args.out or os.path.join(DEFAULT_OUTPUT_DIR, args.flow or "all")

    search_services = await get_search_services()
    pipeline_config = ExperiencePipelineConfig()
    judge = Judge()

    scores: list[dict[str, float]] = []
    rows: list[dict[str, object]] = []

    for persona in personas:
        for repeat in range(1, args.repeats + 1):
            logger.info("Interviewing '%s' (%d of %d)", persona.id, repeat, args.repeats)
            try:
                conversation = await run_conversation(persona,
                                                      search_services=search_services,
                                                      experience_pipeline_config=pipeline_config,
                                                      session_id=get_random_session_id(),
                                                      repeat=repeat)
                metrics = await score_conversation(conversation, judge=judge)
            except Exception:  # pylint: disable=broad-except  # one bad conversation must not lose the rest
                logger.exception("The conversation of '%s' (%d) failed and is left out of the report.",
                                 persona.id, repeat)
                rows.append({"persona": persona.id, "repeat": repeat, "completed": "ERROR"})
                continue

            reporting.save_run(conversation, metrics=metrics,
                               folder=os.path.join(output_dir, persona.id, f"run_{repeat}"))
            scores.append(metrics)
            rows.append(reporting.summarize(conversation))

    if not scores:
        logger.error("Not one conversation finished, so there is nothing to report.")
        return 1

    failures = reporting.write_report(folder=output_dir,
                                      flow_id=args.flow or "all",
                                      aggregates=reporting.aggregate(scores),
                                      per_conversation=rows,
                                      profile=profile,
                                      baseline=_baseline_means(args.baseline),
                                      judge_failures=judge.failures)

    errored = [row for row in rows if row.get("completed") == "ERROR"]
    logger.info("Wrote the report to %s", os.path.join(output_dir, reporting.REPORT_MARKDOWN))
    if failures:
        logger.error("%d threshold(s) missed: %s", len(failures), "; ".join(str(f) for f in failures))
    if errored:
        logger.error("%d conversation(s) failed outright and are not in the figures.", len(errored))
    return 1 if failures or errored else 0


def main(argv: list[str] | None = None) -> int:
    """The command line entry point."""
    logging.basicConfig(level=logging.INFO)
    return asyncio.run(run(_parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
