"""
Shared builders for the test suite.

The rules and the Zenodo mapper read their inputs only through ``getattr`` with
defaults, so attribute bags stand in for madmpy objects. They keep the rule
tests fast and let a test build states the model forbids, such as a condition
the schema already guarantees. Tests about the RDA model itself use madmpy
directly (``test_model_constraints.py``).
"""

from __future__ import annotations

from urllib.parse import unquote

import pytest


class Bag:
    """Attribute bag. Absent attributes behave as absent maDMP fields."""

    def __init__(self, **kw):
        self.__dict__.update(kw)

    def __repr__(self) -> str:  # keeps assertion output readable
        inner = ", ".join(f"{k}={v!r}" for k, v in self.__dict__.items())
        return f"Bag({inner})"


def licence(ref: str = "https://creativecommons.org/licenses/by/4.0/") -> Bag:
    return Bag(license_ref=ref, start_date="2026-01-01")


def distribution(*, data_access: str | None = "open",
                 licenses: list[Bag] | None = None,
                 fmt: list[str] | None = None,
                 title: str = "Primary distribution") -> Bag:
    """A distribution. ``data_access=None`` models the field being absent."""
    kw: dict = {"title": title, "license": licenses if licenses is not None else [licence()]}
    if data_access is not None:
        kw["data_access"] = data_access
    if fmt is not None:
        kw["format"] = fmt
    return Bag(**kw)


def dataset(*, title: str = "A dataset with a sufficiently long title",
            description: str | None = None,
            keyword: list[str] | None = None,
            distributions: list[Bag] | None = None,
            identifier: str = "https://doi.org/10.5281/zenodo.0000000",
            version: str | None = None,
            creators: list[Bag] | None = None,
            related: list[Bag] | None = None) -> Bag:
    """A dataset. ``creators`` and ``related`` are the v1.2 elements, absent by default."""
    kw: dict = {
        "title": title,
        "description": description if description is not None else "d" * 120,
        "keyword": keyword if keyword is not None else ["genomics"],
        "distribution": distributions if distributions is not None else [distribution()],
        "dataset_id": Bag(identifier=identifier, type="doi"),
    }
    if version is not None:
        kw["version"] = version
    if creators is not None:
        kw["creator"] = creators
    if related is not None:
        kw["related_identifier"] = related
    return Bag(**kw)


def orcid(identifier: str = "0000-0003-3067-4180") -> Bag:
    return Bag(identifier=identifier, type="pidscheme.orcid")


def affiliation(name: str = "Universidad de Alcalá",
                ror: str = "https://ror.org/04pmn0e78") -> Bag:
    """An affiliation as v1.2 defines it: a name and an organization identifier."""
    return Bag(name=name, affiliation_id=Bag(identifier=ror, type="ror"))


def creator(name: str = "Carberry, Josiah", *,
            orcid_id: str | None = "0000-0002-1825-0097",
            affiliations: list[Bag] | None = None) -> Bag:
    """A dataset creator. ``orcid_id=None`` gives one identified by a local id only."""
    kw: dict = {"name": name,
                "creator_id": (Bag(identifier=orcid_id, type="orcid") if orcid_id
                               else Bag(identifier="staff-0042", type="other"))}
    if affiliations is not None:
        kw["affiliation"] = affiliations
    return Bag(**kw)


def related(identifier: str = "https://doi.org/10.1093/gigascience/giad006",
            relation_type: str = "IsSupplementTo", type: str = "doi") -> Bag:
    """A related identifier with a DataCite relation type, as the standard has it."""
    return Bag(identifier=identifier, relation_type=relation_type, type=type)


def dmp(*, datasets: list[Bag] | None = None,
        contact: Bag | None = None,
        contributors: list[Bag] | None = None,
        funded: bool = True,
        dmp_identifier: str = "https://doi.org/10.5281/zenodo.1111111") -> Bag:
    project = [Bag(title="A project", funding=[Bag(grant_id=Bag(identifier="101003688"))])] \
        if funded else [Bag(title="A project")]
    return Bag(
        title="A machine-actionable data management plan",
        dmp_id=Bag(identifier=dmp_identifier, type="doi"),
        contact=contact if contact is not None else Bag(name="A Researcher", contact_id=orcid()),
        contributor=contributors or [],
        project=project,
        dataset=datasets if datasets is not None else [dataset()],
    )


@pytest.fixture
def good_dmp() -> Bag:
    """A plan that every default rule should pass."""
    return dmp()


# ---------------------------------------------------------------------------
# A transport that can be made to fail on demand
# ---------------------------------------------------------------------------

class FakeResponse:
    """Enough of ``requests.Response`` for the adapters: ``json`` and status."""

    def __init__(self, payload: dict | None = None, status: int = 200):
        self._payload = payload if payload is not None else {}
        self.status_code = status

    def json(self) -> dict:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            from requests.exceptions import HTTPError
            raise HTTPError(f"{self.status_code} Server Error", response=self)


class FakeSession:
    """A scripted stand-in for ``requests``, consumed one call at a time.

    Calls are scripted by position, since these tests are about the order of
    requests and a failure part-way through a plan. An unscripted call is an
    error, so a change in the request sequence fails here.
    """

    def __init__(self, *script):
        self.script = list(script)
        self.calls: list[Bag] = []   # writes, in order: what a deposit does
        self.reads: list[str] = []   # read-only lookups, kept out of the sequence
        #: Drafts read back before publishing, by the end of their URL. An
        #: exception stands for a read that fails, and a list for successive
        #: answers, the last one repeated.
        self.pages: dict[str, object] = {}

    def _next(self, method: str, url: str, **kw):
        self.calls.append(Bag(method=method, url=url, json=kw.get("json"),
                              params=kw.get("params"), data=kw.get("data"),
                              files=kw.get("files")))
        if not self.script:
            raise AssertionError(
                f"unscripted request: {method} {url} (call #{len(self.calls)})")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    #: Read-only lookups the adapters make before depositing. They are answered
    #: from here rather than from the script, because they are not part of the
    #: sequence a test is asserting about and scripting them would bury it.
    licences: list[dict] = [
        {"name": "CC0 1.0", "uri": "http://creativecommons.org/publicdomain/zero/1.0"},
        {"name": "CC BY 4.0", "uri": "http://creativecommons.org/licenses/by/4.0"},
    ]

    #: Zenodo's funder and award vocabularies as Zenodo answered for two plans of
    #: the replay: the EC grant under the plan's own number, the NIH project only
    #: by budget year.
    funders: dict[str, str] = {"10.13039/501100000780": "00k4n6c32",
                               "10.13039/100000002": "01cwqze88"}
    awards: set[str] = {"00k4n6c32::101003688",
                        "01cwqze88::5R01AI133749-02", "01cwqze88::5R01AI133749-05"}

    def get(self, url, **kw):
        self.reads.append(url)
        for suffix, page in self.pages.items():
            if url.endswith(suffix):
                if isinstance(page, list):
                    page = page.pop(0) if len(page) > 1 else page[0]
                if isinstance(page, Exception):
                    raise page
                return page
        if url.endswith("/api/licenses"):
            return FakeResponse({"data": self.licences})
        if url.endswith("/api/funders"):
            doi = kw["params"]["q"].split('"')[1]
            hits = [{"id": self.funders[doi]}] if doi in self.funders else []
            return FakeResponse({"hits": {"hits": hits}})
        if "/api/awards/" in url:
            award = unquote(url.rsplit("/api/awards/", 1)[1])
            return (FakeResponse({"id": award}) if award in self.awards else
                    FakeResponse({"status": 404, "message": "Not found."}, status=404))
        if url.endswith("/api/awards"):
            prefix = kw["params"]["q"].removeprefix("number:").rstrip("*").replace("\\", "")
            hits = [{"number": number, "funder": {"id": funder}}
                    for funder, number in (a.split("::", 1) for a in sorted(self.awards))
                    if number.startswith(prefix)]
            return FakeResponse({"hits": {"hits": hits}})
        raise AssertionError(f"unscripted GET {url}")

    def post(self, url, **kw):
        return self._next("POST", url, **kw)

    def put(self, url, **kw):
        return self._next("PUT", url, **kw)

    @property
    def sent(self) -> list[dict]:
        """The JSON bodies actually put on the wire, in order."""
        return [c.json for c in self.calls if c.json is not None]


def zenodo_draft(dep_id: int = 12345, doi: str = "10.5281/zenodo.12345"):
    """The three responses a successful ``_create_draft`` consumes."""
    return (
        FakeResponse({"id": dep_id}),                                    # create
        FakeResponse({"id": dep_id,
                      "metadata": {"prereserve_doi": {"doi": doi}}}),    # metadata
        FakeResponse({}),                                                # placeholder
    )
