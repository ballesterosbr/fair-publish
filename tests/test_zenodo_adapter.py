"""
The Zenodo mapping: the adapter must write what the validator approved.

The tests call ``_dataset_to_zenodo_metadata``, a pure function, so they need
no token, network or mock.
"""

from __future__ import annotations

import pytest

from fair_publish.adapters.zenodo import (INJECTED_WRITES, _build_creator,
                                          _dataset_to_zenodo_metadata, preview_dmp)

from conftest import (Bag, affiliation, creator, dataset, distribution, dmp, licence,
                      orcid, related)

TAG = "v1.4.0"


# ---------------------------------------------------------------------------
# Open by default (defect 5)
# ---------------------------------------------------------------------------

# DEFECT-5: open by default
def test_unrecognised_data_access_also_fails_closed():
    """The absent case is not the only one: an unmapped value must not widen access."""
    ds = dataset(distributions=[distribution(data_access="embargoed")])
    assert _dataset_to_zenodo_metadata(dmp(), ds, TAG)["access_right"] == "closed"


# DEFECT-5: open by default
def test_a_dataset_with_no_distribution_fails_closed():
    """``distribution`` absent leaves ``dist`` as None, which also used to yield open."""
    ds = dataset(distributions=[])
    assert _dataset_to_zenodo_metadata(dmp(), ds, TAG)["access_right"] == "closed"


# DEFECT-5: open by default
def test_absent_data_access_must_not_publish_openly():
    """A dataset whose access was never declared must not be deposited open,
    whatever severity the policy gives the access rule."""
    ds = dataset(distributions=[distribution(data_access=None)])
    meta = _dataset_to_zenodo_metadata(dmp(), ds, TAG)
    assert meta["access_right"] in {"restricted", "closed"}, (
        "undeclared access intent must resolve to the restrictive option, or the "
        "adapter must refuse to build metadata at all"
    )


@pytest.mark.parametrize("declared,expected",
                         [("open", "open"), ("restricted", "restricted"),
                          ("shared", "restricted"), ("closed", "closed")])
def test_declared_access_maps_correctly(declared, expected):
    """The enum admits only these four, so the defect is limited to an absent
    field. v1.3 deprecates ``shared`` for ``restricted``, and both map to
    Zenodo's restricted access."""
    ds = dataset(distributions=[distribution(data_access=declared)])
    assert _dataset_to_zenodo_metadata(dmp(), ds, TAG)["access_right"] == expected


# ---------------------------------------------------------------------------
# Empty mapping (defect 6)
# ---------------------------------------------------------------------------

# DEFECT-6: empty mapping (affiliation)
def test_creator_affiliation_comes_from_the_plan():
    """The affiliation comes from the plan, which defines it on every person
    since v1.2. The first version read a field v1.1 does not define, so the
    record's affiliation was always empty."""
    person = creator(affiliations=[affiliation()])
    entry = _build_creator(person, {"affiliation": "University of Alcala"})
    assert entry["affiliation"] == "Universidad de Alcalá"


# DEFECT-6: empty mapping (affiliation)
def test_the_organisation_affiliation_is_only_a_fallback():
    """For a person the plan gives no affiliation, the policy's is used."""
    contact = Bag(name="A Researcher", contact_id=orcid())
    assert "affiliation" not in _build_creator(contact), "no organisation, no claim"
    entry = _build_creator(contact, {"affiliation": "University of Alcala"})
    assert entry["affiliation"] == "University of Alcala"


def test_several_affiliations_share_the_one_field_zenodo_has():
    person = creator(affiliations=[affiliation(),
                                   affiliation("Example Research Institute",
                                               "https://ror.org/000000000")])
    assert _build_creator(person)["affiliation"] == (
        "Universidad de Alcalá; Example Research Institute")


def test_orcid_does_reach_the_record():
    """Contrast case: the same builder maps ORCID correctly, so the defect is
    specific to affiliation rather than a broken creator mapping."""
    contact = Bag(name="A Researcher", contact_id=orcid())
    assert _build_creator(contact)["orcid"] == "0000-0003-3067-4180"


def test_an_orcid_url_reaches_the_record_as_a_bare_identifier():
    """The standard writes ORCIDs as URLs; Zenodo's ``orcid`` takes the identifier."""
    person = creator(orcid_id="https://orcid.org/0000-0002-1825-0097")
    assert _build_creator(person)["orcid"] == "0000-0002-1825-0097"


# ---------------------------------------------------------------------------
# Who the record credits
# ---------------------------------------------------------------------------

def test_the_record_credits_the_dataset_creators():
    """Since v1.2 a dataset names its own creators, and the record credits them."""
    meta = _dataset_to_zenodo_metadata(dmp(), dataset(creators=[creator()]), TAG)
    assert meta["creators"] == [{"name": "Carberry, Josiah",
                                 "orcid": "0000-0002-1825-0097"}]


def test_without_creators_the_plan_people_are_credited_and_it_is_said(capsys):
    """Zenodo requires a creator, so the plan's contact stands in, announced."""
    meta = _dataset_to_zenodo_metadata(dmp(), dataset(), TAG)
    assert [c["name"] for c in meta["creators"]] == ["A Researcher"]
    assert "names no creator" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Rule and adapter disagree (defect 7)
# ---------------------------------------------------------------------------

# DEFECT-7: rule and adapter disagree (version)
def test_the_version_is_the_release_tag_declared_as_injected():
    """The record's version is the release tag, since the standard defines no
    version for a dataset. The field is declared as injected (INJECTED_WRITES),
    the dry-run prints the declaration beside each record, and without a tag no
    version is sent.
    """
    assert _dataset_to_zenodo_metadata(dmp(), dataset(), TAG)["version"] == TAG
    assert "version" not in _dataset_to_zenodo_metadata(dmp(), dataset(), "")
    assert "version" in INJECTED_WRITES
    [record] = preview_dmp(dmp(), TAG)
    assert any(note.startswith(f"version {TAG!r} does not come from the plan, and no "
                               f"rule checks it") for note in record["notes"])
    [record] = preview_dmp(dmp(), "")
    assert not any(note.startswith("version") for note in record.get("notes", []))


def test_an_affiliation_from_the_policy_is_said(capsys):
    """For a person the plan gives no affiliation, the policy's is written. It
    comes from the policy rather than the plan, so the adapter says so."""
    entry = _build_creator(creator(), {"affiliation": "University of Alcala"})
    assert entry["affiliation"] == "University of Alcala"
    assert "the plan gives no affiliation" in capsys.readouterr().err
    _build_creator(creator(affiliations=[affiliation()]),
                   {"affiliation": "University of Alcala"})
    assert capsys.readouterr().err == ""


# ---------------------------------------------------------------------------
# Invented link (defect 8)
# ---------------------------------------------------------------------------

# DEFECT-8: invented link
def test_the_link_back_to_the_plan_is_opt_in():
    """The link back to the plan is sent only when the policy asks for it.
    Sent always, it would give every record a related identifier with no
    related work, which reads as satisfying I3."""
    assert "related_identifiers" not in _dataset_to_zenodo_metadata(dmp(), dataset(), TAG)
    meta = _dataset_to_zenodo_metadata(dmp(), dataset(), TAG, link_to_plan=True)
    assert meta["related_identifiers"][0]["relation"] == "isDocumentedBy"


# DEFECT-8: invented link
def test_declared_related_works_reach_the_record():
    """A related work the plan declares for a dataset reaches its record.

    Since v1.2 the standard defines ``dataset.related_identifier``, with
    DataCite's relation types, which Zenodo spells with a lower-case initial.
    """
    meta = _dataset_to_zenodo_metadata(dmp(), dataset(related=[related()]), TAG)
    assert meta["related_identifiers"] == [{
        "identifier": "https://doi.org/10.1093/gigascience/giad006",
        "relation": "isSupplementTo", "scheme": "doi"}]


def test_declared_relations_and_the_link_to_the_plan_coexist():
    ds = dataset(related=[related()])
    meta = _dataset_to_zenodo_metadata(dmp(), ds, TAG, link_to_plan=True)
    assert [r["relation"] for r in meta["related_identifiers"]] == [
        "isSupplementTo", "isDocumentedBy"]


@pytest.mark.parametrize("item,reason", [
    (related(relation_type="HasVersion"), "no relation type 'HasVersion'"),
    (related(identifier="local:42", type="other"), "no scheme"),
])
def test_a_relation_zenodo_cannot_take_is_reported_and_not_sent(item, reason, capsys):
    """Zenodo's relation types are a closed list, narrower than DataCite's."""
    meta = _dataset_to_zenodo_metadata(dmp(), dataset(related=[item]), TAG)
    assert "related_identifiers" not in meta
    assert reason in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Silent loss (defect 9)
# ---------------------------------------------------------------------------

# DEFECT-9: silent loss (distributions)
def test_every_distribution_influences_the_deposited_record():
    """A record carries one access right, so a dataset whose distributions
    disagree gets the most restrictive, and the adapter says so. Taking the
    first would deposit closed data openly when it is listed second."""
    ds = dataset(distributions=[
        distribution(licenses=[licence("https://creativecommons.org/licenses/by/4.0/")],
                     data_access="open"),
        distribution(licenses=[licence("https://opensource.org/licenses/MIT")],
                     data_access="closed"),
    ])
    meta = _dataset_to_zenodo_metadata(dmp(), ds, TAG)
    assert meta["access_right"] != "open", (
        "a closed distribution in the same dataset must not be silently dropped"
    )


# ---------------------------------------------------------------------------
# Two metadata models in Zenodo (defect 10)
# ---------------------------------------------------------------------------

# DEFECT-10: two metadata models in Zenodo
def test_the_adapter_writes_the_model_of_the_view_it_deposits_through():
    """Zenodo presents two metadata models on two API views, and what a policy
    can enforce depends on which one the adapter targets. The adapter deposits
    through the legacy view, so it writes that view's model: a creator's
    affiliation by name only, with no identifier for the organization, and each
    controlled term as a subject with its identifier and scheme.
    """
    ds = dataset(keyword=["metabolomics", "http://snomed.info/id/40733004"],
                 creators=[creator(affiliations=[affiliation()])])
    meta = _dataset_to_zenodo_metadata(dmp(), ds, TAG)
    assert meta["keywords"] == ["metabolomics"], "free text only"
    assert meta["subjects"] == [{"term": "http://snomed.info/id/40733004",
                                 "identifier": "http://snomed.info/id/40733004",
                                 "scheme": "snomed-ct"}]
    assert meta["creators"][0]["affiliation"] == "Universidad de Alcalá", (
        "the legacy view takes an affiliation by name; the ROR goes nowhere")


def test_the_plan_grants_are_mapped_in_the_form_the_deposit_api_takes():
    """``<Crossref Funder ID>::<number>``, the funder bare. A grant whose
    funder the plan names by ROR has no form the legacy API takes, and one only
    applied for is not a grant the data were produced under (grants.py)."""
    plan = dmp()
    plan.project = [Bag(title="A project", funding=[
        Bag(funder_id=Bag(identifier="https://doi.org/10.13039/501100000780", type="fundref"),
            grant_id=Bag(identifier="101003688"), funding_status="granted"),
        Bag(funder_id=Bag(identifier="https://ror.org/00k4n6c32", type="ror"),
            grant_id=Bag(identifier="101003688"), funding_status="granted"),
        Bag(funder_id=Bag(identifier="10.13039/100000002", type="fundref"),
            grant_id=Bag(identifier="5R01AI133749"), funding_status="applied"),
    ])]
    meta = _dataset_to_zenodo_metadata(plan, dataset(), TAG)
    assert meta["grants"] == [{"id": "10.13039/501100000780::101003688"}]


def test_a_plan_without_a_grant_sends_no_grants_key():
    assert "grants" not in _dataset_to_zenodo_metadata(dmp(funded=False), dataset(), TAG)
