"""
Adds the public files of a partner package to the frontend files, before they are uploaded to the bucket.

Same result as frontend/docker/30-load-partner-package.sh in the Docker image: the files are served under /partner/, and
the frontend gets their list. Only uses the standard library, so that it can run without the deployment's dependencies.
"""
import shutil
from pathlib import Path

PARTNER_PUBLIC_DIR_NAME = "public"
"""The folder of a partner package that is served to browsers. Its private/ folder must never be uploaded here."""

FRONTEND_PARTNER_DIR_NAME = "partner"


def _list_files(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*")
                  if path.is_file() and not path.name.startswith("."))


def add_partner_files(*, partner_dir: str, frontend_dir: str) -> list[str]:
    """
    Copy the public files of the partner package into the frontend files.

    :return: the files, relative to the package's public/ folder.
    :raises FileNotFoundError: when the package has no public/ folder, instead of deploying the bundled content.
    """
    public_dir = Path(partner_dir) / PARTNER_PUBLIC_DIR_NAME
    if not public_dir.is_dir():
        raise FileNotFoundError(f"The partner package has no {PARTNER_PUBLIC_DIR_NAME}/ folder: {partner_dir}")
    target_dir = Path(frontend_dir) / FRONTEND_PARTNER_DIR_NAME
    if target_dir.exists():
        shutil.rmtree(target_dir)
    shutil.copytree(public_dir, target_dir, ignore=shutil.ignore_patterns(".*"))
    return _list_files(target_dir)


def list_partner_paths(frontend_dir: str) -> list[str]:
    """The partner files in the frontend files, relative to its root. Their content changes without a new build."""
    return [f"{FRONTEND_PARTNER_DIR_NAME}/{file}"
            for file in _list_files(Path(frontend_dir) / FRONTEND_PARTNER_DIR_NAME)]
