from pathlib import Path

import pytest

from app.partner_package import (
    PARTNER_DIR_ENV_VAR,
    PartnerPackageError,
    get_partner_dir,
    get_partner_public_file,
)


@pytest.fixture(name="given_partner_dir")
def _given_partner_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A partner package with a logo and a private file, named by the environment variable."""
    partner_dir = tmp_path / "partner"
    (partner_dir / "public" / "branding").mkdir(parents=True)
    (partner_dir / "public" / "branding" / "logo.svg").write_text("<svg/>", encoding="utf-8")
    (partner_dir / "private").mkdir()
    (partner_dir / "private" / "notes.md").write_text("private", encoding="utf-8")
    monkeypatch.setenv(PARTNER_DIR_ENV_VAR, str(partner_dir))
    return partner_dir


class TestGetPartnerDir:
    @pytest.mark.parametrize("given_value", [None, "", "  "])
    def test_returns_none_when_not_configured(self, given_value: str | None, monkeypatch: pytest.MonkeyPatch):
        # GIVEN the environment variable is unset or blank
        monkeypatch.delenv(PARTNER_DIR_ENV_VAR, raising=False)
        if given_value is not None:
            monkeypatch.setenv(PARTNER_DIR_ENV_VAR, given_value)
        # WHEN the folder is read
        # THEN expect no partner package
        assert get_partner_dir() is None

    def test_raises_when_the_folder_is_not_mounted(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        # GIVEN the environment variable names a folder that does not exist
        monkeypatch.setenv(PARTNER_DIR_ENV_VAR, str(tmp_path / "not-mounted"))
        # WHEN the folder is read
        # THEN expect an error that names the variable
        with pytest.raises(PartnerPackageError, match=PARTNER_DIR_ENV_VAR):
            get_partner_dir()


class TestGetPartnerPublicFile:
    def test_returns_the_file_the_frontend_serves(self, given_partner_dir: Path):
        # GIVEN a partner package with a logo
        # WHEN the logo is looked up by its URL path
        actual_file = get_partner_public_file("/partner/branding/logo.svg")
        # THEN expect the file of the package
        assert actual_file == (given_partner_dir / "public" / "branding" / "logo.svg").resolve()

    @pytest.mark.parametrize("given_url_path", [
        "/partner/branding/missing.svg",
        "/logo.svg",
        "/partner/../private/notes.md",
    ])
    @pytest.mark.usefixtures("given_partner_dir")
    def test_returns_none_for_anything_else(self, given_url_path: str):
        # GIVEN a partner package
        # WHEN a missing, bundled or private file is looked up
        # THEN expect no file
        assert get_partner_public_file(given_url_path) is None
