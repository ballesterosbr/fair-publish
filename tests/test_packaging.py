"""
What has to survive the trip into a wheel.

The rest of the suite runs against the source tree, where every file is on disk.
These tests catch a package that passes its suite and then cannot validate
anything once installed, because the schemas it loads by path were not shipped.
"""

from __future__ import annotations

import json
from pathlib import Path

import fair_publish
from fair_publish.policy import POLICY_SCHEMA_PATH, policy_schema
from fair_publish.rda_standard import SCHEMA_PATH, schema

PACKAGE = Path(fair_publish.__file__).parent


def test_the_rda_schema_is_installed_beside_the_code():
    assert SCHEMA_PATH.exists(), (
        f"{SCHEMA_PATH} is missing: the normative RDA schema is read at run time "
        f"and must be shipped, not just present in the checkout")
    assert schema()["$schema"], "and must parse"


def test_the_policy_schema_is_installed_beside_the_code():
    assert POLICY_SCHEMA_PATH.exists(), f"{POLICY_SCHEMA_PATH} is missing"
    assert policy_schema()["properties"], "and must parse"


def test_the_schemas_carry_their_provenance():
    """A vendored copy with no record of where it came from is a fork."""
    provenance = PACKAGE / "schemas" / "PROVENANCE.md"
    assert provenance.exists()
    assert "sha256" in provenance.read_text().lower()


def test_every_schema_in_the_package_is_valid_json():
    for path in (PACKAGE / "schemas").glob("*.json"):
        json.loads(path.read_text())
