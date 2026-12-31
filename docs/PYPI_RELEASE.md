# PyPI release checklist

Publishing is a separate action from creating a GitHub release. Use a new
version for each public release; never move or delete a published version tag
to retry packaging. In particular, v0.73.0 remains on its original commit.

## One-time maintainer setup

Prefer [PyPI trusted publishing](https://docs.pypi.org/trusted-publishers/adding-a-publisher/).
In the PyPI project's publishing settings, register the exact GitHub publisher:

| Field | Value |
| --- | --- |
| PyPI project | `wengold` |
| Repository owner | `thejas235689` |
| Repository name | `wengold` |
| Workflow filename | `publish.yml` |
| Environment | leave blank (the current publish job has no environment) |

For a project that does not yet exist on PyPI, configure a pending trusted
publisher instead. Do not register an unrelated owner, repository, or
workflow. Protect the default branch and release tags in GitHub. If adding a
protected publication environment later, configure its exact name both in the
workflow and on PyPI.

The upload job has `id-token: write` and uses the pinned PyPA publishing action.
The build job has no OIDC capability or PyPI token. The optional existing
project-scoped `PYPI_API_TOKEN` repository secret remains supported; an unset
secret selects OIDC. Do not add a token to source control or print it. A
successful local build or GitHub CI run does not prove PyPI ownership or a
correctly registered publisher. A trusted publisher mismatch or invalid token
must fail the upload; do not hide the failure.

See [PyPI's security guidance](https://docs.pypi.org/trusted-publishers/security-model/)
and [the publishing-action documentation](https://github.com/pypa/gh-action-pypi-publish).

## Before pushing a new version tag

1. Update `pyproject.toml`, `wengold/__init__.py`, and `CHANGELOG.md` together.
2. Ensure the exact intended commit passes all required CI jobs.
3. Build a wheel and source tarball and verify both metadata records:
   ```sh
   python -m pip install build
   python -m build
   python tools/check-release-artifacts.py --dist dist
   ```
4. Install the built wheel into a fresh virtual environment, change outside the
   source tree, and verify `wengold --help`, `wengold index <examples>`,
   `wengold-quantum --help`, and `wengold-quantum --check-backends`.
   An absent optional simulator is reported as missing, not certified.
5. Only after reviewing the checks, create the new exact `vX.Y.Z` tag on the
   green commit. The workflow compares the full tag and source version before
   building. Manual workflow dispatch on a branch cannot publish. Relevant
   release-configuration pull requests also build and smoke-test distributions;
   their upload job is skipped and cannot publish.
6. Check the separate **Publish** run. Do not claim PyPI success until the upload
   succeeds and the exact wheel and source version are visible on PyPI.

The uploader consumes only the build job's verified artifacts from the same
workflow run. It does not rebuild or check out repository code.
