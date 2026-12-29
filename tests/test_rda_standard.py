"""
The madmpy compatibility shim (``rda_standard.py``).

Each test pins a case where madmpy and the standard's JSON Schema could
disagree: a plan without ``license``, one without ``data_access``, and a
``dmp_id`` of type url. madmpy agrees with the standard on all three, so the
shim is empty, and these tests keep it so.
"""

from __future__ import annotations

import contextlib
import io
import json

import pytest

import madmpy

from fair_publish.rda_standard import (SPEC_VERSION, SchemaError, normalise_for_madmpy,
                                       schema, validate_document)

EXAMPLE = "example/dmp.json"


@pytest.fixture(scope="module")
def model():
    with contextlib.redirect_stdout(io.StringIO()):
        madmpy.set_version(SPEC_VERSION)
        return madmpy.load()


@pytest.fixture
def doc():
    return json.loads(open(EXAMPLE).read())


def test_the_vendored_schema_is_the_rda_standard():
    """The file is the standard's schema, and of the version the package targets."""
    assert schema()["title"].startswith("RDA DMP Common Standard")
    assert schema()["$id"].rstrip("/").endswith("/" + SPEC_VERSION)


def _schema_node(*path: str) -> dict:
    """Follow property names from the document root, resolving local $refs.

    1.1 nests every definition inline; 1.2 and 1.3 keep them under ``$defs``.
    """
    root = schema()
    node = root

    def resolve(n: dict) -> dict:
        while "$ref" in n:
            target = root
            for part in n["$ref"].lstrip("#/").split("/"):
                target = target[part]
            n = target
        return n

    for key in path:
        node = resolve(resolve(node)["properties"][key])
    return node


# ---------------------------------------------------------------------------
# Deviation 1 — license
# ---------------------------------------------------------------------------

def test_a_licence_free_plan_conforms_and_loads(doc, model):
    """Neither the standard nor madmpy requires ``distribution.license``. A plan
    that declares no license must load, so that "no license" is a policy
    verdict and not a parse failure.
    """
    for ds in doc["dmp"]["dataset"]:
        for dist in ds["distribution"]:
            dist.pop("license", None)
    validate_document(doc)                       # the standard is content
    loaded = model.DMP(**doc["dmp"])             # and so, now, is the model
    assert not loaded.dataset[0].distribution[0].license, "absent stays absent"


def test_a_plan_without_access_rights_is_refused_by_the_gate(doc, model):
    """The standard requires ``data_access``, and so does madmpy. The gate
    refuses such a plan on its own, without relying on the model."""
    for ds in doc["dmp"]["dataset"]:
        for dist in ds["distribution"]:
            dist.pop("data_access", None)
    with pytest.raises(SchemaError):
        validate_document(doc)
    with pytest.raises(Exception):
        model.DMP(**doc["dmp"])


def test_a_url_identifier_the_standard_admits_is_accepted(doc, model):
    """The standard admits url as a dmp_id type and madmpy accepts it, so the
    declared type needs no rewriting."""
    dmp_id_type = _schema_node("dmp", "dmp_id", "type")
    assert ("url" in dmp_id_type.get("enum", [])
            or ("enum" not in dmp_id_type and "url" in dmp_id_type["description"]))
    doc["dmp"]["dmp_id"] = {"identifier": "https://example.org/plan", "type": "url"}
    validate_document(doc)
    loaded = model.DMP(**doc["dmp"])
    assert str(loaded.dmp_id.identifier) == "https://example.org/plan"
    assert str(loaded.dmp_id.type).lower().endswith("url"), "the type is kept as declared"


def test_no_normalisation_is_needed_for_a_conforming_plan(doc):
    """The shim is empty while madmpy agrees with the standard. If a future
    release deviates again, a normalization goes back in and this test records
    that it was needed."""
    from fair_publish.rda_standard import NORMALISATIONS
    assert NORMALISATIONS == (), (
        "a workaround is in place; it must name the madmpy version it is for")


# ---------------------------------------------------------------------------
# The shim must not become a second, quieter validator
# ---------------------------------------------------------------------------

def test_normalisation_does_not_mutate_its_input(doc):
    before = json.dumps(doc, sort_keys=True)
    normalise_for_madmpy(doc["dmp"])
    assert json.dumps(doc, sort_keys=True) == before


def test_a_conforming_plan_needs_no_adjustment(doc):
    """The shipped example conforms and uses no deviating construct, so the shim
    should report nothing. If this starts failing, the shim has grown a rule that
    fires on ordinary documents."""
    validate_document(doc)
    _, touched = normalise_for_madmpy(doc["dmp"])
    assert touched == []


def test_the_schema_ships_in_the_installed_package():
    """A wheel without the schema validates nothing, and does so quietly."""
    from fair_publish.rda_standard import SCHEMA_PATH
    assert SCHEMA_PATH.is_file(), f"{SCHEMA_PATH} is missing from the installation"


# The model loaded and the schema validated against must be the same version of
# the standard, whatever version madmpy loads by default.

def test_the_loaded_model_is_the_version_the_schema_validates():
    import madmpy
    from fair_publish.rda_standard import SPEC_VERSION, SCHEMA_PATH
    import fair_publish.validator  # noqa: F401  (pins the version on import path)
    madmpy.set_version(SPEC_VERSION)
    module = madmpy.load()
    expected = "v" + SPEC_VERSION.replace(".", "_")
    assert expected in module.__name__, (
        f"madmpy loaded {module.__name__} while the package validates against "
        f"{SCHEMA_PATH.name}; a document checked against one version of the "
        f"standard must not be built as another")
    assert SPEC_VERSION in SCHEMA_PATH.name
