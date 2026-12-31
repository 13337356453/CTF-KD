"""Build the stand-alone app and the offline kit using only the standard library."""
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from stackkb import __version__
from stackkb.web import STATIC

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "release"


def runtime():
    # Never walk the working tree: live data, profiles and tests are not assets.
    files = {
        "server.py", "kb.py", "stackkb/__init__.py", "stackkb/assets.py",
        "stackkb/auth.py", "stackkb/records.py", "stackkb/bridge.py", "stackkb/db.py",
        "stackkb/search.py", "stackkb/store.py", "stackkb/web.py",
        "stackkb/diversity.py",
        "static/index.html", "static/app.js", "static/notes.js", "static/tools.js",
        "static/style.css", "static/mark.svg", "static/sheets.svg",
    }
    if not all(path in files for path, _ in STATIC.values()):
        raise ValueError("A static resource is missing from the release list")
    return sorted(files)


def _source(name):
    path = ROOT / name
    if path.resolve(strict=True) != path or ROOT not in path.parents:
        raise ValueError("Expected a regular project resource: " + name)
    return path.read_bytes()


def _write(target, entries):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise ValueError("Refusing to overwrite a symlink")
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as package:
        for name, content in sorted(entries.items()):
            info = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            package.writestr(info, content, compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(target) as package:
        if package.testzip() or sorted(package.namelist()) != sorted(entries):
            raise ValueError("Distribution check failed")
    return sha256(target.read_bytes()).hexdigest()


def pack(target, names, app=True):
    if not app or sorted(names) != runtime():
        raise ValueError("Only approved runtime files can be packaged")
    return _write(target, {"__main__.py" if n == "server.py" else n: _source(n) for n in names})


def build(output=OUTPUT):
    output = Path(output)
    if output.is_symlink():
        raise ValueError("Expected a regular output directory")
    app = output / "CTF-KD.pyz"
    kit = output / ("CTF-KD-v%s.zip" % __version__)
    sums = output / "SHA256SUMS.txt"
    if sums.is_symlink():
        raise ValueError("Refusing to overwrite a symlink")
    binary_hash = pack(app, runtime())
    archive_hash = _write(kit, {
        "CTF-KD/CTF-KD.pyz": app.read_bytes(),
        "CTF-KD/README.md": _source("README.md"),
        "CTF-KD/API.md": _source("API.md"),
    })
    sums.write_bytes(("%s  %s\n%s  %s\n" %
                      (binary_hash, app.name, archive_hash, kit.name)).encode("ascii"))
    return app, kit, sums


if __name__ == "__main__":
    for artifact in build():
        print(artifact.name, artifact.stat().st_size, "bytes", sha256(artifact.read_bytes()).hexdigest())
