"""
Tests for the Career Explorer welcome message.
"""
import pytest

from app.agent.career_explorer_agent.agent import _get_welcome_message  # pylint: disable=protected-access
from app.app_config import ApplicationConfig, set_application_config
from app.career_explorer.config import CareerExplorerConfig
from app.context_vars import user_language_ctx_var
from app.i18n.types import Locale


@pytest.fixture(name="given_country_and_locale")
def fixture_given_country_and_locale(setup_application_config: ApplicationConfig):
    tokens = []

    def _set(country: str | None, locale: Locale) -> None:
        explorer_config = CareerExplorerConfig() if country is None else CareerExplorerConfig(country=country)
        set_application_config(setup_application_config.model_copy(update={"career_explorer_config": explorer_config}))
        tokens.append(user_language_ctx_var.set(locale))

    yield _set
    for token in reversed(tokens):
        user_language_ctx_var.reset(token)


class TestWelcomeMessageCountry:
    @pytest.mark.parametrize(
        "given_locale, expected_default_country",
        [
            (Locale.EN_GB, "your country"),
            (Locale.ES_ES, "tu país"),
            (Locale.PT_MZ, "seu país"),
            (Locale.SW_KE, "nchi yako"),
        ],
    )
    def test_unset_country_is_shown_in_the_users_language(self, given_country_and_locale, given_locale,
                                                          expected_default_country):
        # GIVEN no country is configured for the Career Explorer
        # AND the user's language
        given_country_and_locale(None, given_locale)

        # WHEN the welcome message is built
        actual_message = _get_welcome_message()

        # THEN the neutral country phrase is in the user's language
        assert expected_default_country in actual_message

    def test_configured_country_is_kept_as_is(self, given_country_and_locale):
        # GIVEN a configured country
        given_country = "Kenya"
        # AND a user writing in Spanish
        given_country_and_locale(given_country, Locale.ES_ES)

        # WHEN the welcome message is built
        actual_message = _get_welcome_message()

        # THEN the configured country is shown
        assert "de Kenya" in actual_message
        # AND the English default phrase is not
        assert "your country" not in actual_message
