"""
Vocabulary terms in keywords, recognized once (terms.py) for the rule and the
adapters. The last test checks that the rule passes on a keyword exactly when
both adapters send it as a term.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from fair_publish import terms
from fair_publish.adapters.dataverse import _dataset_to_dataverse_metadata
from fair_publish.adapters.zenodo import _dataset_to_zenodo_metadata

from conftest import dataset, dmp

RULES = Path("example/biomedical_rules.py")


@pytest.fixture(scope="module")
def snomed_rule():
    spec = importlib.util.spec_from_file_location("biomedical_rules_terms", RULES)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.SnomedCtKeyword()


@pytest.mark.parametrize("keyword, vocabulary, uri", [
    ("http://snomed.info/id/73211009", terms.SNOMED_CT, "http://snomed.info/id/73211009"),
    ("https://snomed.info/id/73211009", terms.SNOMED_CT, "http://snomed.info/id/73211009"),
    ("http://purl.bioontology.org/ontology/SNOMEDCT/73211009", terms.SNOMED_CT,
     "http://snomed.info/id/73211009"),
    ("SNOMED:75934005", terms.SNOMED_CT, "http://snomed.info/id/75934005"),
    ("SNOMED CT: 75934005", terms.SNOMED_CT, "http://snomed.info/id/75934005"),
    ("sctid:75934005", terms.SNOMED_CT, "http://snomed.info/id/75934005"),
    ("MESH:D008659", terms.MESH, "http://id.nlm.nih.gov/mesh/D008659"),
    ("mesh:d008659", terms.MESH, "http://id.nlm.nih.gov/mesh/D008659"),
    ("http://id.nlm.nih.gov/mesh/2024/D000086382", terms.MESH,
     "http://id.nlm.nih.gov/mesh/D000086382"),
    ("https://meshb.nlm.nih.gov/record/ui?ui=D008659", terms.MESH,
     "http://id.nlm.nih.gov/mesh/D008659"),
    ("http://purl.obolibrary.org/obo/HP_0001250", terms.OBO,
     "http://purl.obolibrary.org/obo/HP_0001250"),
    ("http://edamontology.org/topic_3172", terms.EDAM,
     "http://edamontology.org/topic_3172"),
])
def test_a_term_is_recognised_in_each_form_plans_write_it(keyword, vocabulary, uri):
    found = terms.term(keyword)
    assert found is not None and found.vocabulary is vocabulary
    assert found.uri == uri, "whatever the form, the record gets the concept's URI"
    assert found.text == keyword.strip(), "and the plan's own text as the term"


@pytest.mark.parametrize("keyword", [
    "73211009",                 # a bare number: a year, a grant, a sample size
    "cohort 201912",
    "metabolomics",
    "MESH:12345",               # not a MeSH unique identifier
    "SNOMED:diabetes",
    "https://example.org/topics/metabolism",
    "",
])
def test_anything_else_is_not_a_term(keyword):
    assert terms.term(keyword) is None


def test_the_rule_accepts_snomed_and_mesh_terms_only(snomed_rule):
    def verdict(*keywords):
        return snomed_rule(dmp(), dataset(keyword=list(keywords))).passed
    assert verdict("metabolomics", "SNOMED:75934005")
    assert verdict("http://id.nlm.nih.gov/mesh/D008659")
    assert not verdict("73211009"), "a bare number is no longer taken for a concept"
    assert not verdict("http://purl.obolibrary.org/obo/HP_0001250"), "a term, not SNOMED CT or MeSH"
    assert not verdict("metabolomics")
    assert not verdict()


def test_an_address_that_is_no_known_term_still_reaches_zenodo_as_a_subject():
    meta = _dataset_to_zenodo_metadata(
        dmp(), dataset(keyword=["https://example.org/topics/metabolism"]), "v1.0.0")
    assert meta["subjects"] == [{"term": "https://example.org/topics/metabolism",
                                 "identifier": "https://example.org/topics/metabolism",
                                 "scheme": "url"}]


def _zenodo_terms(keyword: str) -> list[dict]:
    meta = _dataset_to_zenodo_metadata(dmp(), dataset(keyword=[keyword]), "v1.0.0")
    return [s for s in meta.get("subjects", []) if s["scheme"] in ("snomed-ct", "mesh")]


def _dataverse_vocabulary(keyword: str) -> str | None:
    meta = _dataset_to_dataverse_metadata(dmp(), dataset(keyword=[keyword]), "v1.0.0")
    fields = meta["datasetVersion"]["metadataBlocks"]["citation"]["fields"]
    entry = next(f for f in fields if f["typeName"] == "keyword")["value"][0]
    return entry.get("keywordVocabulary", {}).get("value")


@pytest.mark.parametrize("keyword", [
    "SNOMED:75934005", "MESH:D008659", "http://snomed.info/id/73211009",
    "https://meshb.nlm.nih.gov/record/ui?ui=D008659",
    "73211009", "metabolomics", "http://purl.obolibrary.org/obo/HP_0001250",
])
def test_the_rule_passes_exactly_when_both_records_receive_the_term(snomed_rule, keyword):
    """No rule/adapter mismatch, checked keyword by keyword."""
    passes = snomed_rule(dmp(), dataset(keyword=[keyword])).passed
    assert passes == bool(_zenodo_terms(keyword))
    assert passes == (_dataverse_vocabulary(keyword) in ("SNOMED CT", "MeSH"))
