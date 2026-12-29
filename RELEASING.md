# Releasing

The paper says that the released version fixes every defect found in the
first version of the tool, so a release is what makes that claim checkable.
Tag what you publish.

## Before

```bash
uv run pytest                       # the whole suite; none may fail
uv build                            # sdist + wheel into dist/
```

The suite includes `tests/test_packaging.py`, which fails if either JSON schema
is missing from the package. Both are read at run time, and a build backend
drops data files by default, so this is the one failure the rest of the suite
cannot see: everything passes against the checkout and nothing works once
installed.

Check the wheel in a clean environment, outside the source tree, because a
package that only works from its own directory is a package that has not been
tested:

```bash
uv venv /tmp/check && uv pip install --python /tmp/check/bin/python dist/*.whl
cd /tmp && /tmp/check/bin/fair-publish schema-check <a plan>
```

## TestPyPI

```bash
uv publish --index testpypi --token pypi-...   # or set UV_PUBLISH_TOKEN
```

Installing from TestPyPI needs one flag more than people expect. TestPyPI does
not carry this package's dependencies, so an install that resolves only against
it fails on `madmpy`, `click` and the rest. Both indexes are needed:

```bash
pip install --index-url https://test.pypi.org/simple/ \
            --extra-index-url https://pypi.org/simple/ \
            fair-publish
```

The reusable workflows accept a `package_index` input for this reason. Left
unset they install from PyPI; pointed at TestPyPI they add the extra index.

## PyPI

Same command without `--index testpypi`. Do this once the TestPyPI install has
been verified from a clean environment, since a name published in error cannot
be reused.

## After

```bash
git tag -a v$(grep '^version' pyproject.toml | cut -d'"' -f2) -m "..."
```

and publish a GitHub release from that tag. The repository's Zenodo
integration archives each published release under a DOI.
