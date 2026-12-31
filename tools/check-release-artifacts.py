"""Fail closed on release tag/source/artifact version disagreement.

Standard-library-only; no repository secrets, network calls or uploads.
"""
from __future__ import annotations

import argparse
import ast
from email.parser import BytesParser
import os
from pathlib import Path
import re
import tarfile
import tomllib
import zipfile


def source_version(root: Path) -> str:
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    tree = ast.parse((root / "wengold" / "__init__.py").read_text())
    assignments = [
        node.value for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets)
    ]
    if (len(assignments) != 1 or not isinstance(assignments[0], ast.Constant)
            or not isinstance(assignments[0].value, str)):
        raise ValueError("expected exactly one literal __version__ assignment")
    version = assignments[0].value
    if (project.get("name") != "wengold" or project.get("version") != version
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)):
        raise ValueError(f"source package/version mismatch: project={project.get('name')!r} "
                         f"version={project.get('version')!r}, runtime={version!r}")
    return version


def require_tag(version: str) -> None:
    kind = os.environ.get("GITHUB_REF_TYPE")
    name = os.environ.get("GITHUB_REF_NAME")
    if kind != "tag" or name != f"v{version}":
        raise ValueError(f"release requires the exact tag v{version}; got {kind!r} {name!r}")


def verify_metadata(data: bytes, version: str, path: Path) -> None:
    msg = BytesParser().parsebytes(data)
    if msg.get_all("Name") != ["wengold"] or msg.get_all("Version") != [version]:
        raise ValueError(f"{path.name}: artifact metadata name/version mismatch")


def verify_artifacts(dist: Path, version: str) -> None:
    files = sorted(p for p in dist.iterdir() if p.is_file())
    wheels = [p for p in files if p.suffix == ".whl"]
    sdists = [p for p in files if p.name.endswith(".tar.gz")]
    if len(files) != 2 or len(wheels) != 1 or len(sdists) != 1:
        raise ValueError("release dist must contain exactly one wheel and one source tarball")
    wheel, sdist = wheels[0], sdists[0]
    if not wheel.name.startswith(f"wengold-{version}-") or sdist.name != f"wengold-{version}.tar.gz":
        raise ValueError("distribution filenames do not match the release version")
    with zipfile.ZipFile(wheel) as archive:
        names = [n for n in archive.namelist() if n.endswith(".dist-info/METADATA")]
        if len(names) != 1:
            raise ValueError("wheel must contain exactly one METADATA file")
        verify_metadata(archive.read(names[0]), version, wheel)
    with tarfile.open(sdist, "r:gz") as archive:
        names = [m for m in archive.getmembers()
                 if m.isfile() and m.name.count("/") == 1 and m.name.endswith("/PKG-INFO")]
        if len(names) != 1:
            raise ValueError("sdist must contain exactly one top-level PKG-INFO file")
        member = archive.extractfile(names[0])
        if member is None:
            raise ValueError("cannot read source distribution metadata")
        verify_metadata(member.read(), version, sdist)
    print("Verified wheel and source distribution metadata:", version)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--tag", action="store_true", help="require exact GitHub release tag")
    parser.add_argument("--dist", type=Path, help="also check built wheel and source tarball")
    args = parser.parse_args()
    version = source_version(args.root)
    if args.tag:
        require_tag(version)
    if args.dist is not None:
        verify_artifacts(args.dist, version)
    print("Verified release version:", version)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, KeyError, SyntaxError, zipfile.BadZipFile, tarfile.TarError) as exc:
        raise SystemExit(f"Release check failed: {exc}")
