"""Whether the evidence a rule checks reaches the deposited record, per target.

A rule can pass on the plan and enforce nothing if the adapter never writes
that evidence to the record. Each element in VARIATIONS is changed on its own in
the good dataset of the full probe plan (probes.py), and the plan is reloaded.
A rule reads the element if its verdict changes, and a target writes it if the
metadata its adapter would send changes. ``findings`` reports a rule that reads
what its targets do not write, or write only under a condition checked at
deposit (``adapters.conditional_writes``), and a rule that reads a document
other than the plan, which no adapter deposits. ``undetermined`` lists the
record fields that no element of the plan changes, which an adapter has to
declare (``adapters.injected_writes``).

Like the probes, this is evidence and not proof: it sees only the reads that
the good dataset exercises.
"""

from __future__ import annotations

import contextlib
import copy
import io
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable

from . import probes
from .adapters import KNOWN_TARGETS, build_mapper, conditional_writes, record_fields


def _dataset(doc: dict) -> dict:
    return doc["dmp"]["dataset"][0]


def _distribution(doc: dict) -> dict:
    return _dataset(doc)["distribution"][0]


@dataclass(frozen=True)
class Variation:
    #: The element varied, as rules name the fields they read.
    element: str
    #: What the variation does, for a test or a reader.
    change: str
    apply: Callable[[dict], Any]


#: Elements a rule or an adapter reads, each varied on its own. An element has
#: two variations where one value does not move every rule that reads it (no
#: keywords, and one free-text keyword). Every variant conforms to the standard.
VARIATIONS: tuple[Variation, ...] = (
    Variation("dataset.title", "a four-letter title",
              lambda d: _dataset(d).update(title="Data")),
    Variation("dataset.description", "a one-word description",
              lambda d: _dataset(d).update(description="Data.")),
    Variation("dataset.keyword", "no keywords",
              lambda d: _dataset(d).pop("keyword")),
    Variation("dataset.keyword", "one free-text keyword",
              lambda d: _dataset(d).update(keyword=["data"])),
    Variation("dataset.dataset_id", "a local identifier",
              lambda d: _dataset(d).update(dataset_id={"identifier": "1", "type": "other"})),
    Variation("dataset.creator", "a creator without an ORCID",
              lambda d: _dataset(d).update(creator=[{
                  "name": "Carberry, Josiah",
                  "creator_id": {"identifier": "staff-0042", "type": "other"}}])),
    Variation("dataset.personal_data", "personal data: yes",
              lambda d: _dataset(d).update(personal_data="yes")),
    Variation("dataset.sensitive_data", "sensitive data: yes",
              lambda d: _dataset(d).update(sensitive_data="yes")),
    Variation("dataset.language", "another language",
              lambda d: _dataset(d).update(language="spa")),
    Variation("dataset.issued", "another issue date",
              lambda d: _dataset(d).update(issued="2020-06-30")),
    Variation("dataset.type", "another type",
              lambda d: _dataset(d).update(type="image")),
    Variation("dataset.metadata", "no metadata standard",
              lambda d: _dataset(d).pop("metadata")),
    Variation("dataset.related_identifier", "no related identifier",
              lambda d: _dataset(d).pop("related_identifier")),
    Variation("dataset.distribution", "no distribution",
              lambda d: _dataset(d).pop("distribution")),
    Variation("dataset.distribution[].data_access", "closed access",
              lambda d: _distribution(d).update(data_access="closed")),
    Variation("dataset.distribution[].license", "no licence",
              lambda d: _distribution(d).update(license=[])),
    Variation("dataset.distribution[].license", "a licence outside SPDX",
              lambda d: _distribution(d).update(license=[{
                  "license_ref": "https://example.org/our-licence",
                  "start_date": probes._DAY}])),
    Variation("dataset.distribution[].format", "a proprietary format",
              lambda d: _distribution(d).update(format=["xls"])),
    Variation("dmp.contact", "a contact identified only locally",
              lambda d: d["dmp"].update(contact={
                  "name": "Other, Person", "mbox": "other@example.org",
                  "contact_id": {"identifier": "staff-0007", "type": "other"}})),
    Variation("dmp.contributor", "no contributors",
              lambda d: d["dmp"].pop("contributor")),
    Variation("dmp.project[].funding", "no funding",
              lambda d: d["dmp"]["project"][0].pop("funding")),
    Variation("dmp.dmp_id", "another plan identifier",
              lambda d: d["dmp"].update(dmp_id={
                  "identifier": "https://doi.org/10.1234/other-plan", "type": "doi"})),
)


def base_document() -> dict:
    """The full probe plan with its good dataset alone."""
    doc = probes.documents()["full"]
    doc["dmp"]["dataset"] = [doc["dmp"]["dataset"][probes.DATASETS.index("good")]]
    return doc


def variant_document(variation: Variation) -> dict:
    doc = base_document()
    variation.apply(doc)
    return doc


def _load(doc: dict, source: str):
    from .validator import load_document  # the validator imports the policy loader
    dmp = load_document(doc, source=source)
    return dmp, dmp.dataset[0]


@lru_cache(maxsize=1)
def _loaded() -> tuple[tuple[Any, Any], tuple[tuple[Variation, Any, Any], ...]]:
    quiet = io.StringIO()
    with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
        base = _load(base_document(), "delivery base plan")
        variants = tuple((v, *_load(variant_document(v), f"variant: {v.change}"))
                         for v in VARIATIONS)
    return base, variants


def reads(rule: Any) -> set[str]:
    """The elements whose variation changes the rule's verdict."""
    (dmp, dataset), variants = _loaded()
    try:
        before = rule(dmp, dataset).passed
    except Exception:  # reported by the probes
        return set()
    found: set[str] = set()
    for variation, v_dmp, v_dataset in variants:
        try:
            if rule(v_dmp, v_dataset).passed != before:
                found.add(variation.element)
        except Exception:
            continue
    return found


@lru_cache(maxsize=None)
def writes(target: str) -> frozenset[str]:
    """The elements whose variation changes what the target's adapter sends."""
    mapper = build_mapper(target)
    (dmp, dataset), variants = _loaded()
    quiet = io.StringIO()
    with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
        before = mapper(dmp, dataset)
        return frozenset(v.element for v, v_dmp, v_dataset in variants
                         if mapper(v_dmp, v_dataset) != before)


@lru_cache(maxsize=None)
def undetermined(target: str) -> frozenset[str]:
    """The fields of the target's record that no element of the plan changes."""
    mapper = build_mapper(target)
    (dmp, dataset), variants = _loaded()
    quiet = io.StringIO()
    with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
        before = record_fields(target, mapper(dmp, dataset))
        after = [record_fields(target, mapper(v_dmp, v_dataset))
                 for _, v_dmp, v_dataset in variants]
    return frozenset(name for name, value in before.items()
                     if all(fields.get(name) == value for fields in after))


def findings(rule: Any, targets: list[str]) -> list[str]:
    """What the rule checks that the chosen targets do not write, as sentences."""
    name = f"rule '{getattr(rule, 'name', type(rule).__name__)}'"
    documents = tuple(getattr(rule, "reads", ()) or ())
    if documents:
        return [f"{name} reads {', '.join(repr(d) for d in documents)}, a document "
                f"besides the plan, and no adapter deposits it: the rule can pass "
                f"while what it checked never reaches the deposited record."]
    read = reads(rule)
    chosen = [t for t in (x.strip().lower() for x in targets) if t in KNOWN_TARGETS]
    out: list[str] = []
    for element in sorted(read):
        for target in chosen:
            condition = conditional_writes(target).get(element)
            if condition and element in writes(target):
                out.append(f"{name} reads {element}, which the {target} adapter "
                           f"writes {condition}.")
        missing = [t for t in chosen if element not in writes(t)]
        if not missing:
            continue
        elsewhere = [t for t in KNOWN_TARGETS if t not in missing and element in writes(t)]
        which = (f"the {missing[0]} adapter does" if len(missing) == 1 else
                 f"the {' and '.join(missing)} adapters do")
        out.append(f"{name} reads {element}, which {which} not write to the record: "
                   f"the rule can pass while the evidence never reaches the deposited "
                   f"record. "
                   + (f"The {' and '.join(elsewhere)} adapter writes it."
                      if elsewhere else "No adapter writes it."))
    return out
