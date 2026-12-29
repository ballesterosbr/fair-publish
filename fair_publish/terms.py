"""Terms from controlled vocabularies, recognized in a plan's keywords.

The standard has only ``dataset.keyword``, a list of strings, with no way to
mark one as a vocabulary term. Rules and adapters recognize terms here, so that
a keyword a rule accepts as a term is sent to the repository as one. A keyword
is a term when it is the URI of a concept under a prefix the vocabulary
publishes (``http://snomed.info/id/73211009``) or a code with the vocabulary's
prefix (``SNOMED:73211009``, ``MESH:D008659``). A bare number is not a term, or
'201912' would pass as a SNOMED CT concept.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Vocabulary:
    name: str
    #: Where the vocabulary is published, for a reader of the record.
    uri: str
    #: The URI of a concept, built from its code.
    concept_uri: str


SNOMED_CT = Vocabulary("SNOMED CT", "http://snomed.info/sct",
                       "http://snomed.info/id/{code}")
MESH = Vocabulary("MeSH", "https://id.nlm.nih.gov/mesh/",
                  "http://id.nlm.nih.gov/mesh/{code}")
OBO = Vocabulary("OBO Foundry", "http://purl.obolibrary.org/obo/",
                 "http://purl.obolibrary.org/obo/{code}")
EDAM = Vocabulary("EDAM", "http://edamontology.org",
                  "http://edamontology.org/{code}")

VOCABULARIES = (SNOMED_CT, MESH, OBO, EDAM)


@dataclass(frozen=True)
class Term:
    #: The keyword as the plan writes it.
    text: str
    vocabulary: Vocabulary
    #: The concept's code in the vocabulary, e.g. '73211009' or 'D008659'.
    code: str

    @property
    def uri(self) -> str:
        """The concept's URI, whatever form the plan wrote it in."""
        return self.vocabulary.concept_uri.format(code=self.code)


_SCTID = r"(\d{6,18})"
#: Descriptors (D), supplementary concepts (C) and qualifiers (Q), with six
#: digits or, for records created since 2018, nine.
_MESH_UI = r"([CDQcdq]\d{6}(?:\d{3})?)"

_FORMS: tuple[tuple[re.Pattern, Vocabulary], ...] = (
    (re.compile(rf"^https?://snomed\.info/id/{_SCTID}$"), SNOMED_CT),
    (re.compile(rf"^https?://purl\.bioontology\.org/ontology/SNOMEDCT/{_SCTID}$"), SNOMED_CT),
    (re.compile(rf"^(?:SNOMED(?:[ -]?CT)?|SCTID)\s*:\s*{_SCTID}$", re.IGNORECASE), SNOMED_CT),
    (re.compile(rf"^https?://id\.nlm\.nih\.gov/mesh/(?:\d{{4}}/)?{_MESH_UI}$"), MESH),
    (re.compile(rf"^https?://meshb\.nlm\.nih\.gov/record/ui\?ui={_MESH_UI}$"), MESH),
    (re.compile(rf"^https?://purl\.bioontology\.org/ontology/MESH/{_MESH_UI}$"), MESH),
    (re.compile(rf"^MeSH\s*:\s*{_MESH_UI}$", re.IGNORECASE), MESH),
    (re.compile(r"^https?://purl\.obolibrary\.org/obo/([A-Za-z][A-Za-z0-9]*_[A-Za-z0-9]+)$"), OBO),
    (re.compile(r"^https?://edamontology\.org/((?:data|format|operation|topic)_\d{4})$"), EDAM),
)


def term(keyword: object) -> Term | None:
    """The vocabulary term a keyword names, or None if it names none."""
    text = str(keyword or "").strip()
    for form, vocabulary in _FORMS:
        match = form.match(text)
        if match:
            code = match.group(1)
            return Term(text=text, vocabulary=vocabulary,
                        code=code.upper() if vocabulary is MESH else code)
    return None


def is_uri(keyword: object) -> bool:
    """Whether a keyword is a web address, a term of a known vocabulary or not."""
    return str(keyword or "").strip().startswith(("http://", "https://"))
