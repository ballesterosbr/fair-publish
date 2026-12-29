"""
The deposit loop of both adapters, driven by a scripted transport.

The loop creates records in a repository that only accepts appends, and the
state file is the only record that they exist. The cases worth testing are the
ones where the server stops behaving halfway through, which a live server
cannot be asked to do on demand.
"""

from __future__ import annotations

import pytest
from requests.exceptions import ConnectionError as RequestsConnectionError

from fair_publish.adapters import PublishError
from fair_publish.adapters.dataverse import DataverseAdapter
from fair_publish.adapters.zenodo import ZenodoAdapter

from conftest import (Bag, FakeResponse, FakeSession, dataset, dmp,
                      zenodo_draft)


def zenodo(session, **kw):
    return ZenodoAdapter(token="test-token", sandbox=True, session=session, **kw)


def dataverse(session):
    return DataverseAdapter(token="test-token", server_url="https://dv.example.org",
                            dataverse_alias="root", session=session)


def two_datasets():
    return dmp(datasets=[dataset(title="First dataset, long enough", identifier="ds-1"),
                         dataset(title="Second dataset, long enough", identifier="ds-2")])


def funded(funder: str = "10.13039/501100000780", number: str = "101003688",
           status: str = "granted"):
    """A plan whose project names one grant, by Crossref Funder ID and number."""
    plan = dmp()
    plan.project = [Bag(title="A project", funding=[Bag(
        funder_id=Bag(identifier=funder, type="fundref"),
        grant_id=Bag(identifier=number, type="other"),
        funding_status=status)])]
    return plan


# ---------------------------------------------------------------------------
# Zenodo — the happy path, asserted on the wire rather than on the return value
# ---------------------------------------------------------------------------

def test_a_new_dataset_is_created_and_recorded():
    session = FakeSession(*zenodo_draft(dep_id=999))
    state = zenodo(session).deposit_dmp(dmp(), {}, "v1.2.0", policy_version="3.0")

    entry = state["https://doi.org/10.5281/zenodo.0000000"]
    assert entry == {"record_id": "999", "policy_version": "3.0",
                     "plan_version": "v1.2.0"}


def test_the_metadata_put_targets_the_draft_just_created():
    """A wrong id here writes one dataset's metadata over another's record."""
    session = FakeSession(*zenodo_draft(dep_id=999))
    zenodo(session).deposit_dmp(dmp(), {}, "v1.0.0")

    create, meta, upload = session.calls
    assert create.method == "POST" and create.url.endswith("/deposit/depositions")
    assert meta.method == "PUT" and meta.url.endswith("/deposit/depositions/999")
    assert upload.url.endswith("/deposit/depositions/999/files")


def test_the_mapped_metadata_is_what_reaches_zenodo():
    """The mapper is unit-tested elsewhere; this pins that the loop sends it."""
    session = FakeSession(*zenodo_draft())
    zenodo(session).deposit_dmp(dmp(), {}, "v2.0.0")

    sent = session.calls[1].json["metadata"]
    assert sent["upload_type"] == "dataset"
    assert sent["version"] == "v2.0.0"
    assert sent["access_right"] == "open"


def test_sandbox_requests_never_reach_production():
    session = FakeSession(*zenodo_draft())
    zenodo(session).deposit_dmp(dmp(), {}, "v1.0.0")
    assert all("sandbox.zenodo.org" in c.url for c in session.calls)


def test_an_existing_record_takes_the_new_version_path():
    """Two calls, no placeholder upload: the file came across with the version."""
    session = FakeSession(
        FakeResponse({"links": {"latest_draft": "https://sandbox.zenodo.org/api/"
                                                "deposit/depositions/777"}}),
        FakeResponse({"metadata": {"prereserve_doi": {"doi": "10.5281/zenodo.777"}}}),
    )
    session.pages["/deposit/depositions/555"] = FakeResponse(
        {"id": 555, "submitted": True, "state": "done"})
    prior = {"https://doi.org/10.5281/zenodo.0000000":
             {"record_id": "555", "policy_version": "1.0", "plan_version": "v1.0.0"}}
    state = zenodo(session).deposit_dmp(dmp(), prior, "v1.1.0", policy_version="2.0")

    assert session.calls[0].url.endswith("/deposit/depositions/555/actions/newversion")
    assert len(session.calls) == 2, "a new version must not upload a second placeholder"
    assert state["https://doi.org/10.5281/zenodo.0000000"]["record_id"] == "777"


def test_a_draft_not_yet_published_is_updated_in_place():
    """Zenodo versions only a published record. A draft the previous release
    left unpublished, because nobody published it or `publish` held it, gets
    the new release's metadata in place: that is how a held draft is fixed."""
    session = FakeSession(
        FakeResponse({"id": 555, "metadata": {"prereserve_doi": {"doi": "10.5281/zenodo.555"}}}),
    )
    session.pages["/deposit/depositions/555"] = FakeResponse(
        {"id": 555, "submitted": False, "state": "unsubmitted"})
    prior = {"https://doi.org/10.5281/zenodo.0000000":
             {"record_id": "555", "policy_version": "1.0", "plan_version": "v1.0.0"}}
    state = zenodo(session).deposit_dmp(dmp(), prior, "v1.1.0", policy_version="2.0")

    assert [(c.method, c.url.rsplit("/api", 1)[1]) for c in session.calls] == [
        ("PUT", "/deposit/depositions/555")], "no new version, no second placeholder"
    assert session.calls[0].json["metadata"]["version"] == "v1.1.0"
    entry = state["https://doi.org/10.5281/zenodo.0000000"]
    assert (entry["record_id"], entry["plan_version"]) == ("555", "v1.1.0")


# ---------------------------------------------------------------------------
# Zenodo — failing halfway through, which is the whole reason for a fake
# ---------------------------------------------------------------------------

def test_a_failure_on_the_second_dataset_keeps_the_first():
    """Losing the first record id would re-deposit it on the next run."""
    session = FakeSession(*zenodo_draft(dep_id=111),
                          RequestsConnectionError("connection reset"))

    with pytest.raises(PublishError) as exc:
        zenodo(session).deposit_dmp(two_datasets(), {}, "v1.0.0")

    assert exc.value.partial_state["ds-1"]["record_id"] == "111"
    assert "ds-2" not in exc.value.partial_state


def test_an_http_error_is_reported_as_a_publish_error():
    """raise_for_status raises HTTPError, which the loop must not let escape raw."""
    session = FakeSession(FakeResponse({"message": "rate limited"}, status=429))
    with pytest.raises(PublishError):
        zenodo(session).deposit_dmp(dmp(), {}, "v1.0.0")


def test_a_malformed_new_version_response_does_not_empty_the_state():
    """An error part-way through keeps the state of every record already made.

    The second dataset is in the state file from an earlier run, and Zenodo
    answers its new-version request without a latest_draft link. The error must
    carry the full state, or the CLI would write an empty one over
    zenodo_state.json and the next run would deposit both datasets again.
    """
    session = FakeSession(
        *zenodo_draft(dep_id=111),                  # ds-1 deposits cleanly
        FakeResponse({"links": {}}),                # ds-2 comes back malformed
    )
    session.pages["/deposit/depositions/222"] = FakeResponse({"id": 222, "submitted": True})
    prior = {"ds-2": {"record_id": "222", "policy_version": "1.0",
                      "plan_version": "v1.0.0"}}

    with pytest.raises(PublishError) as exc:
        zenodo(session).deposit_dmp(two_datasets(), prior, "v2.0.0")

    partial = exc.value.partial_state
    assert partial.get("ds-1", {}).get("record_id") == "111", "deposited this run"
    assert partial.get("ds-2", {}).get("record_id") == "222", "deposited previously"


# ---------------------------------------------------------------------------
# Zenodo — the datasets that must not be deposited at all
# ---------------------------------------------------------------------------

def test_a_held_dataset_produces_no_request():
    """Under per-dataset admission the held dataset must not reach the network."""
    session = FakeSession(*zenodo_draft(dep_id=111))
    state = zenodo(session).deposit_dmp(two_datasets(), {}, "v1.0.0",
                                        only_datasets={"ds-1"})
    assert set(state) == {"ds-1"}
    assert all("depositions/999" not in c.url for c in session.calls)


def test_a_dataset_without_an_identifier_is_skipped_before_any_request():
    """No key means no state entry, and a deposit we could not record is worse
    than one we did not make."""
    plan = dmp(datasets=[dataset(identifier="")])
    session = FakeSession()  # any request at all fails the test
    assert zenodo(session).deposit_dmp(plan, {}, "v1.0.0") == {}
    assert session.calls == []


def test_an_unusable_state_entry_stops_the_run():
    """A state entry with no record_id cannot be versioned, and creating a fresh
    record instead would silently duplicate a permanent one."""
    session = FakeSession()
    with pytest.raises(ValueError, match="record_id"):
        zenodo(session).deposit_dmp(
            dmp(), {"https://doi.org/10.5281/zenodo.0000000": {"policy_version": "1"}},
            "v1.0.0")
    assert session.calls == []


# ---------------------------------------------------------------------------
# Dataverse
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Zenodo — grants, which it takes only from its own award vocabulary
# ---------------------------------------------------------------------------

def test_a_grant_zenodo_lists_reaches_the_record():
    """The EC grant of plan 101003688 is listed under the plan's own number."""
    session = FakeSession(*zenodo_draft())
    zenodo(session).deposit_dmp(funded(), {}, "v1.0.0")
    assert session.calls[1].json["metadata"]["grants"] == [
        {"id": "10.13039/501100000780::101003688"}]


def test_a_grant_zenodo_does_not_list_is_left_out_and_said(capsys):
    """Zenodo rejects a whole deposit that names an award its vocabulary does
    not list. The vocabulary lists the NIH project only by budget year, and
    choosing a year would write what the plan does not say, so the grant is left
    out and the numbers Zenodo lists are named."""
    session = FakeSession(*zenodo_draft())
    state = zenodo(session).deposit_dmp(
        funded("https://doi.org/10.13039/100000002", "5R01AI133749"), {}, "v1.0.0")
    assert state, "the deposit still happens"
    assert "grants" not in session.calls[1].json["metadata"]
    err = capsys.readouterr().err
    assert "[grant not sent] 10.13039/100000002::5R01AI133749" in err
    assert "it lists 5R01AI133749-02, 5R01AI133749-05" in err


def test_a_vocabulary_that_cannot_be_asked_leaves_the_grant_out(capsys):
    """An unchecked grant could cost the whole record, so it is not sent."""
    class NoVocabulary(FakeSession):
        def get(self, url, **kw):
            self.reads.append(url)
            raise RequestsConnectionError("vocabulary unreachable")

    session = NoVocabulary(*zenodo_draft())
    zenodo(session).deposit_dmp(funded(), {}, "v1.0.0")
    assert "grants" not in session.calls[1].json["metadata"]
    assert "could not be asked" in capsys.readouterr().err


def test_a_funding_only_applied_for_is_not_looked_up_or_sent():
    session = FakeSession(*zenodo_draft())
    zenodo(session).deposit_dmp(funded(status="applied"), {}, "v1.0.0")
    assert "grants" not in session.calls[1].json["metadata"]
    assert session.reads == [], "nothing to look up"


def test_dataverse_creates_into_the_configured_alias():
    session = FakeSession(FakeResponse({"data": {"persistentId": "doi:10.5072/ABC"}}))
    state = dataverse(session).deposit_dmp(dmp(), {}, "v1.0.0", policy_version="3.0")

    assert session.calls[0].url == \
        "https://dv.example.org/api/v1/dataverses/root/datasets"
    assert state["https://doi.org/10.5281/zenodo.0000000"] == {
        "persistent_id": "doi:10.5072/ABC", "policy_version": "3.0",
        "plan_version": "v1.0.0"}


def test_dataverse_updates_the_draft_of_an_existing_dataset():
    session = FakeSession(FakeResponse({}))
    prior = {"https://doi.org/10.5281/zenodo.0000000":
             {"persistent_id": "doi:10.5072/ABC", "policy_version": "1.0",
              "plan_version": "v1.0.0"}}
    dataverse(session).deposit_dmp(dmp(), prior, "v1.1.0")

    call = session.calls[0]
    assert call.method == "PUT" and call.url.endswith("/datasets/:persistentId/versions/:draft")
    assert call.params == {"persistentId": "doi:10.5072/ABC"}


def test_dataverse_refuses_a_state_entry_it_cannot_read():
    """An entry with no persistent_id, written by another target or truncated,
    is refused, not taken for a dataset never deposited."""
    session = FakeSession(FakeResponse({"data": {"persistentId": "doi:10.5072/NEW"}}))
    prior = {"https://doi.org/10.5281/zenodo.0000000": {"record_id": "12345"}}

    with pytest.raises(ValueError, match="persistent_id"):
        dataverse(session).deposit_dmp(dmp(), prior, "v1.0.0")
    assert session.calls == [], "no duplicate may be created"


def test_dataverse_keeps_the_first_dataset_when_the_second_fails():
    session = FakeSession(FakeResponse({"data": {"persistentId": "doi:10.5072/ONE"}}),
                          RequestsConnectionError("connection reset"))

    with pytest.raises(PublishError) as exc:
        dataverse(session).deposit_dmp(two_datasets(), {}, "v1.0.0")

    assert exc.value.partial_state["ds-1"]["persistent_id"] == "doi:10.5072/ONE"
    assert "ds-2" not in exc.value.partial_state


def test_the_licence_catalogue_is_read_from_the_target():
    """Which licenses are acceptable is configured per installation, not per
    product, so it has to be asked of the server being deposited to. One that
    lists only CC BY-SA cannot carry a dataset's CC BY license."""
    session = FakeSession()
    session.licences = [{"name": "CC BY-SA 4.0",
                         "uri": "http://creativecommons.org/licenses/by-sa/4.0"}]
    refused = dataverse(session).refusals(dmp())
    assert any(u.endswith("/api/licenses") for u in session.reads)
    assert "does not list its licence" in next(iter(refused.values()))


def test_a_dataset_whose_licence_the_installation_lacks_is_never_sent():
    """Fail closed: a record without the license the plan declared and the
    policy checked is never sent."""
    session = FakeSession()
    session.licences = [{"name": "CC BY-SA 4.0",
                         "uri": "http://creativecommons.org/licenses/by-sa/4.0"}]
    with pytest.raises(PublishError) as exc:
        dataverse(session).deposit_dmp(dmp(), {}, "v1.0.0")
    assert "not deposited" in str(exc.value)
    assert session.calls == [], "nothing reaches the server"


def test_an_unreachable_catalogue_does_not_stop_the_deposit():
    """A stock installation's licenses are assumed and the substitution said."""
    from requests.exceptions import ConnectionError as CE

    class NoCatalogue(FakeSession):
        def get(self, url, **kw):
            self.reads.append(url)
            raise CE("catalogue unreachable")

    session = NoCatalogue(FakeResponse({"data": {"persistentId": "doi:10.5072/A"}}))
    state = dataverse(session).deposit_dmp(dmp(), {}, "v1.0.0")
    assert state, "the deposit still happens"
    assert session.calls[0].json["datasetVersion"]["license"]["uri"].endswith("by/4.0")
