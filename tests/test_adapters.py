"""
Adapter selection, the Dataverse mapping, and the two adapters agreeing on
their interface. The signature tests catch an adapter that stops accepting the
arguments the CLI passes it, which no other test would notice.
"""

from __future__ import annotations

import inspect

import pytest

from fair_publish.adapters import KNOWN_TARGETS, PublishError, build_adapter
from fair_publish.adapters.dataverse import DataverseAdapter, _author_entry
from fair_publish.adapters.zenodo import ZenodoAdapter

from conftest import Bag, affiliation, creator, dataset, distribution, dmp, orcid, related

CALLER_KWARGS = ("policy_version", "organization", "link_to_plan", "only_datasets")


@pytest.mark.parametrize("adapter", [ZenodoAdapter, DataverseAdapter],
                         ids=["zenodo", "dataverse"])
def test_every_adapter_accepts_what_the_cli_passes(adapter):
    """The CLI calls one signature for all targets, so all targets must have it."""
    params = inspect.signature(adapter.deposit_dmp).parameters
    missing = [k for k in CALLER_KWARGS if k not in params]
    assert not missing, f"{adapter.__name__}.deposit_dmp is missing {missing}"


def test_unknown_target_is_named_in_the_error():
    with pytest.raises(ValueError) as exc:
        build_adapter("figshare")
    assert "figshare" in str(exc.value)
    for known in KNOWN_TARGETS:
        assert known in str(exc.value)


def test_sandbox_is_refused_where_it_cannot_be_honoured():
    """Dataverse deposits wherever DATAVERSE_URL points, so it has no sandbox.
    Ignoring the flag would deposit to production during a rehearsal."""
    with pytest.raises(ValueError) as exc:
        build_adapter("dataverse", sandbox=True)
    assert "sandbox" in str(exc.value).lower()
    assert "DATAVERSE_URL" in str(exc.value), "the message must say what to do instead"
    assert "demo.dataverse.org" in str(exc.value), (
        "and name a test installation, since 'point it somewhere else' is not "
        "actionable for someone who does not know one exists")


def test_zenodo_requires_a_token_before_doing_anything(monkeypatch):
    monkeypatch.delenv("ZENODO_TOKEN", raising=False)
    with pytest.raises(ValueError):
        build_adapter("zenodo", sandbox=True)


def test_publish_error_carries_the_partial_state():
    """A failure halfway through must not lose the records already created."""
    err = PublishError("network died", {"a": {"record_id": "1"}})
    assert err.partial_state == {"a": {"record_id": "1"}}


# ---------------------------------------------------------------------------
# Dataverse author mapping, as in the Zenodo adapter
# ---------------------------------------------------------------------------

# DEFECT-6: empty mapping (affiliation)
def test_dataverse_affiliation_comes_from_the_plan_then_the_organisation():
    """The plan's affiliation wins, and the policy's covers a person the plan
    gives none."""
    contact = Bag(name="A Researcher", contact_id=orcid())
    assert "authorAffiliation" not in _author_entry(contact)
    entry = _author_entry(contact, {"affiliation": "University of Alcala"})
    assert entry["authorAffiliation"]["value"] == "University of Alcala"
    person = creator(affiliations=[affiliation()])
    entry = _author_entry(person, {"affiliation": "University of Alcala"})
    assert entry["authorAffiliation"]["value"] == "Universidad de Alcalá"


def test_dataverse_says_when_the_affiliation_comes_from_the_policy(capsys):
    """The policy's affiliation does not come from the plan, so it is declared."""
    _author_entry(Bag(name="A Researcher", contact_id=orcid()),
                  {"affiliation": "University of Alcala"})
    assert "the plan gives no affiliation" in capsys.readouterr().err
    _author_entry(creator(affiliations=[affiliation()]),
                  {"affiliation": "University of Alcala"})
    assert capsys.readouterr().err == ""


def test_dataverse_authors_are_the_dataset_creators():
    from fair_publish.adapters.dataverse import _dataset_to_dataverse_metadata
    meta = _dataset_to_dataverse_metadata(dmp(), dataset(creators=[creator()]), "v1.0.0")
    fields = _citation_fields(meta)
    assert [a["authorName"]["value"] for a in fields["author"]["value"]] == [
        "Carberry, Josiah"]
    assert fields["datasetContact"]["value"], "the contact is still the plan's"


@pytest.mark.parametrize("declared", ["restricted", "shared"])
def test_dataverse_records_restricted_access_in_the_terms(declared):
    """v1.3's ``restricted`` and the deprecated ``shared`` give the same terms."""
    from fair_publish.adapters.dataverse import _dataset_to_dataverse_metadata
    ds = dataset(distributions=[distribution(data_access=declared)])
    version = _dataset_to_dataverse_metadata(dmp(), ds, "v1.0.0")["datasetVersion"]
    assert version["fileAccessRequest"] is True
    assert version["termsOfAccess"].startswith("Access is restricted.")


def test_dataverse_says_it_does_not_send_related_identifiers(capsys):
    from fair_publish.adapters.dataverse import _dataset_to_dataverse_metadata
    _dataset_to_dataverse_metadata(dmp(), dataset(related=[related()]), "v1.0.0")
    assert "not sent" in capsys.readouterr().err


def test_dataverse_maps_orcid():
    contact = Bag(name="A Researcher", contact_id=orcid())
    entry = _author_entry(contact)
    assert entry["authorIdentifierScheme"]["value"] == "ORCID"
    assert entry["authorIdentifier"]["value"] == "0000-0003-3067-4180"


# ---------------------------------------------------------------------------
# Dataverse metadata mapping
# ---------------------------------------------------------------------------

def _citation_fields(meta):
    return {f["typeName"]: f for f in
            meta["datasetVersion"]["metadataBlocks"]["citation"]["fields"]}


def test_dataverse_maps_the_descriptive_fields():
    from fair_publish.adapters.dataverse import _dataset_to_dataverse_metadata
    from conftest import dataset, dmp
    fields = _citation_fields(_dataset_to_dataverse_metadata(dmp(), dataset(), "v1.0.0"))
    assert fields["title"]["value"] == "A dataset with a sufficiently long title"
    assert fields["keyword"]["value"], "keywords reach the citation block"
    assert fields["datasetContact"]["value"], "Dataverse requires a dataset contact"


def test_dataverse_honours_the_organisation_affiliation():
    from fair_publish.adapters.dataverse import _dataset_to_dataverse_metadata
    from conftest import dataset, dmp
    meta = _dataset_to_dataverse_metadata(dmp(), dataset(), "v1.0.0",
                                          organization={"affiliation": "IRyCIS"})
    author = _citation_fields(meta)["author"]["value"][0]
    assert author["authorAffiliation"]["value"] == "IRyCIS"


def test_dataverse_carries_access_and_licence():
    """Access terms and license reach the record, in the shape
    demo.dataverse.org accepts."""
    from fair_publish.adapters.dataverse import _dataset_to_dataverse_metadata
    from conftest import dataset, distribution, dmp
    ds = dataset(distributions=[distribution(data_access="closed")])
    version = _dataset_to_dataverse_metadata(dmp(), ds, "v1.0.0")["datasetVersion"]
    assert version["license"] == {"uri": "http://creativecommons.org/licenses/by/4.0"}, (
        "the plan's https form with a trailing slash must be normalised: "
        "Dataverse matches the installation's list character for character")
    assert "termsOfAccess" in version
    assert version["fileAccessRequest"] is False, "closed access requests nothing"


def test_dataverse_open_access_records_no_terms():
    from fair_publish.adapters.dataverse import _dataset_to_dataverse_metadata
    from conftest import dataset, dmp
    version = _dataset_to_dataverse_metadata(dmp(), dataset(), "v1.0.0")["datasetVersion"]
    assert "termsOfAccess" not in version
    assert "license" in version


def test_a_licence_the_installation_does_not_list_is_not_sent():
    """Dataverse rejects the whole document for an unknown license, so the
    mapping leaves it out and says so. The deposit refuses such a dataset
    (test_deposit_loop.py)."""
    from fair_publish.adapters.dataverse import _dataset_to_dataverse_metadata
    from conftest import dataset, distribution, dmp, licence
    ds = dataset(distributions=[distribution(licenses=[licence("https://example.org/made-up")])])
    version = _dataset_to_dataverse_metadata(dmp(), ds, "v1.0.0")["datasetVersion"]
    assert "license" not in version


# ---------------------------------------------------------------------------
# Dry-run mappers: the same uniformity requirement as deposit_dmp
# ---------------------------------------------------------------------------

def test_every_target_has_a_previewer():
    from fair_publish.adapters import build_previewer
    for target in KNOWN_TARGETS:
        assert callable(build_previewer(target))


def test_previewing_an_unknown_target_is_named_in_the_error():
    from fair_publish.adapters import build_previewer
    with pytest.raises(ValueError) as exc:
        build_previewer("figshare")
    assert "figshare" in str(exc.value)


def test_dataverse_preview_maps_without_credentials(monkeypatch):
    """A preview must not need the token or the server URL a deposit needs."""
    monkeypatch.delenv("DATAVERSE_TOKEN", raising=False)
    monkeypatch.delenv("DATAVERSE_URL", raising=False)
    from fair_publish.adapters.dataverse import preview_dmp
    from conftest import dmp
    records = preview_dmp(dmp(), "v1.0.0", organization={"affiliation": "IRyCIS"})
    assert len(records) == 1
    assert records[0]["target"] == "dataverse"
    fields = _citation_fields(records[0]["metadata"])
    assert fields["author"]["value"][0]["authorAffiliation"]["value"] == "IRyCIS"


def test_a_dataset_without_an_identifier_is_not_previewed():
    """Consistent with the deposit loop, which skips it to avoid a state collision."""
    from fair_publish.adapters.zenodo import preview_dmp
    from conftest import dataset, dmp
    assert preview_dmp(dmp(datasets=[dataset(identifier="")]), "v1.0.0") == []


def test_author_identifier_scheme_is_a_controlled_vocabulary():
    """Dataverse rejects the whole deposit if this is sent as a primitive, and
    no local check can tell the difference."""
    contact = Bag(name="A Researcher", contact_id=orcid())
    scheme = _author_entry(contact)["authorIdentifierScheme"]
    assert scheme["typeClass"] == "controlledVocabulary", scheme
    assert scheme["value"] == "ORCID"


def test_subject_is_a_repeatable_controlled_vocabulary():
    """Also rejected by the server when sent as a single primitive value."""
    from fair_publish.adapters.dataverse import _dataset_to_dataverse_metadata
    from conftest import dataset, dmp
    subject = _citation_fields(
        _dataset_to_dataverse_metadata(dmp(), dataset(), "v1.0.0"))["subject"]
    assert subject["typeClass"] == "controlledVocabulary"
    assert subject["multiple"] is True
    assert subject["value"] == ["Other"]


def test_the_catch_all_subject_is_declared_beside_each_record():
    """'Other' does not come from the plan, so the preview says so."""
    from fair_publish.adapters.dataverse import preview_dmp
    from conftest import dmp
    [record] = preview_dmp(dmp(), "v1.0.0")
    assert record["notes"] == [
        "subject ['Other'] does not come from the plan, and no rule checks it: "
        "every record gets it, since Dataverse requires a subject from its own "
        "list and the plan has no element that maps onto it."]


def test_production_date_comes_from_the_plan_not_the_release_tag():
    """productionDate is a date, so Dataverse would reject a release tag there."""
    from fair_publish.adapters.dataverse import _dataset_to_dataverse_metadata
    from conftest import dataset, dmp
    ds = dataset()
    ds.issued = "2017-07-03T00:00:00Z"
    fields = _citation_fields(_dataset_to_dataverse_metadata(dmp(), ds, "v1.0.0"))
    assert fields["productionDate"]["value"] == "2017-07-03"


def test_no_production_date_when_the_plan_states_none():
    """Omitted rather than invented: Dataverse versions records itself."""
    from fair_publish.adapters.dataverse import _dataset_to_dataverse_metadata
    from conftest import dataset, dmp
    fields = _citation_fields(_dataset_to_dataverse_metadata(dmp(), dataset(), "v1.0.0"))
    assert "productionDate" not in fields
