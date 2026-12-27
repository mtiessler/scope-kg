"""
Topic-Institute Synergy Map (Sankey)
Shows research overlap opportunities between institutes based on topics
NOT based on existing collaborations, but on shared research interests
"""

import numpy as np
import pandas as pd
from pathlib import Path
from typing import Dict, List
from neo4j import GraphDatabase
from sentence_transformers import SentenceTransformer
import plotly.graph_objects as go
import matplotlib.pyplot as plt
import warnings
warnings.filterwarnings('ignore')

NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD = "bolt://localhost:7687", "neo4j", "12345678"
EMBED_MODEL = "all-MiniLM-L6-v2"

ASJC_COLORS = {
    'Neural Networks & AI': '#FF6B6B', 'Algorithms & Data Structures': '#4ECDC4',
    'Computational Methods': '#45B7D1', 'Mathematics': '#FFA07A',
    'Photonics & Optics': '#FFD93D', 'Quantum Physics': '#A8E6CF',
    'Materials Science': '#FFB3BA', 'Organic Chemistry': '#FFDAB9',
    'Catalysis & Processes': '#FFD3B6', 'Computational Chemistry': '#B5EAD7',
    'Civil Engineering': '#FF8B94', 'Mechanical Engineering': '#DDA15E',
    'Chemical Engineering': '#BC6C25', 'Electrical Engineering': '#8ECAE6',
    'Environmental Science': '#52B788', 'Molecular Biology': '#D62828',
    'Biomedical': '#F77F00', 'Multidisciplinary': '#CCCCCC',
}

ASJC_DESC = {
    'Neural Networks & AI': 'neural networks deep learning machine learning artificial intelligence',
    'Algorithms & Data Structures': 'algorithms data structures optimization graph theory',
    'Computational Methods': 'finite element numerical simulation computational fluid dynamics',
    'Mathematics': 'mathematics optimization calculus numerical analysis',
    'Photonics & Optics': 'photonics optics laser electromagnetic optical',
    'Quantum Physics': 'quantum mechanics entanglement field theory particle',
    'Materials Science': 'materials nanotechnology nanostructures graphene',
    'Organic Chemistry': 'organic chemistry synthesis reaction mechanism',
    'Catalysis & Processes': 'catalysis catalyst chemical reactions polymerization',
    'Computational Chemistry': 'density functional theory dft quantum chemistry',
    'Civil Engineering': 'civil engineering construction structural infrastructure',
    'Mechanical Engineering': 'mechanical engineering engines turbines dynamics',
    'Chemical Engineering': 'chemical engineering reactor separation',
    'Electrical Engineering': 'electrical engineering circuits power electronics',
    'Environmental Science': 'environmental sustainability ecology climate',
    'Molecular Biology': 'molecular biology genetics genomics protein',
    'Biomedical': 'biomedical medical drug biochemistry',
    'Multidisciplinary': 'interdisciplinary systems network',
}

print("Loading embeddings...", end=' ')
embedding_model = SentenceTransformer(EMBED_MODEL)
asjc_emb = {cat: embedding_model.encode(desc, convert_to_tensor=False) for cat, desc in ASJC_DESC.items()}
print("✓\n")

def classify(abstract):
    if not abstract or len(abstract.strip()) < 50: return "Multidisciplinary"
    try:
        emb = embedding_model.encode(abstract[:500], convert_to_tensor=False)
        return max(ASJC_DESC.keys(), key=lambda c: np.dot(emb, asjc_emb[c]) / (np.linalg.norm(emb) * np.linalg.norm(asjc_emb[c]) + 1e-8))
    except: return "Multidisciplinary"

print("Fetching publications with institute and topic...")
driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))

# Fetch: institute -> abstract (for classification)
topic_institute_pairs = []

with driver.session() as s:
    result = s.run("""
        MATCH (aff:Affiliation)<-[:AFFILIATED_WITH]-(p:Person)-[:AUTHORED]->(pub:Publication)
        WHERE (aff.name CONTAINS 'Institute' OR aff.name CONTAINS 'Department' OR aff.name CONTAINS 'Group' 
               OR aff.name CONTAINS 'Faculty' OR aff.name = 'TU Wien')
        AND pub.abstract IS NOT NULL AND pub.abstract <> ""
        RETURN DISTINCT aff.name as inst, pub.abstract as abstract
        LIMIT 5000
    """)
    
    for record in result:
        inst = record['inst']
        abstract = record['abstract']
        topic = classify(abstract)
        topic_institute_pairs.append({'topic': topic, 'inst': inst})

driver.close()
print(f"✓ Found {len(topic_institute_pairs)} publication-institute-topic associations\n")

# Group: count (topic, institute) pairs
from collections import Counter
topic_inst_counts = Counter((pair['topic'], pair['inst']) for pair in topic_institute_pairs)

print("Building Sankey data...")

# Get top topics and institutes by volume
topic_counts = Counter(pair['topic'] for pair in topic_institute_pairs)
inst_counts = Counter(pair['inst'] for pair in topic_institute_pairs)

top_topics = [t for t, _ in topic_counts.most_common(15)]
top_insts = [i for i, _ in inst_counts.most_common(25)]

# Filter to top topics and institutes
filtered_pairs = [(t, i, c) for (t, i), c in topic_inst_counts.items() 
                  if t in top_topics and i in top_insts]

print(f"✓ {len(filtered_pairs)} topic-institute connections\n")

# Create Sankey
topics = sorted(set(p[0] for p in filtered_pairs))
insts = sorted(set(p[1] for p in filtered_pairs))

# Node labels and colors
all_nodes = topics + insts
node_colors = [ASJC_COLORS.get(t, '#CCC') for t in topics] + ['#4A90E2']*len(insts)

# Mapping to indices
topic_idx = {t: i for i, t in enumerate(topics)}
inst_idx = {i: len(topics) + j for j, i in enumerate(insts)}

# Build Sankey links
source = [topic_idx[p[0]] for p in filtered_pairs]
target = [inst_idx[p[1]] for p in filtered_pairs]
value = [p[2] for p in filtered_pairs]
link_colors = [ASJC_COLORS.get(p[0], '#CCC') for p in filtered_pairs]

# Convert to RGBA
def hex_to_rgba(hex_color):
    h = hex_color.lstrip('#')
    return f'rgba({int(h[0:2], 16)}, {int(h[2:4], 16)}, {int(h[4:6], 16)}, 0.4)'

link_colors_rgba = [hex_to_rgba(c) for c in link_colors]

# Create Sankey
fig = go.Figure(data=[go.Sankey(
    node=dict(
        pad=15,
        thickness=20,
        line=dict(color='white', width=1),
        label=all_nodes,
        color=node_colors,
        customdata=[f"<b>{n}</b><br>Research Topic" if i < len(topics) else f"<b>{n.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:40]}</b><br>Institute" 
                    for i, n in enumerate(all_nodes)],
    ),
    link=dict(
        source=source,
        target=target,
        value=value,
        color=link_colors_rgba,
        customdata=[f"Collaboration strength: {v}" for v in value],
        hovertemplate='%{customdata}<extra></extra>',
    )
)])

fig.update_layout(
    title=dict(
        text='<b>Research Topic-Institute Synergy Map</b><br><sub>Left: Research Topics | Right: Institutes | Flows: Shared research interests reveal collaboration opportunities</sub>',
        x=0.5, xanchor='center'
    ),
    font=dict(size=11),
    height=1000,
    width=1600,
    plot_bgcolor='#f8f9fa',
    paper_bgcolor='white',
)

hp = Path(__file__).parent.parent / "artefacts" / "topic_institute_synergy_map.html"
fig.write_html(str(hp))
print(f"✓ Saved interactive Sankey: {hp.name}\n")

# Matplotlib version - simpler static view
print("Creating static visualization...")
fig_m, ax = plt.subplots(figsize=(18, 14), dpi=150)

# Simple matrix-style visualization: topics x institutes with overlap intensity
synergy_matrix = {}
for t in topics:
    synergy_matrix[t] = {}
    for i in insts:
        synergy_matrix[t][i] = next((c for tt, ii, c in filtered_pairs if tt == t and ii == i), 0)

# Convert to DataFrame for easier visualization
df_synergy = pd.DataFrame(synergy_matrix).T
df_synergy = df_synergy[[col for col in insts if col in df_synergy.columns]]

# Normalize for visualization
df_norm = df_synergy.copy()
for col in df_norm.columns:
    max_val = df_norm[col].max()
    if max_val > 0:
        df_norm[col] = df_norm[col] / max_val

# Create heatmap with intensity
im = ax.imshow(df_norm.values, cmap='YlOrRd', aspect='auto', alpha=0.8)

# Set ticks
ax.set_xticks(range(len(df_synergy.columns)))
ax.set_yticks(range(len(df_synergy.index)))

# Labels
inst_labels = [i.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:30] for i in df_synergy.columns]
ax.set_xticklabels(inst_labels, rotation=45, ha='right', fontsize=9)
ax.set_yticklabels(df_synergy.index, fontsize=10)

# Add values in cells
for i in range(len(df_synergy.index)):
    for j in range(len(df_synergy.columns)):
        val = df_synergy.iloc[i, j]
        if val > 0:
            ax.text(j, i, str(int(val)), ha='center', va='center', 
                   color='white' if df_norm.iloc[i, j] > 0.5 else 'black',
                   fontweight='bold', fontsize=8)

ax.set_title('Research Topic-Institute Synergy Map\nCell value = Publications on topic by institute | Darker = stronger research presence\nAdjacent rows in same institute = synergy opportunity',
            fontsize=14, fontweight='bold', pad=20)
ax.set_xlabel('Institute', fontsize=12, fontweight='bold')
ax.set_ylabel('Research Topic', fontsize=12, fontweight='bold')

cbar = plt.colorbar(im, ax=ax, label='Research Intensity')
ax.grid(True, alpha=0.1, linestyle=':', linewidth=0.5)
fig_m.patch.set_facecolor('white')
plt.tight_layout()

pp = Path(__file__).parent.parent / "artefacts" / "topic_institute_synergy_map.png"
plt.savefig(str(pp), dpi=150, bbox_inches='tight', facecolor='white')
plt.close()
print(f"✓ Saved static matrix: {pp.name}\n")

print("="*80)
print("✅ TOPIC-INSTITUTE SYNERGY MAP COMPLETE")
print("="*80)
print("\nWhat this shows:")
print("- LEFT: Research topics (Neural Networks, Chemistry, etc.)")
print("- RIGHT: TU Wien institutes")
print("- FLOWS: Institutes working on each topic")
print("- OVERLAPS: Where institutes share research interests = collaboration opportunities")
print("\nHow to read:")
print("- Two institutes with flows from the same topic = research synergy")
print("- Thick flows = strong research presence")
print("- Wide convergence = significant synergy potential")
