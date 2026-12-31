"""Packaging invariants.

Two strings declare the version — `pyproject.toml` and `wengold/__init__.py` — and
the publish workflow refuses a tag unless it matches both exactly. If they disagree, the wheel
is built with one number and reports another, which nobody notices until a user runs
`pip show wengold` and gets a surprise.
"""
import io
import os
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest
import yaml

import wengold

ROOT = Path(__file__).resolve().parent.parent


def test_the_two_version_strings_agree():
    pyproject = (ROOT / "pyproject.toml").read_text()
    declared = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M).group(1)
    assert declared == wengold.__version__, (
        f"pyproject says {declared}, the package says {wengold.__version__}")


def test_the_version_is_three_numbers():
    assert re.fullmatch(r"\d+\.\d+\.\d+", wengold.__version__), \
        "a publish tag of the form vX.Y.Z must match this"


def test_the_package_has_a_cli_entry_point():
    """The module CLI is how CI and the docs invoke the tool."""
    assert (ROOT / "wengold" / "cli.py").exists()


def test_the_embedded_asset_travels_with_the_package():
    """The desktop app's icon is base64 in `assets.py`, not a file on disk, so the
    wheel does not depend on a path that only exists in the source tree."""
    from wengold.assets import icon_bytes
    data = icon_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(data) > 5000


def test_the_publish_workflow_verifies_before_it_uploads():
    """Only checked artifacts can reach the uploader, with no rebuild there."""
    wf = yaml.load((ROOT / ".github/workflows/publish.yml").read_text(), Loader=yaml.BaseLoader)
    build = wf["jobs"]["build"]
    publish = wf["jobs"]["publish"]
    steps = build["steps"]
    names = [step.get("name") for step in steps]
    assert names.index("Check the tag matches the package version") < names.index("Build the distribution")
    assert names.index("Build the distribution") < names.index("Verify the wheel installs and runs")
    assert names.index("Verify the wheel installs and runs") < names.index("Store verified distributions")
    assert "--tag" in steps[names.index("Check the tag matches the package version")]["run"]
    verification = steps[names.index("Verify the wheel installs and runs")]["run"]
    for command in ("-m wengold.cli --help", "wengold\" index", "wengold-quantum\" --help",
                    "wengold-quantum\" --check-backends", "cd ", "python -m venv"):
        assert command in verification
    artifact = steps[names.index("Store verified distributions")]
    assert artifact["with"]["if-no-files-found"] == "error"
    assert publish["needs"] == "build"
    assert "github.ref_type == 'tag'" in publish["if"]
    assert "github.event_name != 'pull_request'" in publish["if"]
    assert wf["on"]["pull_request"]["branches"] == ["main"]
    assert steps[names.index("Check the tag matches the package version")]["if"] == "github.event_name != 'pull_request'"
    assert steps[names.index("Check the source version on review")]["if"] == "github.event_name == 'pull_request'"
    assert len(publish["steps"]) == 2
    download, upload = publish["steps"]
    assert download["uses"].startswith("actions/download-artifact@")
    assert download["with"]["name"] == artifact["with"]["name"]
    assert download["with"]["path"] == artifact["with"]["path"].rstrip("/") + "/"
    assert upload["uses"].startswith("pypa/gh-action-pypi-publish@")


def test_the_publish_workflow_scopes_oidc_and_optional_legacy_token():
    wf = yaml.load((ROOT / ".github/workflows/publish.yml").read_text(), Loader=yaml.BaseLoader)
    assert wf["permissions"] == {"contents": "read"}
    assert "id-token" not in wf["jobs"]["build"].get("permissions", {})
    assert "PYPI_API_TOKEN" not in repr(wf["jobs"]["build"])
    publish = wf["jobs"]["publish"]
    assert publish["permissions"] == {"contents": "read", "id-token": "write"}
    upload = publish["steps"][-1]
    assert re.fullmatch(r"pypa/gh-action-pypi-publish@[0-9a-f]{40}", upload["uses"])
    assert upload["with"]["password"] == "${{ secrets.PYPI_API_TOKEN }}"
    assert "skip-existing" not in upload["with"]


def release_gate(*args, kind="tag", tag=None):
    env = os.environ.copy()
    env.pop("GITHUB_REF_TYPE", None)
    env.pop("GITHUB_REF_NAME", None)
    if kind is not None:
        env["GITHUB_REF_TYPE"] = kind
    if tag is not None:
        env["GITHUB_REF_NAME"] = tag
    return subprocess.run([sys.executable, str(ROOT / "tools/check-release-artifacts.py"), *args],
                          capture_output=True, text=True, env=env)


def test_exact_version_tag_passes():
    result = release_gate("--tag", tag=f"v{wengold.__version__}")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("kind, tag", [
    ("branch", f"v{wengold.__version__}"),
    ("tag", "v0.0.0"),
    ("tag", wengold.__version__),
    ("tag", f"vv{wengold.__version__}"),
    ("tag", f"v{wengold.__version__}-rc1"),
    (None, None),
])
def test_incorrect_release_refs_fail_closed(kind, tag):
    result = release_gate("--tag", kind=kind, tag=tag)
    assert result.returncode != 0
    assert "exact tag" in result.stderr


def test_source_version_disagreement_fails_even_for_matching_tag(tmp_path):
    (tmp_path / "wengold").mkdir()
    (tmp_path / "wengold/__init__.py").write_text('__version__ = "0.0.1"\n')
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "wengold"\nversion = "0.0.2"\n')
    result = release_gate("--root", str(tmp_path), "--tag", tag="v0.0.1")
    assert result.returncode != 0
    assert "source package/version mismatch" in result.stderr


def make_fake_distributions(dist, *, wheel_version, sdist_version):
    version = wengold.__version__
    with zipfile.ZipFile(dist / f"wengold-{version}-py3-none-any.whl", "w") as archive:
        archive.writestr(f"wengold-{version}.dist-info/METADATA",
                         f"Name: wengold\nVersion: {wheel_version}\n")
    with tarfile.open(dist / f"wengold-{version}.tar.gz", "w:gz") as archive:
        data = f"Name: wengold\nVersion: {sdist_version}\n".encode()
        member = tarfile.TarInfo(f"wengold-{version}/PKG-INFO")
        member.size = len(data)
        archive.addfile(member, io.BytesIO(data))


@pytest.mark.parametrize("wheel_ok, sdist_ok", [(True, True), (False, True), (True, False)])
def test_both_distribution_metadata_records_must_match(tmp_path, wheel_ok, sdist_ok):
    version = wengold.__version__
    make_fake_distributions(tmp_path, wheel_version=version if wheel_ok else "0.0.0",
                            sdist_version=version if sdist_ok else "0.0.0")
    result = release_gate("--dist", str(tmp_path))
    assert (result.returncode == 0) == (wheel_ok and sdist_ok), result.stderr
    if not (wheel_ok and sdist_ok):
        assert "artifact metadata name/version mismatch" in result.stderr


def test_stale_extra_artifact_refuses_the_release(tmp_path):
    make_fake_distributions(tmp_path, wheel_version=wengold.__version__,
                            sdist_version=wengold.__version__)
    (tmp_path / "stale.whl").touch()
    result = release_gate("--dist", str(tmp_path))
    assert result.returncode != 0
    assert "exactly one wheel and one source tarball" in result.stderr


# ---- the release-verification script -------------------------------------
def test_the_verify_script_exists_and_uses_a_fresh_checkout():
    """v0.48.0's note claimed a test count from a working tree, not the repo."""
    script = ROOT / "tools" / "verify-release.sh"
    assert script.exists()
    body = script.read_text()
    assert "codeload.github.com" in body, "it must fetch, not read the local tree"
    assert "mktemp -d" in body, "it must use a throwaway directory"
    assert "env -u PYTHONPATH" in body, "it must not inherit the caller's path"


def test_the_verify_script_does_not_read_the_local_package():
    """If it ran the suite in the repo it would verify the wrong thing.

    The `cd` and the `pytest` are on different physical lines (a line
    continuation), so the check is ordering, not adjacency.
    """
    body = (ROOT / "tools" / "verify-release.sh").read_text()
    cd_at = body.index('cd "$WORK/src"')
    run_at = body.index("pytest")
    assert cd_at < run_at, "the suite is invoked before changing into the checkout"
    assert "env -u PYTHONPATH" in body
