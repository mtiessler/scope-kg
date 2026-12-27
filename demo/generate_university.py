#!/usr/bin/env python3
"""Generate a small synthetic university in the raw input format of the pipeline.

Every person, publication, project, patent and unit is invented. Surnames are
assembled from syllables, DOIs use the 10.5555 test prefix and e-mail addresses
the reserved domain example.org. The generator reproduces the difficulties that
the person-resolution funnel has to solve: several source systems describe the
same person with different identifiers, missing ORCIDs, initials, swapped name
order and dropped middle names.

It writes the raw CSV files read by merging/ and a ground-truth file
(truth_persons.csv) that says which source records belong to the same person.

    python demo/generate_university.py --out demo/data/raw
"""
from __future__ import annotations

import argparse
import csv
import random
from pathlib import Path

SEED = 20261226
ROOT_AFFILIATION = "90000001"  # plays the role of the university's Scopus affiliation

FIRST = """Ada Alma Anselm Astrid Balint Bea Bruno Carla Cyril Dana Dorian Edda Elio Enya Fabio Femke
Gero Greta Hanno Hilda Ilja Ines Ivo Jana Joris Kaya Klaas Lea Lennart Livia Lorenz Maren Matteo Mira
Nadja Nils Noor Olga Oskar Petra Quirin Ragna Remo Rosa Sanna Selma Silas Tabea Theo Tilda Ulla Valentin
Vera Wanda Wim Yara Yves Zeno Zita""".split()
STEM = "Alder Bran Castel Dorn Eber Falken Grau Hollen Ister Jarn Kessel Linden Morven Norden Ostra Pellen Quarz Ravens Silber Tann Ulmen Varn Wester Yssel Zirben".split()
TAIL = "wick feld mere stad brook hain quist berg moor lund".split()

FACULTIES = {
    "Faculty of Informatics": {
        "institutes": ["Institute of Data Systems", "Institute of Logic and Knowledge", "Institute of Visual Computing"],
        "topics": ["machine learning", "deep learning", "knowledge graphs", "datalog", "formal verification", "computer vision",
                   "information retrieval", "entity resolution", "artificial intelligence", "human-computer interaction"],
    },
    "Faculty of Technical Chemistry": {
        "institutes": ["Institute of Applied Catalysis", "Institute of Polymer Materials", "Institute of Bioprocess Engineering"],
        "topics": ["catalysis", "photopolymerization", "3d printing", "mass spectrometry", "bioprocess engineering",
                   "polymer chemistry", "electrochemistry", "heat storage", "enzyme kinetics"],
    },
    "Faculty of Civil Engineering": {
        "institutes": ["Institute of Structural Mechanics", "Institute of Water Systems", "Institute of Building Physics"],
        "topics": ["finite element method", "concrete", "structural health monitoring", "flood risk", "building physics",
                   "erosion", "rivers", "timber construction"],
    },
    "Faculty of Physics": {
        "institutes": ["Institute of Solid State Theory", "Institute of Quantum Optics", "Institute of Surface Physics"],
        "topics": ["density functional theory", "scanning probe microscopy", "optical resonators", "superconductivity",
                   "quantum optics", "surface science", "electron microscopy", "magnetism"],
    },
}
SHARED_TOPICS = ["simulation", "optimization", "sustainability", "sensor networks", "enterprise resource planning"]
METHODS = ["A Comparative Study of", "Scalable Approaches to", "Uncertainty in", "A Benchmark for", "Open Problems in", "Robust Models of",
           "Experimental Evidence on", "An Efficient Framework for", "Reproducible Workflows for", "Long-Term Observations of", "Theory and Practice of"]
CONTEXTS = ["Industrial Settings", "Resource-Limited Environments", "Complex Systems", "Alpine Regions", "Public Infrastructure", "Laboratory Conditions",
            "Large Data Collections", "Interdisciplinary Teaching", "Safety-Critical Applications", "Small-Scale Production"]
PARTNERS = [("Northlake Institute of Technology", "swe", "Sweden"), ("Universidad de Valdoro", "esp", "Spain"), ("Portwell University", "gbr", "United Kingdom"),
            ("Technische Hochschule Rabenau", "deu", "Germany"), ("Istituto di Ricerca Monterivo", "ita", "Italy"), ("Lakeshore Polytechnic", "can", "Canada")]


def orcid(rng: random.Random) -> str:
    """A well-formed iD in the 0009-9 range with a valid checksum."""
    digits = "00099" + "".join(str(rng.randrange(10)) for _ in range(10))
    total = 0
    for d in digits:
        total = (total + int(d)) * 2
    check = (12 - total % 11) % 11
    s = digits + ("X" if check == 10 else str(check))
    return "-".join(s[i:i + 4] for i in range(0, 16, 4))


def write(path: Path, header: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=header, restval="")
        w.writeheader()
        w.writerows(rows)


PERSON = ("id tiss_id first_name last_name preceding_titles postpositioned_titles card_uri picture_uri emails "
          "phone_numbers addresses websites orcid scopus_id h_index").split()
UNIT = "id id_number name phone_numbers websites emails address type".split()


def generate(out: Path, people: int = 260, publications: int = 1100, projects: int = 220, patents: int = 40, seed: int = SEED) -> dict:
    rng = random.Random(seed)
    # --- units -----------------------------------------------------------
    units, unit_rels, institutes = [], [], []
    n = 7000
    for fac, spec in FACULTIES.items():
        n += 1; fid = str(n)
        units.append({"id": fid, "id_number": f"E{n}", "name": fac, "type": "faculty"})
        for inst in spec["institutes"]:
            n += 1; iid = str(n)
            units.append({"id": iid, "id_number": f"E{n}", "name": inst, "type": "institute"})
            unit_rels.append({"source_id": fid, "target_id": iid, "relationship_type": "RESEARCH"})
            institutes.append((iid, inst, fac))
            for k in (1, 2):
                n += 1; rid = str(n)
                units.append({"id": rid, "id_number": f"E{n}", "name": f"Research Unit {inst.removeprefix('Institute of ')} {k}", "type": "research unit"})
                unit_rels.append({"source_id": iid, "target_id": rid, "relationship_type": "BRANCH"})
    # --- affiliations ----------------------------------------------------
    affs = [{"id:ID": ROOT_AFFILIATION, "name": "Example University", "aliases": "EXU"}]
    aff_rels, aff_country = [], [{"start_id": ROOT_AFFILIATION, "end_id": "aut", "type": "LOCATED_IN"}]
    aff_of_unit = {}
    for i, u in enumerate(units):
        if u["type"] == "research unit":
            continue
        aid = str(90000100 + i)
        aff_of_unit[u["name"]] = aid
        affs.append({"id:ID": aid, "name": u["name"], "aliases": ""})
        aff_rels.append({"start_id": ROOT_AFFILIATION, "end_id": aid, "type": "PARENT_OF"})
    partner_ids = []
    for i, (name, code, _) in enumerate(PARTNERS):
        aid = str(90000900 + i); partner_ids.append(aid)
        affs.append({"id:ID": aid, "name": name, "aliases": ""})
        aff_country.append({"start_id": aid, "end_id": code, "type": "LOCATED_IN"})
    # --- people (the ground truth) ---------------------------------------
    names = [(f, s + t) for f in FIRST for s in STEM for t in TAIL]
    rng.shuffle(names)
    persons = []
    for i in range(people):
        first, last = names[i]
        internal = i < int(people * 0.7)
        iid, inst, fac = rng.choice(institutes)
        pool = FACULTIES[fac]["topics"]
        persons.append({
            "key": f"P{i:04d}", "first": first, "last": last, "middle": rng.choice("ABCDEFGHJKLM") if rng.random() < 0.25 else "",
            "orcid": orcid(rng) if rng.random() < 0.55 else "", "internal": internal, "inst": inst, "inst_id": iid, "fac": fac,
            "topics": rng.sample(pool, 3) + ([rng.choice(SHARED_TOPICS)] if rng.random() < 0.4 else []),
            "partner": rng.choice(partner_ids), "weight": rng.paretovariate(1.6),
            "tiss": str(500000 + i), "email": f"{first}.{last}@example.org".lower(),
        })
    internal = [p for p in persons if p["internal"]]
    external = [p for p in persons if not p["internal"]]
    # --- keywords --------------------------------------------------------
    topics = sorted({t for f in FACULTIES.values() for t in f["topics"]} | set(SHARED_TOPICS))
    kw_id = {t: t.title() for t in topics}  # keywords are identified by their title-cased term

    def team(lead: dict, size: int) -> list[dict]:
        same = [p for p in internal if p is not lead and set(p["topics"]) & set(lead["topics"])] or internal
        out_ = [lead]
        while len(out_) < size:
            c = rng.choice(external) if rng.random() < 0.3 else rng.choices(same, [p["weight"] for p in same])[0]
            if c not in out_:
                out_.append(c)
            elif len(same) < size:
                break
        return out_

    def title(topic: str) -> str:
        return f"{rng.choice(METHODS)} {topic.title()} in {rng.choice(CONTEXTS)}"

    # --- publications ----------------------------------------------------
    org_pubs, sch_pubs, rt_pubs, rt_auth, rt_kw, sch_auth = [], [], [], [], [], []
    weights = [p["weight"] for p in internal]
    pubs, sch_seen = [], set()
    for i in range(publications):
        lead = rng.choices(internal, weights)[0]
        topic = rng.choice(lead["topics"])
        authors = team(lead, rng.choice([1, 2, 2, 3, 3, 4, 5]))
        year = rng.randint(2018, 2025)
        doi, scopus = f"10.5555/exu.{year}.{i:05d}", f"2-s2.0-{99000000000 + i}"
        t = title(topic)
        kws = {topic} | ({rng.choice(lead["topics"])} if rng.random() < 0.5 else set())
        pubs.append({"lead": lead, "year": year, "topic": topic, "authors": authors})
        org_pubs.append({"id": scopus, "doi": doi, "year": year, "title": t, "person": ""})
        sch_pubs.append({"doi": doi, "pubid_scopus": scopus, "year": year, "title": t, "abstract": ""})
        for a in authors:
            sch_auth.append({"start_id": a["key"], "end_id": scopus, "type": "AUTHORED"}); sch_seen.add(a["key"])
        rt_pubs.append({"id": doi, "title": t, "reposiTUm_id": f"20.500.99999/{i}", "abstract": f"Synthetic abstract on {topic}."})
        for a in authors:
            if a["internal"]:
                rt_auth.append({"start_id": a["tiss"], "end_id": doi, "type": "AUTHORED", "file": "repositum"})
        for k in kws:
            rt_kw.append({"start_id": doi, "end_id": kw_id[k], "type": "HAS_KEYWORD", "file": "repositum"})
    # --- person records, one per source, with realistic variation --------
    truth, org_people, sch_people, rt_people, pp_people = [], [], [], [], []

    def record(p: dict, rid: str, source: str, **over) -> dict:
        truth.append({"source": source, "source_id": rid, "person": p["key"], "first_name": over.get("first_name", p["first"]), "last_name": over.get("last_name", p["last"])})
        return {"id": rid, "first_name": p["first"], "last_name": p["last"], **over}

    for p in internal:
        org_people.append(record(p, p["tiss"], "org_sch", tiss_id=p["tiss"], emails=p["email"], orcid=p["orcid"] if rng.random() < 0.9 else ""))
        rt_people.append(record(p, p["tiss"], "repositum", tiss_id=p["tiss"], emails=p["email"] if rng.random() < 0.6 else "", orcid=p["orcid"] if rng.random() < 0.8 else ""))
    for p in persons:
        if p["key"] not in sch_seen:
            continue
        r = rng.random()  # bibliographic exports are the messy source
        v = {"first_name": p["first"], "last_name": p["last"]}
        if r < 0.10:
            v["first_name"] = p["first"][0] + "."
        elif r < 0.18 and p["middle"]:
            v["first_name"] = f"{p['first']} {p['middle']}."
        elif r < 0.24:
            v = {"first_name": p["last"], "last_name": p["first"]}
        row = record(p, p["key"], "org_sch", scopus_id=str(57000000000 + int(p["key"][1:])), orcid=p["orcid"] if rng.random() < 0.7 else "", **v)
        truth[-1]["source_id"] = "sch_" + p["key"]
        sch_people.append(row)
    person_aff = []
    for p in persons:
        if p["key"] in sch_seen:
            for aid in ([aff_of_unit[p["inst"]], aff_of_unit[p["fac"]], ROOT_AFFILIATION] if p["internal"] else [p["partner"]]):
                person_aff.append({"start_id": p["key"], "end_id": aid, "type": "AFFILIATED_WITH"})
    # --- projects and patents --------------------------------------------
    prj, part, prj_kw, pats, inv = [], [], [], [], []
    pp_used: dict[str, dict] = {}

    def use(p: dict) -> str:
        pp_used[p["key"]] = p
        return p["tiss"]

    for i in range(projects):
        lead = rng.choices(internal, weights)[0]
        topic = rng.choice(lead["topics"])
        start = rng.randint(2018, 2024)
        pid = str(1700000 + i)
        t = f"Project {rng.choice(STEM).upper()}{i}: {topic.title()} in {rng.choice(CONTEXTS)}"
        prj.append({"id": pid, "title_original": t, "title_en": t, "project_volume": str(rng.randrange(50, 900) * 1000), "currency": "EUR",
                    "start_year": start, "end_year": start + rng.randint(1, 4), "file": "ProjektDB"})
        prj_kw.append({"start_id": pid, "end_id": topic.title(), "file": "ProjektDB", "type": "HAS_KEYWORD"})
        for a in team(lead, rng.choice([1, 2, 3])):
            if a["internal"]:
                part.append({"start_id": use(a), "end_id": pid, "file": "ProjektDB", "type": "PARTICIPATED_IN"})
    technical = [q for q in pubs if q["lead"]["fac"] != "Faculty of Civil Engineering"]
    for i in range(patents):
        q = rng.choice(technical)
        year = min(2025, q["year"] + rng.randint(0, 3))
        pid = f"US-{99000000 + i}-B2"
        pats.append({"id": pid, "application_nr": f"US-2099/{i:04d}", "family_id": str(6000 + i), "title": f"Device and Method for {q['topic'].title()}",
                     "year_application": year, "year_patented": min(2026, year + 2), "abstract": "", "fields_of_research": "", "file": "dimensions"})
        for a in [x for x in q["authors"] if x["internal"]][:2]:
            inv.append({"start_id": use(a), "end_id": pid, "file": "dimensions", "type": "INVENTED"})
    for p in pp_used.values():
        pp_people.append({**record(p, p["tiss"], "projects_patents", tiss_id=p["tiss"], emails=p["email"], orcid=p["orcid"] if rng.random() < 0.5 else ""),
                          "name": f"{p['first']} {p['last']}", "file": "projects"})
    # --- write -----------------------------------------------------------
    pp, rt, org, sch = out / "projects_patents", out / "repositum", out / "org_sch" / "org", out / "org_sch" / "sch"
    write(pp / "000_Keyword_nodes.csv", ["id", "file"], [{"id": t.title(), "file": "ProjektDB"} for t in topics])
    write(pp / "001_Patent_nodes.csv", "id application_nr family_id title year_patented year_application abstract fields_of_research file".split(), pats)
    write(pp / "002_Person_nodes.csv", PERSON[:4] + ["name"] + PERSON[4:] + ["file"], pp_people)
    write(pp / "003_Project_nodes.csv", ("id title_original title_en project_volume currency start_year end_year fields_of_research abstract_original abstract_en "
          "short_description funding_type_de funding_type_en funder_name_de funder_name_en file").split(), prj)
    rel4 = ["start_id", "end_id", "file", "type"]
    write(pp / "100_invented_relationships.csv", rel4, inv)
    write(pp / "101_participated_in_relationships.csv", rel4, part)
    write(pp / "102_project_has_keyword_relationships.csv", rel4, prj_kw)
    write(rt / "029_Person_nodes.csv", PERSON, rt_people)
    write(rt / "030_Keyword_nodes.csv", ["id", "keyword"], [{"id": kw_id[t], "keyword": kw_id[t]} for t in topics])
    write(rt / "031_Publication_nodes.csv", ["id", "title", "reposiTUm_id", "abstract"], rt_pubs)
    write(rt / "121_authored_relationships.csv", ["start_id", "end_id", "type", "file"], rt_auth)
    write(rt / "122_publication_has_keyword_relationships.csv", ["start_id", "end_id", "type", "file"], rt_kw)
    write(org / "Organization_nodes.csv", UNIT, units)
    write(org / "Organization_relationships.csv", ["source_id", "target_id", "relationship_type"], unit_rels)
    write(org / "Publication_nodes.csv", ["id", "doi", "year", "title", "person"], org_pubs)
    write(org / "Person_nodes.csv", PERSON, org_people)
    heads = [{"id": f"{u['id']}_HEAD", "function_group_tiss_id": "", "org_code": u["id_number"], "name": f"Head of {u['name']}"} for u in units if u["type"] != "research unit"]
    write(org / "Function_nodes.csv", ["id", "function_group_tiss_id", "org_code", "name"], heads)
    write(org / "Person_Function_relationships.csv", ["function_id", "person_id", "id", "name", "function_tiss_id"],
          [{"function_id": h["id"], "person_id": rng.choice(internal)["tiss"], "id": h["id"], "name": h["name"], "function_tiss_id": h["id"]} for h in heads])
    rel3 = ["start_id", "end_id", "type"]
    write(sch / "Affiliation_nodes.csv", ["id:ID", "name", "aliases"], affs)
    write(sch / "Country_nodes.csv", ["code:ID", "name"], [{"code:ID": "aut", "name": "Austria"}] + [{"code:ID": c, "name": nme} for _, c, nme in PARTNERS])
    write(sch / "Person_nodes.csv", PERSON, sch_people)
    write(sch / "Publication_nodes.csv", ["doi", "pubid_scopus", "year", "title", "abstract"], sch_pubs)
    write(sch / "Person_Publication_relationships.csv", rel3, sch_auth)
    write(sch / "Person_Affiliation_relationships.csv", rel3, person_aff)
    write(sch / "Affiliation_Affiliation_relationships.csv", rel3, aff_rels)
    write(sch / "Affiliation_Country_relationships.csv", rel3, aff_country)
    write(out.parent / "truth_persons.csv", ["source", "source_id", "person", "first_name", "last_name"], truth)
    return {"people": len(persons), "person_records": len(truth), "publications": len(rt_pubs), "projects": len(prj), "patents": len(pats), "units": len(units)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=Path(__file__).parent / "data" / "raw")
    ap.add_argument("--seed", type=int, default=SEED)
    args = ap.parse_args()
    print(generate(args.out, seed=args.seed))
