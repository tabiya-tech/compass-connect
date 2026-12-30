"""
The partner package: the content of a deployment (logos, documents, conversation files) that lives outside this
repository and is mounted read-only into the container.

``COMPASS_PARTNER_DIR`` names the folder. How it gets there differs per deployment target (a bind mount with Docker
Compose, a bucket mount on Cloud Run), the layout does not:

- ``public/``: served to browsers by the frontend, under ``/partner/``. The backend reads the logos of the skills
  report from it.
- ``private/``: read by the backend only, never served.

Unset means that the deployment has no partner package and only uses the bundled content.
"""
import os
from pathlib import Path

PARTNER_DIR_ENV_VAR = "COMPASS_PARTNER_DIR"

PARTNER_PUBLIC_URL_PATH = "/partner/"
"""Where the frontend serves the ``public/`` folder of the package."""


class PartnerPackageError(ValueError):
    """The partner package a deployment names is not there, or conflicts with the bundled content."""


def get_partner_dir() -> Path | None:
    """
    The folder of the partner package, or None when the deployment has none.

    :raises PartnerPackageError: when the folder does not exist. A failed mount must stop the start-up, instead of
        silently serving the bundled content.
    """
    configured_dir = os.getenv(PARTNER_DIR_ENV_VAR, "").strip()
    if not configured_dir:
        return None
    partner_dir = Path(configured_dir)
    if not partner_dir.is_dir():
        raise PartnerPackageError(f"{PARTNER_DIR_ENV_VAR} is set, but {partner_dir} is not a folder. Is it mounted?")
    return partner_dir


def get_partner_public_file(url_path: str) -> Path | None:
    """
    The file of the package's ``public/`` folder that the frontend serves at ``url_path``, e.g.
    ``/partner/branding/logo.svg``. None when there is no partner package or no such file in it.
    """
    partner_dir = get_partner_dir()
    if partner_dir is None or not url_path.startswith(PARTNER_PUBLIC_URL_PATH):
        return None
    public_dir = (partner_dir / "public").resolve()
    public_file = (public_dir / url_path.removeprefix(PARTNER_PUBLIC_URL_PATH)).resolve()
    if not public_file.is_relative_to(public_dir) or not public_file.is_file():
        return None
    return public_file
