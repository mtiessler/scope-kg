"""
Synergy: Papers + Faculty Topic Overlaps

Evaluates the Neo4j knowledge graph to:
1. map publications to TU Wien faculties via Faculty -> Institute hierarchy,
2. detect cross-faculty topic overlaps using graph-native Keyword nodes, and
3. visualize publication/topic space plus faculty-overlap matrices with Matplotlib.

Outputs:
- artefacts/synergy_papers_matplotlib.png
- artefacts/publication_topic_landscape.png
- artefacts/synergy_faculty_overlap_matrix.png
- artefacts/synergy_faculty_topic_heatmap.png
- artefacts/topic_institute_synergy_map.png
- artefacts/synergy_faculty_overlaps.csv
- artefacts/synergy_faculty_mapping_summary.json
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
import warnings
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd
import networkx as nx
from neo4j import GraphDatabase
from scipy.spatial import ConvexHull, QhullError
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.manifold import MDS

ARTEFACTS_DIR = Path(__file__).resolve().parent.parent / "artefacts"
ARTEFACTS_DIR.mkdir(parents=True, exist_ok=True)
MPLCONFIGDIR = ARTEFACTS_DIR / ".mplconfig"
MPLCONFIGDIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", str(MPLCONFIGDIR))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Polygon
warnings.filterwarnings("ignore")

NEO4J_URI = "bolt://localhost:7687"
NEO4J_USER = "neo4j"
NEO4J_PASSWORD = "12345678"
MAX_TF_IDF_FEATURES = 3500
TOPIC_COLOR_LIMIT = 12

FACULTY_COLORS = {
    "Faculty of Electrical Engineering and Information Technology": "#1ABC9C",
    "Faculty of Mechanical and Industrial Engineering": "#34495E",
    "Faculty of Architecture and Planning": "#E67E22",
    "Faculty of Civil and Environmental Engineering": "#2ECC71",
    "Faculty of Informatics": "#E74C3C",
    "Faculty of Technical Chemistry": "#3498DB",
    "Faculty of Physics": "#F39C12",
    "Faculty of Mathematics and Geoinformation": "#9B59B6",
}

TOPIC_COLORS = [
    "#FF6B6B", "#4ECDC4", "#45B7D1", "#FFA07A", "#FFD93D", "#A8E6CF",
    "#FFB3BA", "#FFDAB9", "#B5EAD7", "#8ECAE6", "#52B788", "#D62828",
]

GENERIC_TOPIC_KEYWORDS = {
    "article", "controlled study", "human", "humans", "nonhuman", "animal", "animals",
    "female", "male", "adult", "adults", "priority journal", "unclassified drug",
    "procedures", "procedure", "metabolism", "chemistry", "general chemistry",
    "general materials science", "general physics and astronomy", "general physics",
    "property", "properties", "temperature", "performance", "review", "review article",
    "economics", "mathematics", "physics", "biochemistry", "genetics", "simulation",
    "oxygen", "carbon", "hydrogen", "silicon", "ions", "single crystals",
    "crystal structure", "scanning electron microscopy",
    "high resolution transmission electron microscopy", "numerical methods",
    "finite element method", "kinetics", "mass spectrometry", "austria", "energy",
    "multidisciplinary", "quality control", "mechanical engineering",
    "general medicine", "chemistry miscellaneous", "physics and astronomy miscellaneous",
    "calculations", "industry",
}

GENERIC_AFFILIATIONS = {"tu wien", "vienna university of technology", "technische universitat wien"}


def connect_neo4j():
    return GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))


def strip_accents(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def normalize_org_name(text: str) -> str:
    text = strip_accents((text or "").lower())
    replacements = {
        "tuwien": "tu wien",
        "vienna university of technology": "tu wien",
        "technische universitat wien": "tu wien",
        "department of": "institute of",
        "departement of": "institute of",
        "institut fur": "institute of ",
        "institut fuer": "institute of ",
        "institut": "institute",
        "zentrum": "center",
    }
    for source, target in replacements.items():
        text = text.replace(source, target)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = re.sub(r"\b(of|for|and|the|der|fur)\b", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def institute_variants(name: str) -> set[str]:
    base = normalize_org_name(name)
    variants = {base}
    if base.startswith("institute for "):
        variants.add(base.replace("institute for ", "institute ", 1))
        variants.add(base.replace("institute for ", "institute of ", 1))
    if base.startswith("institute of "):
        variants.add(base.replace("institute of ", "institute ", 1))
        variants.add(base.replace("institute of ", "institute for ", 1))
    if " and " in base:
        variants.add(base.replace(" and ", " "))
    return {v.strip() for v in variants if v.strip()}


def normalize_keyword(text: str) -> str:
    text = strip_accents((text or "").lower()).strip()
    text = text.replace("machine-learning", "machine learning")
    text = text.replace("thin-films", "thin films")
    text = text.replace("x-ray", "x ray")
    text = re.sub(r"[^a-z0-9+/# -]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -")
    return text


def keyword_is_informative(keyword: str, keyword_pub_count: int, mapped_publication_count: int) -> bool:
    if not keyword:
        return False
    if keyword in GENERIC_TOPIC_KEYWORDS:
        return False
    if keyword.endswith(" miscellaneous") or keyword.startswith("general "):
        return False
    if len(keyword) < 4 or keyword.isdigit():
        return False
    if keyword_pub_count < 5:
        return False
    if mapped_publication_count and keyword_pub_count > mapped_publication_count * 0.20:
        return False
    if len(keyword.split()) == 1 and len(keyword) < 6:
        return False
    return True


def prettify_keyword(keyword: str) -> str:
    if not keyword:
        return "Other"
    return " ".join(part.upper() if part in {"ai", "nlp", "iot"} else part.capitalize() for part in keyword.split())


def create_faculty_boundary_patch(points: np.ndarray, padding: float = 0.05):
    points = np.unique(np.asarray(points, dtype=float), axis=0)
    if len(points) < 2:
        return None, None

    if len(points) >= 10:
        robust_center = np.median(points, axis=0)
        distances = np.linalg.norm(points - robust_center, axis=1)
        distance_threshold = np.quantile(distances, 0.85)
        core_points = points[distances <= distance_threshold]
        if len(core_points) >= max(6, int(len(points) * 0.50)):
            points = core_points

    spread = np.ptp(points, axis=0)
    dynamic_padding = max(float(spread.max()) * 0.12, padding)

    if len(points) == 2:
        center = points.mean(axis=0)
        radius = np.linalg.norm(points[1] - points[0]) / 2 + dynamic_padding
        return Circle(tuple(center), radius), (center[0], center[1] + radius)

    try:
        hull = ConvexHull(points)
        hull_points = points[hull.vertices]
    except QhullError:
        min_x, min_y = points.min(axis=0)
        max_x, max_y = points.max(axis=0)
        hull_points = np.array([
            [min_x, min_y],
            [max_x, min_y],
            [max_x, max_y],
            [min_x, max_y],
        ])

    center = hull_points.mean(axis=0)
    padded_points = []
    for point in hull_points:
        direction = point - center
        norm = np.linalg.norm(direction)
        if norm < 1e-8:
            padded_points.append(point)
        else:
            padded_points.append(point + (direction / norm) * dynamic_padding)

    padded_points = np.asarray(padded_points)
    label_anchor = padded_points[np.argmax(padded_points[:, 1])]
    return Polygon(padded_points, closed=True, fill=False, joinstyle="round"), tuple(label_anchor)


def fetch_graph_data(driver) -> Tuple[pd.DataFrame, pd.DataFrame]:
    with driver.session() as session:
        faculty_records = session.run(
            """
            MATCH (f:Faculty)-[:RESEARCH]->(i:Institute)
            RETURN f.id AS faculty_id,
                   f.name AS faculty,
                   i.id AS institute_id,
                   i.name AS institute
            ORDER BY faculty, institute
            """
        ).data()

        publication_records = session.run(
            """
            MATCH (pub:Publication)<-[:AUTHORED]-(:Person)-[:AFFILIATED_WITH]->(aff:Affiliation)
            OPTIONAL MATCH (pub)-[:PUBLICATION_HAS_KEYWORD]->(k:Keyword)
            RETURN pub.id AS pub_id,
                   coalesce(pub.title, '') AS title,
                   coalesce(pub.abstract, '') AS abstract,
                   pub.year AS year,
                   collect(DISTINCT aff.name) AS affiliations,
                   collect(DISTINCT k.keyword) AS keywords
            """
        ).data()

    return pd.DataFrame(faculty_records), pd.DataFrame(publication_records)


class InstituteMatcher:
    def __init__(self, faculty_df: pd.DataFrame):
        self.records: List[Dict] = []
        self.variant_index: Dict[str, List[Dict]] = defaultdict(list)
        self.cache: Dict[str, Optional[Dict]] = {}

        for row in faculty_df.to_dict("records"):
            variants = institute_variants(row["institute"])
            tokens = {token for variant in variants for token in variant.split() if token}
            record = {
                **row,
                "variants": variants,
                "tokens": tokens,
                "primary_variant": max(variants, key=len),
            }
            self.records.append(record)
            for variant in variants:
                self.variant_index[variant].append(record)

        self.records.sort(key=lambda item: len(item["primary_variant"]), reverse=True)

    def match(self, affiliation: str) -> Optional[Dict]:
        if affiliation in self.cache:
            return self.cache[affiliation]

        normalized_affiliation = normalize_org_name(affiliation)
        if not normalized_affiliation or normalized_affiliation in GENERIC_AFFILIATIONS:
            self.cache[affiliation] = None
            return None

        aff_tokens = set(normalized_affiliation.split())
        mentions_tu_wien = "tu wien" in strip_accents((affiliation or "").lower()) or "vienna university of technology" in strip_accents((affiliation or "").lower())

        candidates: List[Tuple[int, Dict, str]] = []
        for record in self.variant_index.get(normalized_affiliation, []):
            candidates.append((1200 + len(normalized_affiliation), record, "exact"))

        if not candidates:
            for record in self.records:
                overlap = aff_tokens & record["tokens"]
                if len(overlap) < 2:
                    continue

                variant_lengths = [len(v) for v in record["variants"] if v in normalized_affiliation or normalized_affiliation in v]
                contains_variant = bool(variant_lengths)
                inst_token_coverage = len(overlap) / max(len(record["tokens"]), 1)
                aff_token_coverage = len(overlap) / max(len(aff_tokens), 1)

                score = 0
                method = None
                if contains_variant and mentions_tu_wien:
                    score = 1000 + max(variant_lengths)
                    method = "tu_fuzzy"
                elif contains_variant and inst_token_coverage >= 0.75:
                    score = 900 + max(variant_lengths)
                    method = "strong_fuzzy"
                elif mentions_tu_wien and inst_token_coverage >= 0.80:
                    score = 850 + int(inst_token_coverage * 100)
                    method = "token_fuzzy"
                elif inst_token_coverage >= 0.90 and aff_token_coverage >= 0.50 and len(overlap) >= 3:
                    score = 800 + int(inst_token_coverage * 100)
                    method = "token_fuzzy"

                if score:
                    candidates.append((score, record, method))

        if not candidates:
            self.cache[affiliation] = None
            return None

        candidates.sort(key=lambda item: item[0], reverse=True)
        best_score, best_record, method = candidates[0]
        same_score = [item for item in candidates if item[0] == best_score]
        if len({item[1]["institute_id"] for item in same_score}) > 1:
            self.cache[affiliation] = None
            return None

        result = {
            "faculty": best_record["faculty"],
            "faculty_id": best_record["faculty_id"],
            "institute": best_record["institute"],
            "institute_id": best_record["institute_id"],
            "affiliation": affiliation,
            "score": best_score,
            "method": method,
        }
        self.cache[affiliation] = result
        return result


def prepare_publication_dataset(publications_df: pd.DataFrame, matcher: InstituteMatcher) -> Tuple[pd.DataFrame, pd.DataFrame, Dict]:
    publication_rows = []
    assignment_rows = []
    method_counts = Counter()

    for row in publications_df.to_dict("records"):
        faculty_matches: Dict[str, Dict] = {}
        for affiliation in row.get("affiliations") or []:
            match = matcher.match(affiliation)
            if match is None:
                continue
            existing = faculty_matches.get(match["faculty"])
            if existing is None or match["score"] > existing["score"]:
                faculty_matches[match["faculty"]] = match

        normalized_keywords = sorted({
            normalize_keyword(keyword)
            for keyword in (row.get("keywords") or [])
            if normalize_keyword(keyword)
        })

        faculties = sorted(faculty_matches)
        mapped_institutes = sorted({match["institute"] for match in faculty_matches.values()})
        text_blob = " ".join(part for part in [row.get("title", ""), row.get("abstract", ""), " ".join(normalized_keywords)] if part).strip()

        publication_rows.append({
            "pub_id": row.get("pub_id"),
            "title": row.get("title", ""),
            "abstract": row.get("abstract", ""),
            "year": row.get("year"),
            "affiliations": row.get("affiliations") or [],
            "keywords": normalized_keywords,
            "faculties": faculties,
            "mapped_institutes": mapped_institutes,
            "text_blob": text_blob,
        })

        for match in faculty_matches.values():
            method_counts[match["method"]] += 1
            assignment_rows.append({
                "pub_id": row.get("pub_id"),
                "faculty": match["faculty"],
                "institute": match["institute"],
                "match_method": match["method"],
                "match_score": match["score"],
                "title": row.get("title", ""),
                "year": row.get("year"),
            })

    publications = pd.DataFrame(publication_rows)
    assignments = pd.DataFrame(assignment_rows)

    if publications.empty:
        metrics = {
            "publications_total": 0,
            "publications_mapped": 0,
            "publications_unmapped": 0,
            "publications_multi_faculty": 0,
            "match_methods": {},
        }
        return publications, assignments, metrics

    publications["mapped"] = publications["faculties"].apply(bool)
    publications["faculty_count"] = publications["faculties"].apply(len)

    metrics = {
        "publications_total": int(len(publications)),
        "publications_mapped": int(publications["mapped"].sum()),
        "publications_unmapped": int((~publications["mapped"]).sum()),
        "publications_multi_faculty": int((publications["faculty_count"] > 1).sum()),
        "match_methods": dict(method_counts),
    }
    return publications, assignments, metrics


def build_topic_statistics(publications: pd.DataFrame) -> Tuple[pd.DataFrame, Counter, Dict[str, str]]:
    mapped_publications = publications[publications["mapped"]].copy()
    keyword_pub_counts = Counter()
    pretty_keyword_names = Counter()

    for row in mapped_publications.itertuples(index=False):
        unique_keywords = set(row.keywords)
        for keyword in unique_keywords:
            keyword_pub_counts[keyword] += 1
            pretty_keyword_names[keyword] += 1

    informative_keywords = {
        keyword
        for keyword, count in keyword_pub_counts.items()
        if keyword_is_informative(keyword, count, len(mapped_publications))
    }

    mapped_publications["informative_keywords"] = mapped_publications["keywords"].apply(
        lambda keywords: sorted(keyword for keyword in keywords if keyword in informative_keywords)
    )

    top_topics = [keyword for keyword, _ in keyword_pub_counts.most_common() if keyword in informative_keywords][:TOPIC_COLOR_LIMIT]
    top_topic_set = set(top_topics)

    def select_topic(keywords: List[str]) -> str:
        topic_candidates = [keyword for keyword in keywords if keyword in top_topic_set]
        if topic_candidates:
            topic_candidates.sort(key=lambda keyword: keyword_pub_counts[keyword], reverse=True)
            return prettify_keyword(topic_candidates[0])
        if keywords:
            return prettify_keyword(keywords[0])
        return "Other"

    mapped_publications["dominant_topic"] = mapped_publications["informative_keywords"].apply(select_topic)
    topic_display_lookup = {keyword: prettify_keyword(keyword) for keyword in informative_keywords}
    return mapped_publications, keyword_pub_counts, topic_display_lookup


def compute_collaboration_opportunities(mapped_publications: pd.DataFrame, keyword_pub_counts: Counter) -> pd.DataFrame:
    faculty_keyword_counts: Dict[str, Counter] = defaultdict(Counter)
    pair_coauthored_publications: Counter = Counter()

    for row in mapped_publications.itertuples(index=False):
        keywords = set(row.informative_keywords)
        faculties = list(row.faculties)
        if not faculties:
            continue
        for faculty in faculties:
            for keyword in keywords:
                faculty_keyword_counts[faculty][keyword] += 1
        for faculty_a, faculty_b in combinations(sorted(faculties), 2):
            pair_coauthored_publications[(faculty_a, faculty_b)] += 1

    opportunity_rows = []
    for faculty_a, faculty_b in combinations(sorted(faculty_keyword_counts), 2):
        shared_keywords = []
        for keyword in set(faculty_keyword_counts[faculty_a]) & set(faculty_keyword_counts[faculty_b]):
            count_a = faculty_keyword_counts[faculty_a][keyword]
            count_b = faculty_keyword_counts[faculty_b][keyword]
            shared_support = min(count_a, count_b)
            if shared_support < 3:
                continue
            shared_keywords.append({
                "keyword": prettify_keyword(keyword),
                "keyword_raw": keyword,
                "faculty_a_publications": int(count_a),
                "faculty_b_publications": int(count_b),
                "shared_support": int(shared_support),
                "global_publication_count": int(keyword_pub_counts[keyword]),
            })

        if not shared_keywords:
            continue

        shared_keywords.sort(key=lambda item: (item["shared_support"], item["faculty_a_publications"] + item["faculty_b_publications"]), reverse=True)
        shared_topic_score = int(sum(item["shared_support"] for item in shared_keywords))
        coauthored_publications = int(pair_coauthored_publications.get((faculty_a, faculty_b), 0))
        opportunity_score = round(shared_topic_score / (1 + coauthored_publications), 2)

        opportunity_rows.append({
            "faculty_a": faculty_a,
            "faculty_b": faculty_b,
            "shared_topic_score": shared_topic_score,
            "coauthored_publications": coauthored_publications,
            "opportunity_score": opportunity_score,
            "shared_keywords_count": len(shared_keywords),
            "top_shared_keywords": "; ".join(item["keyword"] for item in shared_keywords[:8]),
            "shared_keywords_detail": shared_keywords[:12],
        })

    opportunities = pd.DataFrame(opportunity_rows)
    if not opportunities.empty:
        opportunities = opportunities.sort_values(
            by=["opportunity_score", "shared_topic_score", "shared_keywords_count"],
            ascending=[False, False, False],
        ).reset_index(drop=True)
    return opportunities


def build_faculty_keyword_matrix(mapped_publications: pd.DataFrame) -> Tuple[pd.DataFrame, Counter]:
    faculty_keyword_counts: Dict[str, Counter] = defaultdict(Counter)
    keyword_faculties: Dict[str, set[str]] = defaultdict(set)

    for row in mapped_publications.itertuples(index=False):
        faculties = set(row.faculties)
        keywords = set(row.informative_keywords)
        if not faculties or not keywords:
            continue
        for faculty in faculties:
            for keyword in keywords:
                faculty_keyword_counts[faculty][keyword] += 1
                keyword_faculties[keyword].add(faculty)

    if not faculty_keyword_counts:
        return pd.DataFrame(), Counter()

    topic_rank = Counter()
    for keyword, faculties in keyword_faculties.items():
        topic_rank[keyword] = len(faculties) * 1000 + sum(faculty_keyword_counts[faculty][keyword] for faculty in faculties)

    top_keywords = [keyword for keyword, _ in topic_rank.most_common(16)]
    matrix = pd.DataFrame(
        {
            prettify_keyword(keyword): {
                faculty: faculty_keyword_counts[faculty].get(keyword, 0)
                for faculty in faculty_keyword_counts
            }
            for keyword in top_keywords
        }
    ).fillna(0).astype(int)

    matrix = matrix.loc[sorted(matrix.index)]
    return matrix, topic_rank


def project_publications(mapped_publications: pd.DataFrame) -> pd.DataFrame:
    projected = mapped_publications.copy()
    if projected.empty:
        projected["x"] = []
        projected["y"] = []
        return projected

    corpus = [text if text.strip() else title for text, title in zip(projected["text_blob"], projected["title"])]
    vectorizer = TfidfVectorizer(max_features=MAX_TF_IDF_FEATURES, stop_words="english", ngram_range=(1, 2))
    matrix = vectorizer.fit_transform(corpus)

    if matrix.shape[0] == 1:
        projected["x"] = [0.0]
        projected["y"] = [0.0]
        return projected

    svd = TruncatedSVD(n_components=2, random_state=42)
    coords = svd.fit_transform(matrix)
    coords = coords.astype(float)

    for axis in range(2):
        axis_values = coords[:, axis]
        if np.allclose(axis_values.max(), axis_values.min()):
            coords[:, axis] = 0.0
        else:
            coords[:, axis] = 2 * (axis_values - axis_values.min()) / (axis_values.max() - axis_values.min()) - 1

    projected["x"] = coords[:, 0]
    projected["y"] = coords[:, 1]
    return projected


def build_faculty_centroids(projected_publications: pd.DataFrame, faculty_publication_counts: Counter) -> pd.DataFrame:
    rows = []
    for faculty in sorted({faculty for faculties in projected_publications["faculties"] for faculty in faculties}):
        faculty_rows = projected_publications[projected_publications["faculties"].apply(lambda faculties: faculty in faculties)]
        points = faculty_rows[["x", "y"]].dropna().drop_duplicates().to_numpy()
        if len(points) == 0:
            continue
        center = np.median(points, axis=0)
        rows.append({
            "faculty": faculty,
            "x": float(center[0]),
            "y": float(center[1]),
            "publication_count": int(faculty_publication_counts.get(faculty, len(faculty_rows))),
        })
    return pd.DataFrame(rows)


def save_matplotlib(projected_publications: pd.DataFrame, faculty_publication_counts: Counter):
    fig, ax = plt.subplots(figsize=(18, 14))
    topic_names = list(dict.fromkeys(projected_publications["dominant_topic"]))
    topic_color_map = {topic: TOPIC_COLORS[idx % len(TOPIC_COLORS)] for idx, topic in enumerate(topic_names)}

    for topic in topic_names:
        topic_rows = projected_publications[projected_publications["dominant_topic"] == topic]
        ax.scatter(
            topic_rows["x"],
            topic_rows["y"],
            c=topic_color_map[topic],
            s=34,
            alpha=0.30,
            edgecolors="white",
            linewidth=0.25,
            label=topic,
            zorder=3,
        )

    centroids = build_faculty_centroids(projected_publications, faculty_publication_counts)
    if not centroids.empty:
        sizes = np.sqrt(centroids["publication_count"].to_numpy()) * 32
        ax.scatter(
            centroids["x"],
            centroids["y"],
            s=sizes,
            c=[FACULTY_COLORS.get(faculty, "#333333") for faculty in centroids["faculty"]],
            alpha=0.88,
            edgecolors="black",
            linewidth=1.0,
            zorder=4,
        )
        for row in centroids.itertuples(index=False):
            ax.annotate(
                row.faculty,
                xy=(row.x, row.y),
                xytext=(10, 10),
                textcoords="offset points",
                fontsize=8,
                fontweight="bold",
                color=FACULTY_COLORS.get(row.faculty, "#333333"),
                bbox=dict(boxstyle="round,pad=0.25", facecolor="white", alpha=0.95,
                          edgecolor=FACULTY_COLORS.get(row.faculty, "#333333"), linewidth=1.0),
                arrowprops=dict(arrowstyle="-", color=FACULTY_COLORS.get(row.faculty, "#333333"), lw=1),
                zorder=5,
            )

    ax.set_aspect("equal", adjustable="box")
    ax.set_xlabel("Topic Projection 1", fontsize=12, fontweight="bold")
    ax.set_ylabel("Topic Projection 2", fontsize=12, fontweight="bold")
    ax.set_title("Synergy Papers: Publication Space with Faculty Centers", fontsize=14, fontweight="bold", pad=20)
    ax.grid(True, alpha=0.18, linestyle="--", zorder=1)
    handles, labels = ax.get_legend_handles_labels()
    ax.legend(handles[:TOPIC_COLOR_LIMIT], labels[:TOPIC_COLOR_LIMIT], loc="upper left", fontsize=9,
              title="Dominant Topic", title_fontsize=10, framealpha=0.96)
    plt.tight_layout()
    plt.savefig(ARTEFACTS_DIR / "synergy_papers_matplotlib.png", dpi=300, bbox_inches="tight")
    plt.savefig(ARTEFACTS_DIR / "publication_topic_landscape.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def create_overlap_graph(opportunities: pd.DataFrame, faculty_publication_counts: Counter) -> Tuple[nx.Graph, Dict[str, Tuple[float, float]]]:
    graph = nx.Graph()
    for faculty, count in faculty_publication_counts.items():
        graph.add_node(faculty, publication_count=int(count))

    if opportunities.empty:
        return graph, nx.circular_layout(graph)

    top_edges = opportunities.head(14)
    for row in top_edges.itertuples(index=False):
        graph.add_edge(
            row.faculty_a,
            row.faculty_b,
            weight=float(row.opportunity_score),
            shared_topic_score=int(row.shared_topic_score),
            coauthored_publications=int(row.coauthored_publications),
            top_shared_keywords=row.top_shared_keywords,
        )

    faculties = list(graph.nodes())
    if len(faculties) <= 2:
        positions = nx.circular_layout(graph)
        return graph, positions

    max_weight = max((data["weight"] for _, _, data in graph.edges(data=True)), default=1.0)
    distance_matrix = np.ones((len(faculties), len(faculties)), dtype=float)
    np.fill_diagonal(distance_matrix, 0.0)
    index = {faculty: idx for idx, faculty in enumerate(faculties)}

    for source, target, data in graph.edges(data=True):
        i = index[source]
        j = index[target]
        normalized = data["weight"] / max_weight if max_weight else 0.0
        distance = max(0.12, 1.05 - normalized)
        distance_matrix[i, j] = distance
        distance_matrix[j, i] = distance

    mds = MDS(n_components=2, dissimilarity="precomputed", random_state=42, normalized_stress="auto")
    coords = mds.fit_transform(distance_matrix)
    coords = coords.astype(float)
    for axis in range(2):
        axis_values = coords[:, axis]
        if np.allclose(axis_values.max(), axis_values.min()):
            coords[:, axis] = 0.0
        else:
            coords[:, axis] = 2.4 * (axis_values - axis_values.min()) / (axis_values.max() - axis_values.min()) - 1.2

    positions = {faculty: (coords[idx, 0], coords[idx, 1]) for faculty, idx in index.items()}
    return graph, positions


def save_faculty_overlap_matplotlib(opportunities: pd.DataFrame, faculty_publication_counts: Counter):
    graph, positions = create_overlap_graph(opportunities, faculty_publication_counts)
    fig, ax = plt.subplots(figsize=(16, 12))

    for source, target, data in graph.edges(data=True):
        x0, y0 = positions[source]
        x1, y1 = positions[target]
        width = 0.8 + (data["weight"] / max(opportunities["opportunity_score"].max(), 1)) * 5 if not opportunities.empty else 1.0
        ax.plot([x0, x1], [y0, y1], color="#888888", linewidth=width, alpha=0.35, zorder=1)

    nodes = list(graph.nodes(data=True))
    x = [positions[faculty][0] for faculty, _ in nodes]
    y = [positions[faculty][1] for faculty, _ in nodes]
    sizes = [data["publication_count"] for _, data in nodes]
    colors = [FACULTY_COLORS.get(faculty, "#333333") for faculty, _ in nodes]
    bubble_sizes = np.sqrt(np.asarray(sizes)) * 240
    ax.scatter(x, y, s=bubble_sizes, c=colors, alpha=0.82, edgecolors="black", linewidth=1.2, zorder=3)

    for faculty, data in nodes:
        px, py = positions[faculty]
        ax.annotate(
            faculty.replace("Faculty of ", ""),
            xy=(px, py),
            xytext=(10, 10),
            textcoords="offset points",
            fontsize=8,
            fontweight="bold",
            color=FACULTY_COLORS.get(faculty, "#333333"),
            bbox=dict(boxstyle="round,pad=0.25", facecolor="white", alpha=0.95,
                      edgecolor=FACULTY_COLORS.get(faculty, "#333333"), linewidth=1.0),
            arrowprops=dict(arrowstyle="-", color=FACULTY_COLORS.get(faculty, "#333333"), lw=1),
            zorder=4,
        )

    ax.set_aspect("equal", adjustable="box")
    ax.set_title("Faculty Overlap Circles: Collaboration Opportunities from Neo4j", fontsize=14, fontweight="bold", pad=20)
    ax.axis("off")
    plt.tight_layout()
    plt.savefig(ARTEFACTS_DIR / "synergy_faculty_overlap_matplotlib.png", dpi=300, bbox_inches="tight")
    plt.savefig(ARTEFACTS_DIR / "synergy_bubble_network.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def save_faculty_topic_heatmap(matrix: pd.DataFrame):
    if matrix.empty:
        return

    fig, ax = plt.subplots(figsize=(max(12, len(matrix.columns) * 0.75), 8))
    im = ax.imshow(matrix.to_numpy(), cmap="YlOrRd", aspect="auto")
    ax.set_xticks(range(len(matrix.columns)))
    ax.set_xticklabels(matrix.columns, rotation=45, ha="right", fontsize=9)
    ax.set_yticks(range(len(matrix.index)))
    ax.set_yticklabels(matrix.index, fontsize=9)
    ax.set_title("Faculty × Topic Overlap Heatmap", fontsize=14, fontweight="bold", pad=20)
    ax.set_xlabel("Shared Topics Driving Cross-Faculty Opportunities", fontsize=11, fontweight="bold")
    ax.set_ylabel("Faculty", fontsize=11, fontweight="bold")
    plt.colorbar(im, ax=ax, label="Mapped publications with topic")
    plt.tight_layout()
    plt.savefig(ARTEFACTS_DIR / "synergy_faculty_topic_heatmap.png", dpi=300, bbox_inches="tight")
    plt.savefig(ARTEFACTS_DIR / "synergy_heatmap.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def save_faculty_topic_map(matrix: pd.DataFrame):
    if matrix.empty:
        return

    topic_strength = matrix.sum(axis=0).sort_values(ascending=False)
    top_topics = list(topic_strength.head(10).index)
    submatrix = matrix[top_topics]

    faculty_nodes = list(submatrix.index)
    topic_nodes = top_topics
    labels = faculty_nodes + topic_nodes
    node_colors = [FACULTY_COLORS.get(faculty, "#333333") for faculty in faculty_nodes] + ["#F4A261"] * len(topic_nodes)

    source, target, value = [], [], []
    for faculty_idx, faculty in enumerate(faculty_nodes):
        for topic_idx, topic in enumerate(topic_nodes, start=len(faculty_nodes)):
            weight = int(submatrix.loc[faculty, topic])
            if weight <= 0:
                continue
            source.append(faculty_idx)
            target.append(topic_idx)
            value.append(weight)

    fig_m, ax = plt.subplots(figsize=(16, 10))
    faculty_y = np.linspace(1.0, 0.0, len(faculty_nodes))
    topic_y = np.linspace(1.0, 0.0, len(topic_nodes))
    faculty_pos = {faculty: (-1.0, faculty_y[idx]) for idx, faculty in enumerate(faculty_nodes)}
    topic_pos = {topic: (1.0, topic_y[idx]) for idx, topic in enumerate(topic_nodes)}

    max_val = max(value) if value else 1
    for faculty in faculty_nodes:
        x0, y0 = faculty_pos[faculty]
        for topic in topic_nodes:
            weight = int(submatrix.loc[faculty, topic])
            if weight <= 0:
                continue
            x1, y1 = topic_pos[topic]
            width = 0.5 + 4.5 * (weight / max_val)
            ax.plot([x0, x1], [y0, y1], color="#9AA0A6", linewidth=width, alpha=0.32, zorder=1)

    for faculty in faculty_nodes:
        x, y = faculty_pos[faculty]
        ax.scatter([x], [y], s=260, color=FACULTY_COLORS.get(faculty, "#333333"), edgecolors="black", linewidth=1.0, zorder=3)
        ax.text(x - 0.05, y, faculty, ha="right", va="center", fontsize=9, fontweight="bold", color=FACULTY_COLORS.get(faculty, "#333333"))

    for topic in topic_nodes:
        x, y = topic_pos[topic]
        ax.scatter([x], [y], s=220, color="#F4A261", edgecolors="black", linewidth=1.0, zorder=3)
        ax.text(x + 0.05, y, topic, ha="left", va="center", fontsize=9, fontweight="bold", color="#A15C11")

    ax.set_xlim(-1.6, 1.6)
    ax.set_ylim(-0.1, 1.1)
    ax.axis("off")
    ax.set_title("Faculty ↔ Topic Synergy Map", fontsize=14, fontweight="bold", pad=20)
    plt.tight_layout()
    plt.savefig(ARTEFACTS_DIR / "topic_institute_synergy_map.png", dpi=300, bbox_inches="tight")
    plt.close(fig_m)


def save_faculty_overlap_bubble_matrix(opportunities: pd.DataFrame, faculty_publication_counts: Counter):
    faculties = sorted(faculty_publication_counts.keys())
    if not faculties:
        return

    pair_lookup = {}
    for row in opportunities.itertuples(index=False):
        pair_lookup[(row.faculty_a, row.faculty_b)] = row
        pair_lookup[(row.faculty_b, row.faculty_a)] = row

    records = []
    max_shared = float(opportunities["shared_topic_score"].max()) if not opportunities.empty else 1.0
    max_publications = max(faculty_publication_counts.values()) if faculty_publication_counts else 1

    for row_idx, faculty_y in enumerate(faculties):
        for col_idx, faculty_x in enumerate(faculties):
            if faculty_x == faculty_y:
                records.append({
                    "x": col_idx,
                    "y": row_idx,
                    "size_metric": faculty_publication_counts[faculty_x],
                    "color_metric": 0.0,
                    "label": str(faculty_publication_counts[faculty_x]),
                    "caption": "Mapped pubs",
                    "is_diag": True,
                })
            elif row_idx < col_idx:
                pair = pair_lookup.get((faculty_y, faculty_x))
                if pair is None:
                    continue
                top_topics = pair.top_shared_keywords.split("; ")[:2]
                records.append({
                    "x": col_idx,
                    "y": row_idx,
                    "size_metric": pair.shared_topic_score,
                    "color_metric": pair.opportunity_score,
                    "label": f"{int(pair.shared_topic_score)}",
                    "caption": "\n".join(top_topics),
                    "is_diag": False,
                })

    if not records:
        return

    df = pd.DataFrame(records)
    df["marker_size"] = [
        700 + 3600 * np.sqrt(rec["size_metric"] / max_publications) if rec["is_diag"]
        else 250 + 4200 * np.sqrt(rec["size_metric"] / max_shared)
        for rec in records
    ]

    fig, ax = plt.subplots(figsize=(14, 12))
    upper = df[~df["is_diag"]]
    diag = df[df["is_diag"]]

    if not upper.empty:
        scatter = ax.scatter(
            upper["x"],
            upper["y"],
            s=upper["marker_size"],
            c=upper["color_metric"],
            cmap="YlOrRd",
            alpha=0.9,
            edgecolors="#444444",
            linewidth=1.2,
            zorder=3,
        )
        ax.scatter(
            upper["x"] - 0.10,
            upper["y"] - 0.10,
            s=upper["marker_size"] * 0.18,
            c="white",
            alpha=0.28,
            linewidth=0,
            zorder=4,
        )
        cbar = plt.colorbar(scatter, ax=ax, fraction=0.04, pad=0.02)
        cbar.set_label("Opportunity score", fontsize=11, fontweight="bold")

    if not diag.empty:
        diag_colors = [FACULTY_COLORS.get(faculty, "#666666") for faculty in faculties]
        ax.scatter(
            diag["x"],
            diag["y"],
            s=diag["marker_size"],
            c=diag_colors,
            alpha=0.94,
            edgecolors="black",
            linewidth=1.2,
            zorder=4,
        )
        ax.scatter(
            diag["x"] - 0.10,
            diag["y"] - 0.10,
            s=diag["marker_size"] * 0.16,
            c="white",
            alpha=0.25,
            linewidth=0,
            zorder=5,
        )

    for rec in df.itertuples(index=False):
        if rec.is_diag:
            ax.text(rec.x, rec.y, rec.label, ha="center", va="center", fontsize=8, fontweight="bold", color="white", zorder=6)
        else:
            ax.text(rec.x, rec.y - 0.12, rec.label, ha="center", va="center", fontsize=8, fontweight="bold", color="#222222", zorder=6)
            ax.text(rec.x, rec.y + 0.21, rec.caption, ha="center", va="center", fontsize=6.5, color="#222222", zorder=6, linespacing=1.1)

    short_labels = [faculty.replace("Faculty of ", "").replace(" and ", " & ") for faculty in faculties]
    ax.set_xticks(range(len(faculties)))
    ax.set_yticks(range(len(faculties)))
    ax.set_xticklabels(short_labels, rotation=45, ha="right", fontsize=9)
    ax.set_yticklabels(short_labels, fontsize=9)
    ax.set_xlim(-0.6, len(faculties) - 0.4)
    ax.set_ylim(len(faculties) - 0.4, -0.6)
    ax.set_aspect("equal", adjustable="box")
    ax.set_title("Faculty Overlap Sphere Matrix", fontsize=15, fontweight="bold", pad=20)
    ax.set_xlabel("Faculty", fontsize=11, fontweight="bold")
    ax.set_ylabel("Faculty", fontsize=11, fontweight="bold")
    ax.set_xticks(np.arange(-0.5, len(faculties), 1), minor=True)
    ax.set_yticks(np.arange(-0.5, len(faculties), 1), minor=True)
    ax.grid(which="minor", color="#DDDDDD", linestyle="-", linewidth=0.8)
    ax.tick_params(which="minor", bottom=False, left=False)
    ax.set_facecolor("#FAFAFA")

    size_handles = []
    for label, value in [("50", min(50, max_shared)), ("200", min(200, max_shared)), ("500+", max_shared)]:
        marker_size = 250 + 4200 * np.sqrt(value / max_shared) if max_shared else 250
        size_handles.append(ax.scatter([], [], s=marker_size, color="#FDBE85", edgecolors="#444444", alpha=0.8, label=f"Shared topic score {label}"))
    legend1 = ax.legend(handles=size_handles, loc="upper left", bbox_to_anchor=(1.02, 1.0), frameon=True, title="Sphere size")
    ax.add_artist(legend1)

    diag_handle = ax.scatter([], [], s=320, color="#5B7DB1", edgecolors="black", label="Diagonal = faculty publication volume")
    ax.legend(handles=[diag_handle], loc="upper left", bbox_to_anchor=(1.02, 0.62), frameon=True)

    plt.tight_layout()
    plt.savefig(ARTEFACTS_DIR / "synergy_faculty_overlap_matrix.png", dpi=300, bbox_inches="tight")
    plt.savefig(ARTEFACTS_DIR / "synergy_faculty_overlap_matplotlib.png", dpi=300, bbox_inches="tight")
    plt.savefig(ARTEFACTS_DIR / "synergy_bubble_network.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def save_outputs(publications: pd.DataFrame, opportunities: pd.DataFrame, metrics: Dict):
    opportunities_to_save = opportunities.copy()
    if not opportunities_to_save.empty:
        opportunities_to_save["shared_keywords_detail"] = opportunities_to_save["shared_keywords_detail"].apply(json.dumps)
        opportunities_to_save.to_csv(ARTEFACTS_DIR / "synergy_faculty_overlaps.csv", index=False)

    faculty_distribution = Counter()
    for faculties in publications["faculties"]:
        for faculty in faculties:
            faculty_distribution[faculty] += 1

    summary = {
        **metrics,
        "faculty_publication_distribution": dict(faculty_distribution),
        "top_collaboration_opportunities": opportunities.head(10).drop(columns=["shared_keywords_detail"], errors="ignore").to_dict("records") if not opportunities.empty else [],
    }
    (ARTEFACTS_DIR / "synergy_faculty_mapping_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


def print_summary(publications: pd.DataFrame, opportunities: pd.DataFrame, metrics: Dict):
    print("\n" + "=" * 88)
    print("NEO4J KNOWLEDGE GRAPH EVALUATION — FACULTY / TOPIC OVERLAP")
    print("=" * 88)
    print(f"Publications inspected: {metrics['publications_total']}")
    print(f"Mapped to at least one faculty: {metrics['publications_mapped']}")
    print(f"Unmapped publications: {metrics['publications_unmapped']}")
    print(f"Multi-faculty publications: {metrics['publications_multi_faculty']}")
    print(f"Match methods: {metrics['match_methods']}")

    faculty_distribution = Counter()
    for faculties in publications["faculties"]:
        for faculty in faculties:
            faculty_distribution[faculty] += 1

    print("\nFaculty publication distribution:")
    for faculty, count in faculty_distribution.most_common():
        print(f"  • {faculty}: {count}")

    print("\nTop collaboration opportunities (shared topics high, coauthored publications low):")
    if opportunities.empty:
        print("  • No cross-faculty topic overlaps passed the threshold.")
    else:
        for row in opportunities.head(10).itertuples(index=False):
            print(
                f"  • {row.faculty_a} ↔ {row.faculty_b} | opportunity={row.opportunity_score} | "
                f"shared_topic_score={row.shared_topic_score} | coauthored_publications={row.coauthored_publications}"
            )
            print(f"    topics: {row.top_shared_keywords}")

    print("\nSaved artefacts:")
    for artefact in [
        'synergy_papers_matplotlib.png',
        'publication_topic_landscape.png',
        'synergy_faculty_overlap_matrix.png',
        'synergy_bubble_network.png',
        'synergy_faculty_topic_heatmap.png',
        'synergy_heatmap.png',
        'topic_institute_synergy_map.png',
        'synergy_faculty_overlaps.csv',
        'synergy_faculty_mapping_summary.json',
    ]:
        print(f"  • {ARTEFACTS_DIR / artefact}")


def main():
    print("Loading graph data from Neo4j...")
    driver = connect_neo4j()
    faculty_df, publications_df = fetch_graph_data(driver)
    driver.close()

    if faculty_df.empty or publications_df.empty:
        print("No faculty/publication data found in Neo4j.")
        return

    matcher = InstituteMatcher(faculty_df)
    publications, assignments, metrics = prepare_publication_dataset(publications_df, matcher)
    mapped_publications, keyword_pub_counts, _ = build_topic_statistics(publications)
    faculty_publication_counts = Counter()
    for faculties in publications["faculties"]:
        for faculty in faculties:
            faculty_publication_counts[faculty] += 1

    if mapped_publications.empty:
        print("No publications could be mapped to faculties.")
        return

    opportunities = compute_collaboration_opportunities(mapped_publications, keyword_pub_counts)
    faculty_topic_matrix, _ = build_faculty_keyword_matrix(mapped_publications)
    projected_publications = project_publications(mapped_publications)

    save_matplotlib(projected_publications, faculty_publication_counts)
    save_faculty_overlap_bubble_matrix(opportunities, faculty_publication_counts)
    save_faculty_topic_heatmap(faculty_topic_matrix)
    save_faculty_topic_map(faculty_topic_matrix)
    save_outputs(publications, opportunities, metrics)
    print_summary(publications, opportunities, metrics)


if __name__ == "__main__":
    main()
