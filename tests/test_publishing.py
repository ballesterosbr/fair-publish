"""
Publishing a draft only if it still says what was deposited.

Anyone with access to a draft can edit it before it is published, and such an
edit has not passed the check. ``fair-publish publish`` compares each draft
with what the deposit sent, ignoring only what the repository changes by
itself. For Zenodo, the first tests use what the tool sent in a sandbox deposit
(evaluation/probes/) and the draft Zenodo returned, verbatim and edited by hand.
"""

from __future__ import annotations

import copy

import pytest
from requests.exceptions import ConnectionError as RequestsConnectionError

from fair_publish.adapters import PublishError, differences
from fair_publish.adapters.dataverse import DataverseAdapter, _dataset_to_dataverse_metadata
from fair_publish.adapters.zenodo import (ZenodoAdapter, _as_drafted,
                                          _dataset_to_zenodo_metadata, _normalised)

from conftest import FakeResponse, FakeSession, dataset, dmp

# ---------------------------------------------------------------------------
# What Zenodo does to a draft, from a sandbox deposit
# ---------------------------------------------------------------------------

#: The metadata the tool sent for the probe's draft.
A5_SENT = {
    "upload_type": "dataset",
    "title": "fair-publish probe A5 (sandbox draft, to be deleted)",
    "description": "Probe record. It carries the grant the plan declares (NIH, "
                   "5R01AI133749), to see whether the legacy deposit API stores it "
                   "and how the InvenioRDM view shows it.",
    "creators": [{"name": "Carberry, Josiah", "orcid": "0000-0002-1825-0097",
                  "affiliation": "Brown University"}],
    "keywords": ["deposit probe"], "access_right": "open", "version": "v0.0.0-a5probe",
    "license": "CC-BY-4.0", "grants": [{"id": "10.13039/100000002::5R01AI133749-05"}],
}

#: The draft as Zenodo's legacy API returned it (account fields left out).
A5_STORED = {
    "created": "2026-12-15T21:34:11.370558+00:00", "state": "unsubmitted",
    "submitted": False,
    "metadata": {
        "title": "fair-publish probe A5 (sandbox draft, to be deleted)",
        "publication_date": "2026-12-15",
        "description": A5_SENT["description"], "access_right": "open",
        "creators": [{"name": "Carberry, Josiah", "affiliation": "Brown University",
                      "orcid": "0000-0002-1825-0097"}],
        "keywords": ["deposit probe"], "version": "v0.0.0-a5probe",
        "grants": [{"id": "10.13039/100000002::5R01AI133749-05"}],
        "license": "cc-by-4.0", "imprint_publisher": "Zenodo", "upload_type": "dataset",
        "prereserve_doi": {"doi": "10.5281/zenodo.661982", "recid": 661982},
    },
}


def test_a_draft_zenodo_stored_untouched_matches_what_was_sent():
    """Zenodo lower-cases the license and fills in three fields of its own."""
    assert differences(_normalised(A5_SENT), _as_drafted(A5_STORED)) == []


def test_a_doi_related_identifier_kept_without_its_resolver_matches():
    """Zenodo keeps https://doi.org/10.1371/x as 10.1371/x."""
    sent = {"related_identifiers": [{"identifier": "https://doi.org/10.1371/journal.pbio.3000125",
                                     "relation": "isSupplementTo", "scheme": "doi"}]}
    stored = {"created": "2026-12-15", "metadata": {"related_identifiers": [
        {"identifier": "10.1371/journal.pbio.3000125", "relation": "isSupplementTo",
         "scheme": "doi"}]}}
    assert differences(_normalised(sent), _as_drafted(stored)) == []


def test_an_edit_by_hand_is_reported_field_by_field():
    edited = copy.deepcopy(A5_STORED)
    del edited["metadata"]["license"]
    edited["metadata"]["notes"] = "Edited in the web form"
    edited["metadata"]["creators"][0].pop("orcid")
    assert differences(_normalised(A5_SENT), _as_drafted(edited)) == [
        "creators[0].orcid: deposited '0000-0002-1825-0097', the draft has none",
        "license: deposited 'cc-by-4.0', the draft has none",
        "notes: not deposited, the draft has 'Edited in the web form'",
    ]


def test_a_field_zenodo_fills_in_counts_once_someone_changes_it():
    edited = copy.deepcopy(A5_STORED)
    edited["metadata"]["publication_date"] = "2020-01-01"
    assert differences(_normalised(A5_SENT), _as_drafted(edited)) == [
        "publication_date: not deposited, the draft has '2020-01-01'"]


#: What the deposit workflow sent, run on GitHub against the sandbox, for a
#: dataset licensed CC0, and the draft as the legacy API returned it.
E2E_SENT = {
    "upload_type": "dataset",
    "title": "Synthetic sensor readings, test series B",
    "description": "A second series of invented hourly temperature and relative "
                   "humidity readings, from the same ten imaginary sensors over the "
                   "following thirty days. Generated for a software test, it "
                   "describes nothing real.",
    "creators": [{"name": "Carberry, Josiah", "orcid": "0000-0002-1825-0097",
                  "affiliation": "Brown University"}],
    "keywords": ["synthetic data", "sensor readings", "software test"],
    "access_right": "open", "version": "v1.0.0", "license": "CC0-1.0",
}

E2E_STORED = {
    "created": "2026-12-30T09:15:31.680068+00:00", "state": "unsubmitted",
    "submitted": False,
    "metadata": {
        "title": E2E_SENT["title"], "publication_date": "2026-12-30",
        "description": E2E_SENT["description"], "access_right": "open",
        "creators": [{"name": "Carberry, Josiah", "affiliation": "Brown University",
                      "orcid": "0000-0002-1825-0097"}],
        "keywords": ["synthetic data", "sensor readings", "software test"],
        "version": "v1.0.0", "license": "cc-zero", "imprint_publisher": "Zenodo",
        "upload_type": "dataset",
        "prereserve_doi": {"doi": "10.5281/zenodo.671942", "recid": 671942},
    },
}


def test_a_cc0_draft_zenodo_returns_as_cc_zero_matches():
    """The legacy API returns CC0-1.0 under its older name, cc-zero."""
    assert differences(_normalised(E2E_SENT), _as_drafted(E2E_STORED)) == []


@pytest.mark.parametrize("sent, returned", [
    ("MIT", "mit-license"), ("Apache-2.0", "apache2.0"), ("ODbL-1.0", "odc-odbl"),
    ("PDDL-1.0", "odc-pddl"), ("ODC-BY-1.0", "odc-by"), ("GPL-3.0-only", "gpl-3.0"),
])
def test_a_license_returned_under_an_older_name_matches(sent, returned):
    stored = copy.deepcopy(E2E_STORED)
    stored["metadata"]["license"] = returned
    assert differences(_normalised(dict(E2E_SENT, license=sent)),
                       _as_drafted(stored)) == []


def test_a_license_changed_by_hand_to_cc0_is_still_reported():
    assert differences(_normalised(dict(E2E_SENT, license="CC-BY-4.0")),
                       _as_drafted(E2E_STORED)) == [
        "license: deposited 'cc-by-4.0', the draft has 'cc0-1.0'"]


# ---------------------------------------------------------------------------
# Zenodo: reading the drafts of a release, and publishing one
# ---------------------------------------------------------------------------

KEY = "https://doi.org/10.5281/zenodo.0000000"   # conftest's default dataset id
RELEASE = "v1.0.0"


def zenodo(session):
    return ZenodoAdapter(token="test-token", sandbox=True, session=session)


def zenodo_stored(plan) -> dict:
    """The draft of the plan's dataset as Zenodo would keep it."""
    meta = _dataset_to_zenodo_metadata(plan, plan.dataset[0], RELEASE)
    meta.pop("grants", None)                 # conftest's grant names no funder
    meta["license"] = meta["license"].lower()
    meta.update(publication_date="2026-12-15", imprint_publisher="Zenodo",
                prereserve_doi={"doi": "10.5072/zenodo.999", "recid": 999})
    return {"id": 999, "created": "2026-12-15T10:00:00+00:00", "state": "unsubmitted",
            "submitted": False, "metadata": meta}


def deposited(record="999", release=RELEASE):
    return {KEY: {"record_id": record, "policy_version": "1.0", "plan_version": release}}


def test_a_draft_that_still_matches_can_be_published():
    plan = dmp()
    session = FakeSession()
    session.pages["/deposit/depositions/999"] = FakeResponse(zenodo_stored(plan))
    [check] = zenodo(session).check_drafts(plan, deposited(), RELEASE)
    assert (check.key, check.record, check.status, check.differences) == (
        KEY, "999", "matches", [])
    assert session.calls == [], "checking writes nothing"


def test_a_draft_edited_by_hand_is_held_with_what_changed():
    plan = dmp()
    stored = zenodo_stored(plan)
    stored["metadata"]["access_right"] = "closed"
    session = FakeSession()
    session.pages["/deposit/depositions/999"] = FakeResponse(stored)
    [check] = zenodo(session).check_drafts(plan, deposited(), RELEASE)
    assert check.status == "differs"
    assert check.differences == [
        "access_right: deposited 'open', the draft has 'closed'"]


def test_a_record_already_public_is_reported_not_checked():
    plan = dmp()
    stored = dict(zenodo_stored(plan), submitted=True, state="done")
    session = FakeSession()
    session.pages["/deposit/depositions/999"] = FakeResponse(stored)
    [check] = zenodo(session).check_drafts(plan, deposited(), RELEASE)
    assert check.status == "published"


def test_a_dataset_deposited_by_another_release_has_no_draft_from_this_one():
    session = FakeSession()
    [check] = zenodo(session).check_drafts(dmp(), deposited(release="v0.9.0"), RELEASE)
    assert check.status == "missing"
    assert session.reads == [], "nothing to read"


def test_a_draft_that_cannot_be_read_cannot_be_vouched_for():
    session = FakeSession()
    session.pages["/deposit/depositions/999"] = RequestsConnectionError("reset")
    [check] = zenodo(session).check_drafts(dmp(), deposited(), RELEASE)
    assert check.status == "unreadable" and "reset" in check.differences[0]


def test_publishing_a_zenodo_draft_is_one_request_to_its_publish_action():
    session = FakeSession(FakeResponse({"id": 999, "doi": "10.5072/zenodo.999"}, status=202))
    assert zenodo(session).publish_draft("999") == "10.5072/zenodo.999"
    [call] = session.calls
    assert call.method == "POST"
    assert call.url == "https://sandbox.zenodo.org/api/deposit/depositions/999/actions/publish"


def test_a_publish_zenodo_refuses_is_an_error_not_a_silent_skip():
    session = FakeSession(FakeResponse({"message": "Validation error"}, status=400))
    with pytest.raises(PublishError, match="did not publish draft 999"):
        zenodo(session).publish_draft("999")


# ---------------------------------------------------------------------------
# Dataverse
# ---------------------------------------------------------------------------

PID = "doi:10.5072/FK2/ABC"


def dataverse(session):
    return DataverseAdapter(token="test-token", server_url="https://dv.example.org",
                            dataverse_alias="root", session=session)


def dataverse_stored(plan, state="DRAFT") -> dict:
    """The draft as the server answers: what was sent, its fields in another
    order, and what demo.dataverse.org (6.12.1) added to each draft: the
    license's name and icon, access requests on, and a version's bookkeeping."""
    sent = _dataset_to_dataverse_metadata(plan, plan.dataset[0], RELEASE,
                                          licences=None)["datasetVersion"]
    assert "fileAccessRequest" not in sent, "the plan declares open access"
    version = copy.deepcopy(sent)
    version["metadataBlocks"]["citation"]["fields"].reverse()
    version["license"] = dict(version["license"], name="CC BY 4.0",
                              iconUri="https://licensebuttons.net/l/by/4.0/88x31.png")
    version.update(id=7, datasetId=3, datasetPersistentId=PID, versionState=state,
                   fileAccessRequest=True, files=[], createTime="2026-12-16T10:48:03Z")
    return {"status": "OK", "data": version}


def dataverse_deposited(release=RELEASE):
    return {KEY: {"persistent_id": PID, "policy_version": "1.0", "plan_version": release}}


def test_a_dataverse_draft_that_still_matches_can_be_published():
    plan = dmp()
    session = FakeSession()
    session.pages["/versions/:latest"] = FakeResponse(dataverse_stored(plan))
    [check] = dataverse(session).check_drafts(plan, dataverse_deposited(), RELEASE)
    assert (check.record, check.status, check.differences) == (PID, "matches", [])


def test_a_dataverse_draft_that_lost_a_keyword_is_held():
    plan = dmp()
    stored = dataverse_stored(plan)
    fields = stored["data"]["metadataBlocks"]["citation"]["fields"]
    stored["data"]["metadataBlocks"]["citation"]["fields"] = [
        f for f in fields if f["typeName"] != "keyword"]
    session = FakeSession()
    session.pages["/versions/:latest"] = FakeResponse(stored)
    [check] = dataverse(session).check_drafts(plan, dataverse_deposited(), RELEASE)
    assert check.status == "differs"
    assert check.differences[0].startswith("keyword: deposited")


def held_by(change) -> list[str]:
    """The differences a draft shows after ``change`` edits the server's answer."""
    plan = dmp()
    stored = dataverse_stored(plan)
    change(stored["data"])
    session = FakeSession()
    session.pages["/versions/:latest"] = FakeResponse(stored)
    [check] = dataverse(session).check_drafts(plan, dataverse_deposited(), RELEASE)
    assert check.status == "differs"
    return check.differences


def test_a_dataverse_draft_whose_licence_was_changed_is_held():
    def to_cc0(version):
        version["license"] = {"name": "CC0 1.0",
                              "uri": "http://creativecommons.org/publicdomain/zero/1.0"}
    assert held_by(to_cc0) == [
        "license: deposited 'creativecommons.org/licenses/by/4.0', "
        "the draft has 'creativecommons.org/publicdomain/zero/1.0'"]


def test_a_dataverse_draft_whose_licence_was_removed_is_held():
    assert held_by(lambda version: version.pop("license"))[0].startswith(
        "license: deposited")


def test_access_requests_turned_off_in_a_dataverse_draft_hold_it():
    def off(version):
        version["fileAccessRequest"] = False
    assert held_by(off) == ["fileAccessRequest: not deposited, the draft has False"]


def test_terms_of_access_written_into_a_dataverse_draft_hold_it():
    def terms(version):
        version["termsOfAccess"] = "Ask the curator."
    assert held_by(terms) == [
        "termsOfAccess: not deposited, the draft has 'Ask the curator.'"]


def test_a_released_dataverse_version_is_reported_not_checked():
    plan = dmp()
    session = FakeSession()
    session.pages["/versions/:latest"] = FakeResponse(dataverse_stored(plan, "RELEASED"))
    [check] = dataverse(session).check_drafts(plan, dataverse_deposited(), RELEASE)
    assert check.status == "published"


def test_publishing_a_dataverse_draft_makes_a_major_version():
    session = FakeSession(FakeResponse({"status": "OK"}))
    assert dataverse(session).publish_draft(PID) == PID
    [call] = session.calls
    assert call.url.endswith("/api/v1/datasets/:persistentId/actions/:publish")
    assert call.params == {"persistentId": PID, "type": "major"}
    assert not session.reads, "a publication answered with 200 is already done"


# demo.dataverse.org (6.13.1) answered the publication of the two datasets of
# 30 December 2026 this way, and released each about 8 s later.
IN_PROGRESS = FakeResponse({"status": "WORKFLOW_IN_PROGRESS",
                            "data": {"persistentUrl": "https://doi.org/10.5072/FK2/ABC",
                                     "locks": []}}, status=202)


def version_state(state: str) -> FakeResponse:
    return FakeResponse({"status": "OK", "data": {"versionState": state}})


@pytest.fixture
def naps(monkeypatch) -> list[float]:
    """The waits between reads, recorded instead of slept."""
    taken: list[float] = []
    monkeypatch.setattr("time.sleep", taken.append)
    return taken


def test_a_publication_finished_in_the_background_counts_once_released(naps):
    session = FakeSession(IN_PROGRESS)
    session.pages["/versions/:latest"] = [version_state("DRAFT"), version_state("DRAFT"),
                                          version_state("RELEASED")]
    assert dataverse(session).publish_draft(PID) == PID
    assert len(session.reads) == 3
    assert naps == [2.0, 2.0]


def test_a_publication_still_unfinished_is_not_reported_as_done(naps):
    session = FakeSession(IN_PROGRESS)
    session.pages["/versions/:latest"] = [version_state("DRAFT")]
    adapter = dataverse(session)
    adapter.publish_reads = 3
    with pytest.raises(PublishError, match=r"after 6 s its latest version is still DRAFT\. "
                                           r"Run publish again later"):
        adapter.publish_draft(PID)
    assert len(session.reads) == 3


def test_a_read_that_fails_while_waiting_is_made_again(naps):
    session = FakeSession(IN_PROGRESS)
    session.pages["/versions/:latest"] = [RequestsConnectionError("reset"),
                                          version_state("RELEASED")]
    assert dataverse(session).publish_draft(PID) == PID
    assert naps == [2.0]
