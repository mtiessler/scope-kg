"""
Embedding Space Visualizations: Scopus ASJC & Institute Landscapes
Shows research topics using Scopus ASJC classification and institute communities with legends.
"""

import numpy as np
from pathlib import Path
from typing import Dict, List, Tuple
from neo4j import GraphDatabase
from sentence_transformers import SentenceTransformer
import umap
from sklearn.cluster import KMeans
import plotly.graph_objects as go
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Patch
from collections import Counter
import warnings
warnings.filterwarnings('ignore')

NEO4J_URI = "bolt://localhost:7687"
NEO4J_USER = "neo4j"
NEO4J_PASSWORD = "12345678"

EMBED_MODEL = "all-MiniLM-L6-v2"

# Full ASJC taxonomy (27 categories) with fine-grained research area descriptions
ASJC_DESCRIPTIONS = {
    # Computer Science & Mathematics
    'Neural Networks & AI': 'neural networks deep learning machine learning artificial intelligence convolutional recurrent transformer attention mechanism',
    'Quantum & Symbolic Computing': 'quantum computing datalog logic programming reasoning semantic web ontology symbolic computation',
    'Algorithms & Data Structures': 'algorithms data structures optimization graph theory complexity theory computational geometry',
    'Computational Methods': 'finite element finite difference numerical simulation computational fluid dynamics CFD',
    'Mathematics': 'mathematics optimization calculus numerical analysis linear algebra topology category theory',
    'Statistics & Probability': 'statistics probability bayesian inference markov monte carlo sampling',

    # Physics & Materials
    'Photonics & Optics': 'photonics optics laser photon electromagnetic optical waveguides',
    'Quantum Physics': 'quantum mechanics quantum entanglement quantum field theory particle physics',
    'Materials Science': 'materials nanotechnology nanostructures graphene carbon nanotubes synthesis characterization',
    'Condensed Matter': 'condensed matter superconductivity magnetism electronic structure band theory',
    'Physics General': 'physics plasma particle accelerator nuclear radiation',

    # Chemistry
    'Organic Chemistry': 'organic chemistry synthesis reaction mechanism organic compounds molecules',
    'Catalysis & Processes': 'catalysis catalyst chemical reactions polymerization synthesis processes',
    'Spectroscopy & Analysis': 'spectroscopy analysis nmr uv-vis mass spectrometry chromatography',
    'Computational Chemistry': 'density functional theory dft quantum chemistry ab initio molecular dynamics',
    'Polymers & Materials': 'polymers composites polymer synthesis blending processing',

    # Engineering
    'Civil Engineering': 'civil engineering construction structural design infrastructure transportation',
    'Mechanical Engineering': 'mechanical engineering engines turbines vibration dynamics control',
    'Chemical Engineering': 'chemical engineering reactor design separation processes thermodynamics',
    'Electrical Engineering': 'electrical engineering circuits power electronics signal processing control',

    # Earth & Environmental
    'Geosciences': 'geodesy geoinformation surveying geospatial mapping geology geophysics',
    'Environmental Science': 'environmental science sustainability ecology climate change water pollution',

    # Life Sciences & Multidisciplinary
    'Molecular Biology': 'molecular biology genetics genomics protein cell signaling',
    'Biomedical': 'biomedical medical drug biochemistry cell biology tissue engineering',
    'Multidisciplinary': 'interdisciplinary systems theory network analysis integration',
}

print("⏳ Loading embedding model...")
embedding_model = SentenceTransformer(EMBED_MODEL)
print("✓ Model loaded\n")

# Precompute ASJC description embeddings once
print("⏳ Precomputing ASJC category embeddings...")
asjc_embeddings = {
    category: embedding_model.encode(desc, convert_to_tensor=False)
    for category, desc in ASJC_DESCRIPTIONS.items()
}
print("✓ ASJC embeddings ready\n")


def classify_abstract_asjc(abstract: str) -> str:
    """
    Classify abstract text to ASJC category using semantic similarity.
    Compares abstract embedding to ASJC category description embeddings.
    """
    if not abstract or len(abstract.strip()) < 50:
        return "Multidisciplinary"

    try:
        # Embed the abstract
        abstract_embedding = embedding_model.encode(abstract[:500], convert_to_tensor=False)

        # Compute cosine similarity to each ASJC category
        max_similarity = -1
        best_category = "Multidisciplinary"

        for category, cat_embedding in asjc_embeddings.items():
            # Simple cosine similarity
            similarity = np.dot(abstract_embedding, cat_embedding) / (
                np.linalg.norm(abstract_embedding) * np.linalg.norm(cat_embedding) + 1e-8
            )
            if similarity > max_similarity:
                max_similarity = similarity
                best_category = category

        return best_category
    except Exception as e:
        print(f"Warning: Classification error: {e}")
        return "Multidisciplinary"


def fetch_researchers_data() -> List[Dict]:
    """Fetch researchers with their publication keywords."""
    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
    
    researchers = []
    with driver.session() as session:
        result = session.run("""
            MATCH (p:Person)-[:AUTHORED]->(pub:Publication)-[:PUBLICATION_HAS_KEYWORD]->(k:Keyword)
            WHERE pub.abstract IS NOT NULL AND pub.abstract <> ""
            WITH p, collect(pub.abstract) as abstracts, 
                 collect(pub.title) as titles,
                 collect(DISTINCT k.keyword) as keywords,
                 count(DISTINCT pub) as pub_count
            WHERE size([a IN abstracts WHERE a IS NOT NULL]) > 0 AND pub_count > 1
            RETURN DISTINCT
                   p.id as person_id,
                   p.name as name,
                   abstracts,
                   titles,
                   keywords,
                   pub_count
            LIMIT 1000
        """)
        
        for record in result:
            abstracts = [a for a in (record['abstracts'] or []) if a]
            titles = [t for t in (record['titles'] or []) if t]
            keywords = record['keywords'] or []
            
            if abstracts or titles:
                text = " ".join(abstracts[:5] + titles[:5])
                if len(text) > 50:
                    researchers.append({
                        'id': record['person_id'],
                        'name': record['name'],
                        'pub_count': record['pub_count'],
                        'text': text[:1000],
                        'keywords': keywords,
                    })
    
    driver.close()
    return researchers


def fetch_publications_with_institutes() -> List[Dict]:
    """Fetch publications with their institutes through authors."""
    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))

    publications = []
    with driver.session() as session:
        result = session.run("""
            MATCH (pub:Publication)-[:PUBLICATION_HAS_KEYWORD]->(k:Keyword)
            WHERE pub.abstract IS NOT NULL AND pub.abstract <> ""
            WITH pub, collect(k.keyword) as keywords
            OPTIONAL MATCH (author:Person)-[:AUTHORED]->(pub),
                          (author)-[:AFFILIATED_WITH]->(aff:Affiliation)
            WITH pub, keywords, collect(DISTINCT aff.name) as all_institutes
            RETURN DISTINCT
                   pub.id as pub_id,
                   pub.title as title,
                   pub.abstract as abstract,
                   keywords,
                   all_institutes,
                   pub.year as year
            LIMIT 3000
        """)
        
        for record in result:
            keywords = record['keywords'] or []
            all_insts = record['all_institutes'] or []

            # Prefer TU Wien institutes, then fall back to first institute or Unknown
            institute = 'Unknown'
            tu_wien_insts = [i for i in all_insts if i and ('TU Wien' in i or 'Vienna University' in i)]
            if tu_wien_insts:
                institute = tu_wien_insts[0]
            elif all_insts and all_insts[0]:
                institute = all_insts[0]

            publications.append({
                'id': record['pub_id'],
                'title': record['title'],
                'abstract': record['abstract'][:500],
                'keywords': keywords,
                'institute': institute,
                'all_institutes': all_insts,
                'year': record['year'],
            })
    
    driver.close()
    return publications


def embed_texts(texts: List[str]) -> np.ndarray:
    """Generate embeddings for texts."""
    print(f"  Embedding {len(texts)} documents...")
    embeddings = embedding_model.encode(texts, show_progress_bar=True, batch_size=32)
    return np.array(embeddings)


def reduce_to_2d_umap(embeddings: np.ndarray) -> np.ndarray:
    """Reduce to 2D using UMAP."""
    print(f"  Reducing {len(embeddings)} embeddings to 2D with UMAP...")
    reducer = umap.UMAP(n_components=2, n_neighbors=15, min_dist=0.1, random_state=42, metric='cosine')
    reduced = reducer.fit_transform(embeddings)
    return reduced


def detect_clusters(positions: np.ndarray, n_clusters: int = 8) -> Tuple[np.ndarray, np.ndarray]:
    """Detect clusters using KMeans."""
    print(f"  Detecting {n_clusters} clusters...")
    kmeans = KMeans(n_clusters=n_clusters, random_state=42, n_init=10)
    cluster_labels = kmeans.fit_predict(positions)
    cluster_centers = kmeans.cluster_centers_
    return cluster_labels, cluster_centers


def create_researcher_asjc_labels(researchers: List[Dict], cluster_labels: np.ndarray,
                                  n_clusters: int) -> List[str]:
    """Create cluster labels based on ASJC subject areas from abstract semantic classification."""
    cluster_names = []

    for i in range(n_clusters):
        cluster_mask = cluster_labels == i
        cluster_researchers = [researchers[j] for j in range(len(researchers)) if cluster_mask[j]]

        if not cluster_researchers:
            cluster_names.append("Other")
            continue

        # Classify each researcher's abstracts to ASJC and find dominant category
        all_asjc = []
        for r in cluster_researchers:
            # Use abstract text for semantic classification
            if r.get('text'):
                asjc = classify_abstract_asjc(r['text'])
                all_asjc.append(asjc)

        asjc_counts = Counter(all_asjc)

        # Get dominant ASJC subject
        if asjc_counts:
            top_asjc = asjc_counts.most_common(1)[0][0]
            label = top_asjc
        else:
            label = "Research"

        cluster_names.append(label)

    return cluster_names


def create_publication_institute_labels(publications: List[Dict], cluster_labels: np.ndarray,
                                       n_clusters: int) -> List[str]:
    """Create cluster labels based on institutes and research topics."""
    cluster_names = []

    for i in range(n_clusters):
        cluster_mask = cluster_labels == i
        cluster_pubs = [publications[j] for j in range(len(publications)) if cluster_mask[j]]

        if not cluster_pubs:
            cluster_names.append("Other")
            continue

        # Try to get dominant institutes
        institutes = [p.get('institute', 'Unknown') for p in cluster_pubs if p.get('institute')]
        institute_counts = Counter(institutes)
        top_institutes = [inst for inst, _ in institute_counts.most_common(1) if inst and inst != 'Unknown']

        # Also classify by research topic
        all_asjc = []
        for p in cluster_pubs:
            if p.get('abstract'):
                asjc = classify_abstract_asjc(p['abstract'])
                all_asjc.append(asjc)
        asjc_counts = Counter(all_asjc)
        top_asjc = asjc_counts.most_common(1)[0][0] if asjc_counts else None

        # Create label: prefer "Topic @ Institute" format
        if top_asjc and top_asjc != "Multidisciplinary" and top_institutes:
            label = f"{top_asjc} @ {top_institutes[0][:30]}"
        elif top_asjc and top_asjc != "Multidisciplinary":
            label = top_asjc
        elif top_institutes:
            label = top_institutes[0]
            if len(label) > 40:
                label = label[:37] + "..."
        else:
            label = "Other"

        cluster_names.append(label)

    return cluster_names


def create_researcher_viz(researchers: List[Dict], positions: np.ndarray, 
                         cluster_labels: np.ndarray, cluster_centers: np.ndarray) -> Tuple[go.Figure, str]:
    """Create researcher semantic space visualization with ASJC subjects and legend."""
    
    names = [r['name'] for r in researchers]
    pub_counts = [r['pub_count'] for r in researchers]
    
    cluster_names = create_researcher_asjc_labels(researchers, cluster_labels, len(cluster_centers))
    
    fig = go.Figure()
    colors_palette = ['#FF6B6B', '#4ECDC4', '#45B7D1', '#FFA07A', '#98D8C8', '#6C5CE7', '#00B894', '#FDCB6E']
    
    # Add clusters
    for i in range(len(cluster_centers)):
        cluster_points = positions[cluster_labels == i]
        if len(cluster_points) > 2:
            cx, cy = cluster_centers[i]
            distances = np.sqrt((cluster_points[:, 0] - cx)**2 + (cluster_points[:, 1] - cy)**2)
            radius = np.max(distances) * 1.1
            
            fig.add_shape(
                type='circle',
                x0=cx-radius, y0=cy-radius,
                x1=cx+radius, y1=cy+radius,
                line=dict(color=colors_palette[i % len(colors_palette)], width=2, dash='dash'),
                fillcolor=colors_palette[i % len(colors_palette)],
                opacity=0.05,
            )
            
            fig.add_annotation(
                x=cx, y=cy,
                text=f"<b>{cluster_names[i]}</b>",
                showarrow=False,
                font=dict(size=9, color='white'),
                bgcolor=colors_palette[i % len(colors_palette)],
                borderwidth=0,
                borderpad=2,
                opacity=0.9,
            )
    
    fig.add_trace(go.Scatter(
        x=positions[:, 0],
        y=positions[:, 1],
        mode='markers',
        marker=dict(
            size=np.sqrt(pub_counts) * 2.5 + 6,
            color=cluster_labels,
            colorscale=colors_palette,
            showscale=False,
            line=dict(width=1, color='white'),
            opacity=0.85,
        ),
        text=[f"<b>{name}</b><br>Pubs: {pc}" for name, pc in zip(names, pub_counts)],
        hovertemplate='%{text}<extra></extra>',
    ))
    
    # Add legend
    legend_text = "<b>Research Communities (Scopus ASJC):</b><br>" + "<br>".join(
        [f"🔷 {cluster_names[i]} ({sum(cluster_labels == i)} researchers)" 
         for i in range(len(cluster_centers)) if cluster_names[i] != "Other"]
    )
    
    fig.add_annotation(
        x=0.02, y=0.98,
        xref='paper', yref='paper',
        text=legend_text,
        showarrow=False,
        font=dict(size=10),
        bgcolor='rgba(255, 255, 255, 0.9)',
        bordercolor='#ddd',
        borderwidth=1,
        borderpad=8,
        align='left',
        xanchor='left',
        yanchor='top',
    )
    
    fig.update_layout(
        title='<b>Researcher Semantic Space by Scopus ASJC Subject Areas</b>',
        xaxis_title='Semantic Dimension 1',
        yaxis_title='Semantic Dimension 2',
        hovermode='closest',
        template='plotly_white',
        height=800,
        width=1100,
        plot_bgcolor='#fafbfc',
        font=dict(family='Arial, sans-serif', size=11),
        showlegend=False,
    )
    
    # Matplotlib PNG
    fig_mpl, ax = plt.subplots(figsize=(15, 12), dpi=150)
    
    for i in range(len(cluster_centers)):
        cluster_points = positions[cluster_labels == i]
        if len(cluster_points) > 2:
            cx, cy = cluster_centers[i]
            distances = np.sqrt((cluster_points[:, 0] - cx)**2 + (cluster_points[:, 1] - cy)**2)
            radius = np.max(distances) * 1.1
            circle = Circle((cx, cy), radius, fill=False, edgecolor=colors_palette[i % len(colors_palette)],
                          linewidth=2.5, linestyle='--', alpha=0.6)
            ax.add_patch(circle)
            ax.text(cx, cy, cluster_names[i], ha='center', va='center', fontsize=7,
                   fontweight='bold', bbox=dict(boxstyle='round,pad=0.25', facecolor=colors_palette[i % len(colors_palette)], 
                   edgecolor='none', alpha=0.85), color='white')
    
    for i in range(len(cluster_centers)):
        cluster_mask = cluster_labels == i
        cluster_points = positions[cluster_mask]
        cluster_pub_counts = [pub_counts[j] for j in range(len(pub_counts)) if cluster_labels[j] == i]
        
        ax.scatter(cluster_points[:, 0], cluster_points[:, 1],
                  s=np.sqrt(cluster_pub_counts) * 15 + 30,
                  c=[colors_palette[i % len(colors_palette)]],
                  alpha=0.7, edgecolors='white', linewidth=1.2)
    
    # Add legend
    legend_elements = [Patch(facecolor=colors_palette[i % len(colors_palette)], 
                            label=f"{cluster_names[i]} ({sum(cluster_labels == i)})")
                      for i in range(len(cluster_centers))]
    ax.legend(handles=legend_elements, loc='upper left', fontsize=9, framealpha=0.95)
    
    ax.set_xlabel('Semantic Dimension 1', fontsize=13, fontweight='bold')
    ax.set_ylabel('Semantic Dimension 2', fontsize=13, fontweight='bold')
    ax.set_title('Researcher Semantic Space: Scopus ASJC Subject Communities at TU Wien', 
                fontsize=15, fontweight='bold', pad=20)
    ax.set_facecolor('#fafbfc')
    fig_mpl.patch.set_facecolor('white')
    ax.grid(True, alpha=0.2, linestyle=':')
    plt.tight_layout()
    
    png_path = Path(__file__).parent.parent / "artefacts" / "researcher_embedding_space.png"
    plt.savefig(str(png_path), dpi=150, bbox_inches='tight', facecolor='white')
    plt.close()
    
    return fig, str(png_path)


def create_publication_viz(publications: List[Dict], positions: np.ndarray,
                          cluster_labels: np.ndarray, cluster_centers: np.ndarray) -> Tuple[go.Figure, str]:
    """Create publication landscape visualization with semantic topics AND institute circles."""

    titles = [p['title'][:35] for p in publications]
    cluster_names = create_publication_institute_labels(publications, cluster_labels, len(cluster_centers))

    fig = go.Figure()
    colors_palette = ['#FF6B6B', '#4ECDC4', '#45B7D1', '#FFA07A', '#98D8C8', '#6C5CE7', '#00B894', '#FDCB6E']
    institute_colors = ['#E74C3C', '#3498DB', '#2ECC71', '#F39C12', '#9B59B6', '#1ABC9C', '#E67E22', '#34495E']

    # Draw semantic topic clusters (dashed lines)
    for i in range(len(cluster_centers)):
        cluster_points = positions[cluster_labels == i]
        if len(cluster_points) > 2:
            cx, cy = cluster_centers[i]
            distances = np.sqrt((cluster_points[:, 0] - cx)**2 + (cluster_points[:, 1] - cy)**2)
            radius = np.max(distances) * 1.1

            fig.add_shape(
                type='circle',
                x0=cx-radius, y0=cy-radius,
                x1=cx+radius, y1=cy+radius,
                line=dict(color=colors_palette[i % len(colors_palette)], width=2, dash='dash'),
                fillcolor=colors_palette[i % len(colors_palette)],
                opacity=0.05,
            )

            fig.add_annotation(
                x=cx, y=cy,
                text=f"<b>{cluster_names[i]}</b>",
                showarrow=False,
                font=dict(size=9, color='white'),
                bgcolor=colors_palette[i % len(colors_palette)],
                borderwidth=0,
                borderpad=2,
                opacity=0.9,
            )

    # Draw institute circles (solid lines) on top
    # Extract unique institutes directly from publication data
    institute_counter = Counter([p.get('institute', 'Unknown') for p in publications])
    institutes = [inst for inst, count in institute_counter.most_common(8) if inst and inst != 'Unknown']

    for inst_idx, institute in enumerate(institutes):  # Top 8 institutes
        inst_mask = np.array([p.get('institute', '') == institute for p in publications])
        if np.sum(inst_mask) > 2:
            inst_positions = positions[inst_mask]
            cx, cy = np.mean(inst_positions, axis=0)
            distances = np.sqrt((inst_positions[:, 0] - cx)**2 + (inst_positions[:, 1] - cy)**2)
            radius = np.max(distances) * 1.15 if np.max(distances) > 0 else 0.5

            fig.add_shape(
                type='circle',
                x0=cx-radius, y0=cy-radius,
                x1=cx+radius, y1=cy+radius,
                line=dict(color=institute_colors[inst_idx % len(institute_colors)], width=2.5, dash='solid'),
                fillcolor='rgba(0,0,0,0)',
                opacity=1,
            )

            # Add institute label
            fig.add_annotation(
                x=cx+radius*0.7, y=cy+radius*0.7,
                text=f"<i>{institute[:20]}</i>",
                showarrow=False,
                font=dict(size=7, color=institute_colors[inst_idx % len(institute_colors)]),
                bgcolor='rgba(255,255,255,0.8)',
                borderwidth=1,
                bordercolor=institute_colors[inst_idx % len(institute_colors)],
                borderpad=2,
                opacity=0.85,
            )
    
    fig.add_trace(go.Scatter(
        x=positions[:, 0],
        y=positions[:, 1],
        mode='markers',
        marker=dict(
            size=7,
            color=cluster_labels,
            colorscale=colors_palette,
            showscale=False,
            line=dict(width=1, color='white'),
            opacity=0.8,
        ),
        text=[f"{title}<br>Institute: {publications[j]['institute']}" for j, title in enumerate(titles)],
        hovertemplate='%{text}<extra></extra>',
    ))
    
    # Add legend
    legend_text = "<b>Institute Communities:</b><br>" + "<br>".join(
        [f"🔷 {cluster_names[i]} ({sum(cluster_labels == i)} pubs)" 
         for i in range(len(cluster_centers)) if cluster_names[i] != "Other"]
    )
    
    fig.add_annotation(
        x=0.02, y=0.98,
        xref='paper', yref='paper',
        text=legend_text,
        showarrow=False,
        font=dict(size=10),
        bgcolor='rgba(255, 255, 255, 0.9)',
        bordercolor='#ddd',
        borderwidth=1,
        borderpad=8,
        align='left',
        xanchor='left',
        yanchor='top',
    )
    
    fig.update_layout(
        title='<b>Publication Landscape by Institute Communities</b>',
        xaxis_title='Semantic Dimension 1',
        yaxis_title='Semantic Dimension 2',
        hovermode='closest',
        template='plotly_white',
        height=800,
        width=1100,
        plot_bgcolor='#fafbfc',
        font=dict(family='Arial, sans-serif', size=11),
        showlegend=False,
    )
    
    # Matplotlib PNG
    fig_mpl, ax = plt.subplots(figsize=(15, 12), dpi=150)

    # Draw semantic topic clusters (dashed)
    for i in range(len(cluster_centers)):
        cluster_points = positions[cluster_labels == i]
        if len(cluster_points) > 2:
            cx, cy = cluster_centers[i]
            distances = np.sqrt((cluster_points[:, 0] - cx)**2 + (cluster_points[:, 1] - cy)**2)
            radius = np.max(distances) * 1.1
            circle = Circle((cx, cy), radius, fill=False, edgecolor=colors_palette[i % len(colors_palette)],
                          linewidth=2, linestyle='--', alpha=0.6)
            ax.add_patch(circle)
            ax.text(cx, cy, cluster_names[i], ha='center', va='center', fontsize=7,
                   fontweight='bold', bbox=dict(boxstyle='round,pad=0.25', facecolor=colors_palette[i % len(colors_palette)],
                   edgecolor='none', alpha=0.85), color='white')

    # Draw institute circles (solid)
    for inst_idx, institute in enumerate(institutes[:8]):
        inst_mask = np.array([p.get('institute', '') == institute for p in publications])
        if np.sum(inst_mask) > 2:
            inst_positions = positions[inst_mask]
            cx, cy = np.mean(inst_positions, axis=0)
            distances = np.sqrt((inst_positions[:, 0] - cx)**2 + (inst_positions[:, 1] - cy)**2)
            radius = np.max(distances) * 1.15 if np.max(distances) > 0 else 0.5
            circle_inst = Circle((cx, cy), radius, fill=False, edgecolor=institute_colors[inst_idx % len(institute_colors)],
                                linewidth=2.5, linestyle='-', alpha=0.7)
            ax.add_patch(circle_inst)

    for i in range(len(cluster_centers)):
        cluster_mask = cluster_labels == i
        cluster_points = positions[cluster_mask]

        ax.scatter(cluster_points[:, 0], cluster_points[:, 1],
                  s=80, c=[colors_palette[i % len(colors_palette)]],
                  alpha=0.7, edgecolors='white', linewidth=1)

    # Create two legends: one for semantic topics (dashed), one for institutes (solid)
    topic_legend = [Patch(facecolor=colors_palette[i % len(colors_palette)],
                         label=f"{cluster_names[i]} ({sum(cluster_labels == i)})")
                   for i in range(len(cluster_centers))]

    inst_legend = [Patch(facecolor=institute_colors[i % len(institute_colors)],
                        label=institutes[i][:25] if i < len(institutes) else "")
                  for i in range(min(8, len(institutes)))]

    # Add both legends
    leg1 = ax.legend(handles=topic_legend, loc='upper left', fontsize=8, framealpha=0.95, ncol=1, title='Topics')
    ax.add_artist(leg1)
    ax.legend(handles=inst_legend, loc='lower left', fontsize=8, framealpha=0.95, ncol=1, title='Institutes')
    
    ax.set_xlabel('Semantic Dimension 1', fontsize=13, fontweight='bold')
    ax.set_ylabel('Semantic Dimension 2', fontsize=13, fontweight='bold')
    ax.set_title('Publication Landscape: Institute Communities at TU Wien', fontsize=15, fontweight='bold', pad=20)
    ax.set_facecolor('#fafbfc')
    fig_mpl.patch.set_facecolor('white')
    ax.grid(True, alpha=0.2, linestyle=':')
    plt.tight_layout()
    
    png_path = Path(__file__).parent.parent / "artefacts" / "publication_topic_landscape.png"
    plt.savefig(str(png_path), dpi=150, bbox_inches='tight', facecolor='white')
    plt.close()
    
    return fig, str(png_path)


def save_html(fig: go.Figure, name: str):
    """Save interactive HTML."""
    html_path = Path(__file__).parent.parent / "artefacts" / f"{name}.html"
    fig.write_html(str(html_path))
    return str(html_path)


def main():
    print("🔍 Generating Visualizations with ASJC Taxonomy & Legends...\n")
    
    # Visualization 1: Researchers by ASJC
    print("=" * 70)
    print("1️⃣  RESEARCHER SEMANTIC SPACE: SCOPUS ASJC SUBJECTS")
    print("=" * 70)
    print("Fetching researchers...")
    researchers = fetch_researchers_data()
    print(f"✓ Found {len(researchers)} researchers\n")
    
    texts = [r['text'] for r in researchers]
    embeddings = embed_texts(texts)
    print()
    positions = reduce_to_2d_umap(embeddings)
    cluster_labels, cluster_centers = detect_clusters(positions, n_clusters=8)
    print()
    
    print("Creating visualization with ASJC taxonomy...")
    fig, png_path = create_researcher_viz(researchers, positions, cluster_labels, cluster_centers)
    html_path = save_html(fig, "researcher_embedding_space")
    print(f"✓ Saved interactive: {html_path}")
    print(f"✓ Saved for thesis: {png_path}\n")
    
    # Visualization 2: Publications by Institutes
    print("=" * 70)
    print("2️⃣  PUBLICATION LANDSCAPE: INSTITUTE COMMUNITIES")
    print("=" * 70)
    print("Fetching publications...")
    publications = fetch_publications_with_institutes()
    print(f"✓ Found {len(publications)} publications\n")
    
    texts = [p['abstract'] for p in publications]
    embeddings = embed_texts(texts)
    print()
    positions = reduce_to_2d_umap(embeddings)
    cluster_labels, cluster_centers = detect_clusters(positions, n_clusters=12)
    print()
    
    print("Creating visualization with institute names & legend...")
    fig, png_path = create_publication_viz(publications, positions, cluster_labels, cluster_centers)
    html_path = save_html(fig, "publication_topic_landscape")
    print(f"✓ Saved interactive: {html_path}")
    print(f"✓ Saved for thesis: {png_path}\n")
    
    print("=" * 70)
    print("✅ ASJC-based visualizations with legends complete!")
    print("=" * 70)


if __name__ == "__main__":
    main()
