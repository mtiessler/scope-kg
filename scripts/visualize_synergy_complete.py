"""
Topic-Institute Synergy: Bubble Network + Heatmap
Two complementary views of research overlap opportunities
"""

import numpy as np
import pandas as pd
from pathlib import Path
from neo4j import GraphDatabase
from sentence_transformers import SentenceTransformer
import networkx as nx
import plotly.graph_objects as go
import plotly.express as px
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import seaborn as sns
from collections import Counter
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

ASJC_DESC = {k: v for k, v in {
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
}.items()}

print("Loading model...")
embedding_model = SentenceTransformer(EMBED_MODEL)
asjc_emb = {cat: embedding_model.encode(desc, convert_to_tensor=False) for cat, desc in ASJC_DESC.items()}

def classify(abstract):
    if not abstract or len(abstract.strip()) < 50: return "Multidisciplinary"
    try:
        emb = embedding_model.encode(abstract[:500], convert_to_tensor=False)
        return max(ASJC_DESC.keys(), key=lambda c: np.dot(emb, asjc_emb[c]) / (np.linalg.norm(emb) * np.linalg.norm(asjc_emb[c]) + 1e-8))
    except: return "Multidisciplinary"

print("Fetching data...")
driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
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
        topic = classify(record['abstract'])
        topic_institute_pairs.append({'topic': topic, 'inst': record['inst']})

driver.close()
print(f"Found {len(topic_institute_pairs)} institute-topic associations\n")

# Count pairs
topic_inst_counts = Counter((p['topic'], p['inst']) for p in topic_institute_pairs)
topic_counts = Counter(p['topic'] for p in topic_institute_pairs)
inst_counts = Counter(p['inst'] for p in topic_institute_pairs)

# Get top
top_topics = [t for t, _ in topic_counts.most_common(15)]
top_insts = [i for i, _ in inst_counts.most_common(20)]

# Filter
filtered_pairs = [(t, i, c) for (t, i), c in topic_inst_counts.items() 
                  if t in top_topics and i in top_insts]

print("="*80)
print("VISUALIZATION 1: BUBBLE NETWORK")
print("="*80 + "\n")

# Build institute network: edges = shared topics
G = nx.Graph()
for inst in top_insts:
    G.add_node(inst, size=inst_counts[inst])

# Add edges between institutes that share topics
for topic in top_topics:
    insts_on_topic = [i for t, i, _ in filtered_pairs if t == topic]
    for i1 in insts_on_topic:
        for i2 in insts_on_topic:
            if i1 < i2:
                if G.has_edge(i1, i2):
                    G[i1][i2]['weight'] += 1
                else:
                    G.add_edge(i1, i2, weight=1)

# Layout
pos = nx.spring_layout(G, k=2, iterations=50, seed=42, weight='weight')

# Plotly bubble network
fig_bubble = go.Figure()

# Edges
edge_x, edge_y = [], []
edge_weights = []
for edge in G.edges(data=True):
    x0, y0 = pos[edge[0]]
    x1, y1 = pos[edge[1]]
    edge_x.extend([x0, x1, None])
    edge_y.extend([y0, y1, None])
    edge_weights.append(edge[2]['weight'])

avg_weight = np.mean(edge_weights) if edge_weights else 1
fig_bubble.add_trace(go.Scatter(
    x=edge_x, y=edge_y, mode='lines',
    line=dict(width=1.5, color='rgba(100,100,100,0.4)'),
    hoverinfo='none', showlegend=False
))

# Nodes (institutes)
node_x, node_y, node_size, node_label, node_color = [], [], [], [], []
for node in G.nodes():
    x, y = pos[node]
    node_x.append(x); node_y.append(y)
    node_size.append(np.sqrt(G.nodes[node]['size']) * 6)
    sn = node.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:35]
    node_label.append(f"<b>{sn}</b><br>{G.nodes[node]['size']} pubs<br>{G.degree(node)} topic overlaps")
    node_color.append(G.degree(node))

fig_bubble.add_trace(go.Scatter(
    x=node_x, y=node_y, mode='markers+text',
    text=[n.split()[-1][:12] for n in G.nodes()],
    textposition="top center",
    hovertext=node_label,
    marker=dict(
        size=node_size,
        color=node_color,
        colorscale='Viridis',
        showscale=True,
        colorbar=dict(title="Research<br>Overlaps", thickness=15, len=0.7),
        line_width=2,
        line_color='white',
    ),
    showlegend=False
))

fig_bubble.update_layout(
    title='<b>Institute Research Synergy Bubble Network</b><br><sub>Bubble size = publications | Proximity & edges = shared research topics | Node color = collaboration potential</sub>',
    showlegend=False, hovermode='closest', plot_bgcolor='#f8f9fa',
    height=900, width=1400, font=dict(size=10)
)

hp_bubble = Path(__file__).parent.parent / "artefacts" / "synergy_bubble_network.html"
fig_bubble.write_html(str(hp_bubble))
print(f"✓ Saved Plotly bubble network")

# Matplotlib bubble
fig_m_bubble, ax_bubble = plt.subplots(figsize=(16, 12), dpi=150)

# Draw edges
for edge in G.edges(data=True):
    x = [pos[edge[0]][0], pos[edge[1]][0]]
    y = [pos[edge[0]][1], pos[edge[1]][1]]
    width = edge[2]['weight'] * 0.8
    ax_bubble.plot(x, y, color='gray', linewidth=width, alpha=0.3, zorder=1)

# Draw nodes
sizes = [np.sqrt(G.nodes[n]['size']) * 20 for n in G.nodes()]
colors = [G.degree(n) for n in G.nodes()]
scatter = ax_bubble.scatter([pos[n][0] for n in G.nodes()],
                            [pos[n][1] for n in G.nodes()],
                            s=sizes, c=colors, cmap='viridis',
                            alpha=0.8, edgecolors='white', linewidth=2, zorder=2)

# Labels
for node in G.nodes():
    x, y = pos[node]
    sn = node.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:20]
    ax_bubble.text(x, y, sn, fontsize=8, ha='center', va='center',
                  fontweight='bold', color='white',
                  bbox=dict(boxstyle='round,pad=0.4', facecolor='#333', alpha=0.7, edgecolor='white', linewidth=1))

cbar = plt.colorbar(scatter, ax=ax_bubble, label='Research Topic Overlaps (Synergy Potential)')
ax_bubble.set_title('Institute Research Synergy Bubble Network\nBubble size = Research volume | Connections = Shared research topics | Color = Collaboration potential',
                   fontsize=14, fontweight='bold', pad=20)
ax_bubble.set_xlabel('Research Space Dimension 1', fontsize=11, fontweight='bold')
ax_bubble.set_ylabel('Research Space Dimension 2', fontsize=11, fontweight='bold')
ax_bubble.set_facecolor('#f8f9fa')
fig_m_bubble.patch.set_facecolor('white')
ax_bubble.grid(True, alpha=0.1, linestyle=':')

plt.tight_layout()
pp_bubble = Path(__file__).parent.parent / "artefacts" / "synergy_bubble_network.png"
plt.savefig(str(pp_bubble), dpi=150, bbox_inches='tight', facecolor='white')
plt.close()
print(f"✓ Saved Matplotlib bubble network\n")

print("="*80)
print("VISUALIZATION 2: HEATMAP")
print("="*80 + "\n")

# Build heatmap matrix
heatmap_data = {}
for t in top_topics:
    heatmap_data[t] = {}
    for i in top_insts:
        count = next((c for tt, ii, c in filtered_pairs if tt == t and ii == i), 0)
        heatmap_data[t][i] = count

df_heat = pd.DataFrame(heatmap_data).T
df_heat = df_heat[[col for col in top_insts if col in df_heat.columns]]
df_heat = df_heat[(df_heat.sum(axis=1) > 0)]  # Keep only topics with data

# Plotly heatmap
fig_heat = go.Figure(data=go.Heatmap(
    z=df_heat.values,
    x=[i.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:30] for i in df_heat.columns],
    y=df_heat.index,
    colorscale='YlOrRd',
    hovertemplate='<b>%{y}</b><br>%{x}<br>Publications: %{z}<extra></extra>',
))

fig_heat.update_layout(
    title='<b>Institute-Topic Research Concentration Matrix</b><br><sub>Cell value = Publications on topic by institute | Darker = stronger research presence | Adjacent values in same institute = synergy</sub>',
    xaxis_title='Institute', yaxis_title='Research Topic',
    height=900, width=1400, font=dict(size=10),
)

hp_heat = Path(__file__).parent.parent / "artefacts" / "synergy_heatmap.html"
fig_heat.write_html(str(hp_heat))
print(f"✓ Saved Plotly heatmap")

# Matplotlib heatmap
fig_m_heat, ax_heat = plt.subplots(figsize=(18, 10), dpi=150)

sns.heatmap(df_heat, cmap='YlOrRd', annot=True, fmt='g', 
            cbar_kws={'label': 'Publication Count'}, ax=ax_heat,
            linewidths=0.5, linecolor='white', cbar=True)

ax_heat.set_title('Institute-Topic Research Concentration Matrix\nCell value = Publications | Reveals specialization and synergy opportunities (adjacent topics in same institute)',
                 fontsize=14, fontweight='bold', pad=20)
ax_heat.set_xlabel('Institute', fontsize=12, fontweight='bold')
ax_heat.set_ylabel('Research Topic', fontsize=12, fontweight='bold')

# Rotate labels
plt.setp(ax_heat.get_xticklabels(), rotation=45, ha='right', fontsize=9)
plt.setp(ax_heat.get_yticklabels(), rotation=0, fontsize=10)

fig_m_heat.patch.set_facecolor('white')
plt.tight_layout()

pp_heat = Path(__file__).parent.parent / "artefacts" / "synergy_heatmap.png"
plt.savefig(str(pp_heat), dpi=150, bbox_inches='tight', facecolor='white')
plt.close()
print(f"✓ Saved Matplotlib heatmap\n")

print("="*80)
print("✅ SYNERGY ANALYSIS COMPLETE - TWO COMPLEMENTARY VIEWS")
print("="*80)
print("\nBUBBLE NETWORK:")
print("- Shows institutes as bubbles (sized by publications)")
print("- Proximity = shared research topics")
print("- Edges = collaboration synergies")
print("- Color intensity = potential for new partnerships\n")

print("HEATMAP:")
print("- Detailed data view: topics × institutes")
print("- Cell values = publication count")
print("- Reveals specialization patterns")
print("- Shows which topics drive synergies\n")

print("Together: Visual story + Detailed data for thesis")
