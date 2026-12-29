"""
The defects whose cause is the RDA model itself.

They are mismatches between what a rule or adapter reads and what the standard
defines, so each looks correct in isolation. These tests assert the shape of
the model the tool loads (``SPEC_VERSION``): the causes v1.2 removed
(affiliation, per-dataset creators, related identifiers) and the one that
remains (no dataset version). A release that changes any of this fails here.
"""

from __future__ import annotations

import contextlib
import io

import pytest

import madmpy

from fair_publish.rda_standard import SPEC_VERSION


@pytest.fixture(scope="module")
def model():
    # madmpy prints its banner to stdout on load.
    with contextlib.redirect_stdout(io.StringIO()):
        madmpy.set_version(SPEC_VERSION)
        return madmpy.load()


def test_a_distribution_may_declare_no_licence(model):
    """The standard makes ``license`` optional, so a plan without one loads and
    fails the license rules, a policy verdict and not a parse failure."""
    assert model.Distribution.model_fields["license"].is_required() is False
    assert model.Distribution(title="t", data_access="open").license is None
    assert model.Distribution(title="t", data_access="open", license=[]).license == []


# DEFECT-1: unreachable rule (dataset version)
def test_dataset_has_no_version_field(model):
    """'Version string present' reads ``dataset.version``, which no version of
    the standard defines. madmpy keeps the key when a plan adds it, so the rule
    can pass, but only through a non-standard extension."""
    assert "version" not in model.Dataset.model_fields, (
        "Dataset now defines 'version': VersionStringPresent may be salvageable "
        "as written, instead of needing to move to the repository adapter."
    )


# DEFECT-6: empty mapping (affiliation)
def test_every_person_has_an_affiliation_field(model):
    """The cause of the empty affiliation mapping, removed by the standard.

    The first version read ``person.affiliation`` from the v1.1 model, where
    neither Contact nor Contributor defines it. Since v1.2 every person carries
    an optional list of affiliations, and the adapters read it.
    """
    for person in (model.Contact, model.Contributor, model.Creator):
        assert "affiliation" in person.model_fields, person.__name__


def test_a_dataset_names_its_creators_and_its_related_works(model):
    """The v1.2 elements behind the fixes of defects 2 and 8.

    Under v1.1 the ORCID rule could read only the plan's contact, and an adapter
    had no related identifier to send but one it made up. A dataset now carries
    both.
    """
    assert "creator" in model.Dataset.model_fields
    assert "related_identifier" in model.Dataset.model_fields


def test_restricted_is_an_access_value(model):
    """v1.3 added ``restricted`` to replace ``shared``, which it still accepts."""
    assert {"open", "restricted", "shared", "closed"} <= {
        member.value for member in model.DataAccess}


def test_data_access_is_required_and_the_adapter_still_fails_closed(model):
    """madmpy requires ``data_access``, as the standard does. The adapter still
    fails closed without it (test_zenodo_adapter.py), so enforcement does not
    depend on the model agreeing with the standard."""
    assert model.Distribution.model_fields["data_access"].is_required() is True
    with pytest.raises(Exception):
        model.Distribution(title="t")
