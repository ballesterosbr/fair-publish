"""
Reconstruct one maDMP per project, from sources independent of the deposits.

A plan derived from the records it is then used to judge would measure nothing,
so every plan-level value comes from a source that predates the deposits:

  project title, dates, grant   funder record (CORDIS/OpenAIRE, NIH RePORTER,
                                data.snf.ch)
  contact name                  the PI the funder record names
  contact mailbox               a reserved example.org address, since the plans
                                are published; no rule reads it
  contact ORCID                 ORCID registry, confirmed against a second
                                source (publications or employer)
  dataset creator               the PI, with the contact's name and ORCID
  creator affiliation           the funder record's organization, with its ROR
                                identifier, checked against the city
  dataset title, identifier     the release manifest (data/release_manifest.json),
                                the Zenodo datasets under the project's grant:
                                identity, not quality metadata
  dataset description, keyword  written from the funder record, not taken from
                                Zenodo
  license, data access          the project's declared intent

The deposits were consulted once, to learn whom to look up: the NIH PI could not
be told apart by name in the ORCID registry, and the candidate ORCID was
confirmed by its employment record (Texas Biomedical Research Institute, as in
RePORTER).

The manifest is a snapshot of Zenodo from before 3 August 2026. --compare-zenodo
asks Zenodo's public API, without a token, which datasets the same query returns
today and prints the differences, without changing any plan.

Usage:  uv run --project .. python build_plans.py [--out DIR]
        uv run --project .. python build_plans.py --compare-zenodo
Output: plans/<code>.json, one RDA maDMP document per project. It conforms to
        v1.1, v1.2 and v1.3; the creator of each dataset is a v1.2 element,
        which v1.1 reads as an extension.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.parse
import urllib.request
from collections import OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "plans"
MANIFEST = HERE / "data" / "release_manifest.json"

# Each entry is sourced. `source` is the URL a reviewer opens to check the row.
PROJECTS: dict[str, dict] = {
    "101003688": {
        "acronym": "EpiPose",
        "title": ("Epidemic intelligence to minimize 2019-nCoV's public health, "
                  "economic and social impact in Europe"),
        "start": "2020-03-13",
        "end": "2023-04-12",
        "funder_name": "European Commission",
        "funder_id": "10.13039/501100000780",
        "source": "https://cordis.europa.eu/projects/101003688",
        "organisation": {"name": "Hasselt University", "ror": "https://ror.org/04nbhqj75",
                         "evidence": "CORDIS lists Universiteit Hasselt as coordinator"},
        "contact": {"name": "Hens, Niel", "orcid": "0000-0003-1881-0637",
                    "orcid_evidence": "ORCID works include SOCRATES-CoMix and "
                                      "Belgian COVID-19 metapopulation modelling"},
        # From the OpenAIRE project summary: social contact data collection and
        # sharing across a 6-partner, 5-country consortium.
        "scope": ("Social contact and behavioural survey data collected across the "
                  "EpiPose consortium to parameterise transmission models for "
                  "SARS-CoV-2 in Europe."),
        "vocabulary": ["social contact data", "COVID-19", "contact matrix",
                       "epidemic modelling", "behavioural survey"],
        # H2020 open-data pilot: open by default, CC BY.
        "licence": "https://creativecommons.org/licenses/by/4.0/",
        "access": "open",
        "personal_data": "yes",     # human participants in contact surveys
        "sensitive_data": "no",
        "ethics": "yes",
    },
    "5R01AI133749": {
        "acronym": None,  # none official (decision 6.1)
        "title": "Genetic analysis of cercarial release in schistosomes",
        "start": "2017-07-03",
        "end": "2022-06-30",
        "funder_name": "National Institutes of Health",
        "funder_id": "10.13039/100000002",
        "source": "https://reporter.nih.gov/project-details/5R01AI133749-02",
        "organisation": {"name": "Texas Biomedical Research Institute",
                         "ror": "https://ror.org/00wbskb04",
                         "evidence": "RePORTER organisation, San Antonio; ROR's own "
                                     "matcher picks a namesake in Rockville"},
        "contact": {"name": "Anderson, Timothy J.C.", "orcid": "0000-0002-0191-0204",
                    "orcid_evidence": "ORCID employment record gives Texas "
                                      "Biomedical Research Institute, matching the "
                                      "PI organisation in NIH RePORTER"},
        "scope": ("Laboratory genetic cross data from Schistosoma mansoni, measuring "
                  "the timing of cercarial shedding from Biomphalaria snail hosts and "
                  "associated transmission and virulence traits."),
        "vocabulary": ["Schistosoma mansoni", "cercarial shedding", "genetic cross",
                       "snail host", "virulence-transmission trade-off"],
        "licence": "https://creativecommons.org/licenses/by/4.0/",
        "access": "open",
        "personal_data": "no",
        "sensitive_data": "no",
        "ethics": "yes",            # vertebrate animal work
    },
    "320030_149586": {
        "acronym": None,  # none official (decision 6.1)
        "title": "Distributed fear learning systems in the human brain",
        "start": "2014-09-01",
        "end": "2017-10-31",
        "funder_name": "Swiss National Science Foundation",
        "funder_id": "10.13039/501100001711",
        "source": "https://data.snf.ch/grants/grant/149586",
        "organisation": {"name": "University of Zurich", "ror": "https://ror.org/02crff812",
                         "evidence": "data.snf.ch research institution Universität "
                                     "Zürich; institute Psychiatrische "
                                     "Universitätsklinik Zürich"},
        "contact": {"name": "Bach, Dominik R.", "orcid": "0000-0003-3717-2036",
                    "orcid_evidence": "ORCID works include several human "
                                      "fear-conditioning measurement papers"},
        "scope": ("Psychophysiological recordings from human fear-conditioning "
                  "experiments, acquired to develop and validate measurement models "
                  "for the PsPM toolbox."),
        "vocabulary": ["fear conditioning", "skin conductance response",
                       "electrocardiography", "psychophysiology", "startle eyeblink"],
        "licence": "https://creativecommons.org/licenses/by/4.0/",
        "access": "open",
        "personal_data": "yes",
        "sensitive_data": "no",
        "ethics": "yes",
    },
}


def release_manifest(code: str) -> list[dict]:
    """Which datasets this release deposits: identity only, no quality metadata.

    Title and identifier are what a release manifest legitimately carries. The
    descriptive fields the policy will judge are authored from the funder record
    instead, which is what keeps the exercise from grading its own answer.
    """
    projects = json.loads(MANIFEST.read_text())["projects"]
    return sorted(projects[code], key=lambda d: d["title"])


def zenodo_datasets(code: str) -> dict[str, str]:
    """The manifest's query, asked of Zenodo's public API today: DOI -> title.

    Records of resource type dataset whose grant number is `code`, ignoring a
    budget-year suffix, latest version of each (the API's default).
    """
    found: dict[str, str] = {}
    page, seen = 1, 0
    while True:
        query = urllib.parse.urlencode({
            "q": f'metadata.funding.award.number:"{code}"', "size": 25, "page": page})
        request = urllib.request.Request(f"https://zenodo.org/api/records?{query}",
                                         headers={"User-Agent": "fair-publish-evaluation"})
        with urllib.request.urlopen(request, timeout=60) as response:
            hits = json.load(response)["hits"]
        for record in hits["hits"]:
            meta = record.get("metadata") or {}
            numbers = {str(g.get("code", "")).split("-")[0].strip()
                       for g in meta.get("grants") or []}
            if (meta.get("resource_type") or {}).get("type") == "dataset" and code in numbers:
                found[f"https://doi.org/10.5281/zenodo.{record['id']}"] = \
                    str(meta.get("title") or "").strip()
        seen += len(hits["hits"])
        if seen >= hits["total"] or not hits["hits"]:
            return found
        page += 1
        time.sleep(1)


def compare_zenodo() -> None:
    for code in PROJECTS:
        kept = {d["doi"]: d["title"] for d in release_manifest(code)}
        today = zenodo_datasets(code)
        print(f"{code}: {len(kept)} datasets in the manifest, {len(today)} on Zenodo today")
        for doi in sorted(today.keys() - kept.keys()):
            print(f"  + {doi}  {today[doi][:70]}")
        for doi in sorted(kept.keys() - today.keys()):
            print(f"  - {doi}  {kept[doi][:70]}")
    print("\n+ Zenodo returns it and the manifest does not (deposited since, or a newer "
          "version)\n- the manifest has it and Zenodo no longer returns it as the latest "
          "version")


def label(code: str, spec: dict) -> str:
    """How the plan names its project: funder and grant number, and the
    acronym only where the project has an official one."""
    grant = f"{spec['funder_name']} {code}"
    return f"{spec['acronym']} ({grant})" if spec["acronym"] else grant


def build(code: str, spec: dict) -> dict:
    manifest = release_manifest(code)
    creator = OrderedDict([
        ("name", spec["contact"]["name"]),
        ("creator_id", {"identifier": spec["contact"]["orcid"], "type": "orcid"}),
        ("affiliation", [OrderedDict([
            ("name", spec["organisation"]["name"]),
            ("affiliation_id", {"identifier": spec["organisation"]["ror"], "type": "ror"}),
        ])]),
    ])
    datasets = []
    for item in manifest:
        datasets.append(OrderedDict([
            ("title", item["title"]),
            ("dataset_id", {"identifier": item["doi"], "type": "doi"}),
            # Authored from the project scope. Deliberately the same stem across a
            # project's datasets: a plan describes a program of work, and the
            # per-dataset detail is exactly what a plan does not have in advance.
            ("description", f"{spec['scope']} This dataset is part of the release "
                            f"deposited under {label(code, spec)}."),
            ("creator", [creator]),
            ("keyword", list(spec["vocabulary"])),
            ("personal_data", spec["personal_data"]),
            ("sensitive_data", spec["sensitive_data"]),
            ("distribution", [OrderedDict([
                ("title", "Repository distribution"),
                ("data_access", spec["access"]),
                ("license", [{"license_ref": spec["licence"],
                              "start_date": spec["start"]}]),
            ])]),
        ]))

    return {"dmp": OrderedDict([
        ("title", f"Data management plan (reconstructed) — {label(code, spec)}"),
        ("description", f"Reconstructed from {spec['source']} for the purpose of "
                        f"exercising a policy-enforced deposit pipeline. Plan-level "
                        f"values are sourced from the funder record; see "
                        f"build_plans.py for field-by-field provenance."),
        ("language", "eng"),
        ("created", f"{spec['start']}T00:00:00Z"),
        ("modified", f"{spec['end']}T00:00:00Z"),
        ("ethical_issues_exist", spec["ethics"]),
        # Where the plan is published: this file, in the evaluation folder of the
        # tool's repository, at the release the paper cites. A policy with
        # link_to_plan writes it into the record as a related identifier.
        ("dmp_id", {"identifier": f"https://github.com/ballesterosbr/fair-publish/"
                                  f"blob/v0.1.0/evaluation/plans/{code}.json",
                    "type": "url"}),
        ("contact", OrderedDict([
            ("name", spec["contact"]["name"]),
            ("mbox", f"pi-{code.lower()}@example.org"),
            ("contact_id", {"identifier": spec["contact"]["orcid"], "type": "orcid"}),
        ])),
        ("project", [OrderedDict([
            ("title", spec["title"]),
            ("start", spec["start"]),
            ("end", spec["end"]),
            ("funding", [OrderedDict([
                ("funder_id", {"identifier": spec["funder_id"], "type": "fundref"}),
                ("grant_id", {"identifier": code, "type": "other"}),
                ("funding_status", "granted"),
            ])]),
        ])]),
        ("dataset", datasets),
    ])}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=OUT, help="where to write the plans")
    ap.add_argument("--compare-zenodo", action="store_true",
                    help="compare the manifest with what Zenodo returns today, "
                         "and write nothing")
    args = ap.parse_args()
    if args.compare_zenodo:
        compare_zenodo()
        return

    out = args.out
    out.mkdir(exist_ok=True)
    for code, spec in PROJECTS.items():
        doc = build(code, spec)
        path = out / f"{code}.json"
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False))
        n = len(doc["dmp"]["dataset"])
        print(f"  {path.name:24} {n:>3} datasets   contact {spec['contact']['name']} "
              f"({spec['contact']['orcid']})")
    print(f"\nWritten to {out}")


if __name__ == "__main__":
    main()
