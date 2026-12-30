"""Serve the same explicit resources from a source tree or a single .pyz file."""
from pathlib import Path
from zipfile import ZipFile


_archive = getattr(__loader__, "archive", None)
ARCHIVE = Path(_archive).resolve() if _archive else None
ROOT = ARCHIVE.parent if ARCHIVE else Path(__file__).resolve().parent.parent


def read_asset(name):
    # 'name' comes only from the static resource table and the client generator.
    if ARCHIVE:
        with ZipFile(ARCHIVE) as package:
            return package.read(name)
    return (ROOT / name).read_bytes()
