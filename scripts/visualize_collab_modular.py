"""
Modular Collaboration Visualizations for Thesis
1. Top Collaborators Network (simplified)
2. Institute-Topic Heatmap 
3. Topic-Specific Networks (major domains)
"""

import numpy as np
import pandas as pd
from pathlib import Path
from typing import Dict, List
from neo4j import GraphDatabase
from sentence_transformers import SentenceTransformer
import networkx as nx
import plotly.graph_objects as go
import plotly.express as px
import matplotlib.pyplot as plt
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

ASJC_DESC = {
    'Neural Networks & AI': 'neural networks deep learning machine learning artificial intelligence',
    'Algorithms & Data Structures': 'algorithms data structures optimization graph theory',
    'Computational Methods': 'finite element numerical simulation computational fluid dynamics',
    'Mathematics': 'mathematics optimization calculus numerical analysis linear algebra',
    'Photonics & Optics': 'photonics optics laser electromagnetic optical',
    'Quantum Physics': 'quantum mechanics entanglement field theory particle',
    'Materials Science': 'materials nanotechnology nanostructures graphene synthesis',
    'Organic Chemistry': 'organic chemistry synthesis reaction mechanism molecules',
    'Catalysis & Processes': 'catalysis catalyst chemical reactions polymerization',
    'Computational Chemistry': 'density functional theory dft quantum chemistry',
    'Civil Engineering': 'civil engineering construction structural infrastructure',
    'Mechanical Engineering': 'mechanical engineering engines turbines dynamics',
    'Chemical Engineering': 'chemical engineering reactor separation processes',
    'Electrical Engineering': 'electrical engineering circuits power electronics',
    'Environmental Science': 'environmental sustainability ecology climate',
    'Molecular Biology': 'molecular biology genetics genomics protein',
    'Biomedical': 'biomedical medical drug biochemistry cell biology',
    'Multidisciplinary': 'interdisciplinary systems network',
}

print("Loading model and embeddings...")
embedding_model = SentenceTransformer(EMBED_MODEL)
asjc_emb = {cat: embedding_model.encode(desc, convert_to_tensor=False) for cat, desc in ASJC_DESC.items()}

def classify(abstract):
    if not abstract or len(abstract.strip()) < 50: return "Multidisciplinary"
    try:
        emb = embedding_model.encode(abstract[:500], convert_to_tensor=False)
        return max(ASJC_DESC.keys(), key=lambda c: np.dot(emb, asjc_emb[c]) / (np.linalg.norm(emb) * np.linalg.norm(asjc_emb[c]) + 1e-8))
    except: return "Multidisciplinary"

print("\n" + "="*80)
print("FETCHING COLLABORATION DATA")
print("="*80 + "\n")

driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
inst_data, collabs = {}, []

with driver.session() as s:
    for r in s.run("""MATCH (a:Affiliation)<-[:AFFILIATED_WITH]-(p:Person)-[:AUTHORED]->(pub:Publication)
        WHERE (a.name CONTAINS 'Institute' OR a.name CONTAINS 'Department' OR a.name CONTAINS 'Group' 
               OR a.name CONTAINS 'Faculty' OR a.name = 'TU Wien')
        AND pub.abstract IS NOT NULL
        WITH a.name as i, collect(DISTINCT pub.id) as pubs, collect(pub.abstract) as abs
        WHERE size(pubs) > 2
        RETURN i, size(pubs) as pc, abs
        ORDER BY pc DESC
        LIMIT 50"""):
        inst_data[r['i']] = {'pc': r['pc'], 'abs': r['abs'][:10]}

    print(f"✓ Found {len(inst_data)} institutes\n")

    for r in s.run("""MATCH (a1:Affiliation)<-[:AFFILIATED_WITH]-(p1:Person)-[:AUTHORED]->(pub)
        MATCH (a2:Affiliation)<-[:AFFILIATED_WITH]-(p2:Person)-[:AUTHORED]->(pub)
        WHERE (a1.name CONTAINS 'Institute' OR a1.name CONTAINS 'Department' OR a1.name = 'TU Wien')
        AND (a2.name CONTAINS 'Institute' OR a2.name CONTAINS 'Department' OR a2.name = 'TU Wien')
        AND a1.name < a2.name AND pub.abstract IS NOT NULL
        WITH a1.name as i1, a2.name as i2, count(DISTINCT pub) as cc, 
             collect(DISTINCT pub.abstract)[0..5] as abs
        WHERE cc > 1
        RETURN i1, i2, cc, abs
        ORDER BY cc DESC"""):
        if r['i1'] in inst_data and r['i2'] in inst_data:
            collabs.append({'i1': r['i1'], 'i2': r['i2'], 'str': r['cc'], 'abs': r['abs']})

driver.close()
print(f"✓ Found {len(collabs)} collaborations\n")

# Classify topics
print("Classifying collaboration topics...")
for c in collabs:
    c['t'] = classify(" ".join(a for a in c['abs'] if a)[:1000])

# ============================================================================
# VIZ 1: TOP COLLABORATORS NETWORK (Simplified - top 20 institutes)
# ============================================================================
print("\n" + "="*80)
print("VIZ 1: TOP COLLABORATORS NETWORK (Simplified)")
print("="*80 + "\n")

# Get top institutes by collaboration degree
collab_degree = Counter()
for c in collabs:
    collab_degree[c['i1']] += c['str']
    collab_degree[c['i2']] += c['str']

top_insts = [i for i, _ in collab_degree.most_common(20)]
top_collabs = [c for c in collabs if c['i1'] in top_insts and c['i2'] in top_insts]

G_top = nx.Graph()
for i in top_insts:
    sn = i.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:40]
    G_top.add_node(i, size=inst_data[i]['pc'], label=sn)
for c in top_collabs:
    G_top.add_edge(c['i1'], c['i2'], weight=c['str'], topic=c['t'])

pos_top = nx.spring_layout(G_top, k=2, iterations=50, seed=42)

# Plotly
fig_top = go.Figure()
for topic in sorted(set(c['t'] for c in top_collabs)):
    ex, ey = [], []
    for c in top_collabs:
        if c['t'] == topic:
            x0, y0 = pos_top[c['i1']]; x1, y1 = pos_top[c['i2']]
            ex.extend([x0, x1, None]); ey.extend([y0, y1, None])
    if ex:
        ch = ASJC_COLORS.get(topic, '#CCC')
        r, g, b = int(ch[1:3], 16), int(ch[3:5], 16), int(ch[5:7], 16)
        fig_top.add_trace(go.Scatter(x=ex, y=ey, mode='lines', line=dict(width=2.5, color=f'rgba({r},{g},{b},0.6)'),
                                    hoverinfo='none', showlegend=True, name=topic, legendgroup=topic))

nx_t, ny_t, ns_t, nl_t, nc_t = [], [], [], [], []
for n in G_top.nodes():
    x, y = pos_top[n]; nx_t.append(x); ny_t.append(y)
    ns_t.append(np.sqrt(G_top.nodes[n]['size']) * 6)
    sn = n.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:35]
    nl_t.append(f"<b>{sn}</b><br>{G_top.nodes[n]['size']} pubs"); nc_t.append(G_top.degree(n))

fig_top.add_trace(go.Scatter(x=nx_t, y=ny_t, mode='markers+text', text=[n.split()[-1][:12] for n in G_top.nodes()],
    textposition="top center", hovertext=nl_t, marker=dict(size=ns_t, color=nc_t, colorscale='Viridis',
    showscale=True, line_width=2, line_color='white', colorbar=dict(title="Collaboration<br>Degree", thickness=15, len=0.7)),
    name='Institutes', showlegend=False))

fig_top.update_layout(title='<b>1. Top Research Collaborators at TU Wien</b><br><sub>Top 20 institutes by collaboration activity | Edge colors = research topics</sub>',
    showlegend=True, hovermode='closest', plot_bgcolor='#f8f9fa', height=800, width=1200, font=dict(size=10))

hp1 = Path(__file__).parent.parent / "artefacts" / "viz1_top_collaborators_network.html"
fig_top.write_html(str(hp1))
print(f"✓ Plotly HTML saved")

# Matplotlib PNG
fig_m1, ax1 = plt.subplots(figsize=(16, 12), dpi=150)
for c in top_collabs:
    x = [pos_top[c['i1']][0], pos_top[c['i2']][0]]; y = [pos_top[c['i1']][1], pos_top[c['i2']][1]]
    col = ASJC_COLORS.get(c['t'], '#CCC')
    ax1.plot(x, y, color=col, linewidth=c['str']*0.7, alpha=0.6, zorder=1)

ns_m1 = [G_top.nodes[n]['size'] * 18 for n in G_top.nodes()]
nc_m1 = [G_top.degree(n) for n in G_top.nodes()]
sc1 = ax1.scatter([pos_top[n][0] for n in G_top.nodes()], [pos_top[n][1] for n in G_top.nodes()],
                  s=ns_m1, c=nc_m1, cmap='viridis', alpha=0.8, edgecolors='white', linewidth=2.5, zorder=2)

for n in G_top.nodes():
    x, y = pos_top[n]; sn = n.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:22]
    ax1.text(x, y, sn, fontsize=8, ha='center', va='center', fontweight='bold', color='white',
           bbox=dict(boxstyle='round,pad=0.4', facecolor='#333', alpha=0.7, edgecolor='white', linewidth=1))

plt.colorbar(sc1, ax=ax1, label='Collaboration Degree (number of partners)', shrink=0.8)
lg1 = [plt.Line2D([0], [0], color=ASJC_COLORS.get(t, '#CCC'), linewidth=3, label=t) 
      for t in sorted(set(c['t'] for c in top_collabs))[:10]]
ax1.legend(handles=lg1, loc='upper left', fontsize=9, framealpha=0.95, ncol=2)
ax1.set_title('Top Research Collaborators at TU Wien\nNode size = Research volume | Edge width = Collaboration strength | Node color = Degree',
             fontsize=14, fontweight='bold', pad=20)
ax1.set_xlabel('Research Dimension 1', fontsize=11, fontweight='bold')
ax1.set_ylabel('Research Dimension 2', fontsize=11, fontweight='bold')
ax1.set_facecolor('#f8f9fa'); fig_m1.patch.set_facecolor('white'); ax1.grid(True, alpha=0.1, linestyle=':')
plt.tight_layout()
pp1 = Path(__file__).parent.parent / "artefacts" / "viz1_top_collaborators_network.png"
plt.savefig(str(pp1), dpi=150, bbox_inches='tight', facecolor='white'); plt.close()
print(f"✓ Matplotlib PNG saved\n")

# ============================================================================
# VIZ 2: INSTITUTE-TOPIC HEATMAP
# ============================================================================
print("="*80)
print("VIZ 2: INSTITUTE-TOPIC HEATMAP")
print("="*80 + "\n")

# Build matrix: institutes x topics
top_topics = [t for t, _ in Counter(c['t'] for c in collabs).most_common(15)]
heatmap_data = {}

for inst in inst_data:
    heatmap_data[inst] = {}
    for topic in top_topics:
        # Count collaborations involving this institute on this topic
        count = sum(c['str'] for c in collabs if (c['i1'] == inst or c['i2'] == inst) and c['t'] == topic)
        heatmap_data[inst][topic] = count

# Convert to DataFrame
df_heat = pd.DataFrame(heatmap_data).T
df_heat = df_heat[top_topics]

# Keep only institutes with significant collaboration
df_heat_filtered = df_heat[(df_heat.sum(axis=1) > 5)].sort_values(by=top_topics, ascending=False).head(20)

# Plotly heatmap
fig_heat = go.Figure(data=go.Heatmap(
    z=df_heat_filtered.values,
    x=[t.replace(' & ', '<br>& ') for t in df_heat_filtered.columns],
    y=[i.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:35] for i in df_heat_filtered.index],
    colorscale='YlOrRd',
    hovertemplate='<b>%{y}</b><br>%{x}<br>Collaboration strength: %{z}<extra></extra>',
))

fig_heat.update_layout(
    title='<b>2. Institute-Topic Specialization Matrix</b><br><sub>Shows which institutes collaborate on which research topics</sub>',
    xaxis_title='Research Topic', yaxis_title='Institute',
    height=800, width=1400, font=dict(size=10),
)

hp2 = Path(__file__).parent.parent / "artefacts" / "viz2_institute_topic_heatmap.html"
fig_heat.write_html(str(hp2))
print(f"✓ Plotly HTML saved")

# Matplotlib heatmap
fig_m2, ax2 = plt.subplots(figsize=(16, 12), dpi=150)
sns.heatmap(df_heat_filtered, cmap='YlOrRd', annot=True, fmt='g', cbar_kws={'label': 'Collaboration Strength'},
            ax=ax2, linewidths=0.5, linecolor='white')
ax2.set_title('Institute-Topic Specialization Matrix\nShows collaborative focus of each TU Wien institute',
             fontsize=14, fontweight='bold', pad=20)
ax2.set_xlabel('Research Topic', fontsize=11, fontweight='bold')
ax2.set_ylabel('Institute', fontsize=11, fontweight='bold')
plt.tight_layout()
pp2 = Path(__file__).parent.parent / "artefacts" / "viz2_institute_topic_heatmap.png"
plt.savefig(str(pp2), dpi=150, bbox_inches='tight', facecolor='white'); plt.close()
print(f"✓ Matplotlib PNG saved\n")

# ============================================================================
# VIZ 3: TOPIC-SPECIFIC NETWORKS (top 4 topics)
# ============================================================================
print("="*80)
print("VIZ 3: TOPIC-SPECIFIC NETWORKS")
print("="*80 + "\n")

# Get top 4 topics by collaboration count
top_4_topics = [t for t, _ in Counter(c['t'] for c in collabs).most_common(4)]

for topic_idx, topic in enumerate(top_4_topics, 1):
    topic_collabs = [c for c in collabs if c['t'] == topic]
    topic_insts = set()
    for c in topic_collabs:
        topic_insts.add(c['i1'])
        topic_insts.add(c['i2'])
    
    # Build topic-specific network
    G_topic = nx.Graph()
    for i in topic_insts:
        sn = i.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:40]
        G_topic.add_node(i, size=inst_data[i]['pc'], label=sn)
    for c in topic_collabs:
        G_topic.add_edge(c['i1'], c['i2'], weight=c['str'])
    
    pos_topic = nx.spring_layout(G_topic, k=2, iterations=50, seed=42)
    
    # Plotly
    fig_topic = go.Figure()
    
    # Edges
    edge_x, edge_y = [], []
    edge_widths = []
    for c in topic_collabs:
        x0, y0 = pos_topic[c['i1']]; x1, y1 = pos_topic[c['i2']]
        edge_x.extend([x0, x1, None]); edge_y.extend([y0, y1, None])
        edge_widths.append(c['str'])
    
    avg_width = np.mean(edge_widths) if edge_widths else 1
    color_hex = ASJC_COLORS.get(topic, '#999')
    r, g, b = int(color_hex[1:3], 16), int(color_hex[3:5], 16), int(color_hex[5:7], 16)
    
    fig_topic.add_trace(go.Scatter(
        x=edge_x, y=edge_y, mode='lines',
        line=dict(width=3, color=f'rgba({r},{g},{b},0.6)'),
        hoverinfo='none', showlegend=False
    ))
    
    # Nodes
    nx_t, ny_t, ns_t, nl_t = [], [], [], []
    for n in G_topic.nodes():
        x, y = pos_topic[n]; nx_t.append(x); ny_t.append(y)
        ns_t.append(np.sqrt(G_topic.nodes[n]['size']) * 8)
        sn = n.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:35]
        nl_t.append(f"<b>{sn}</b><br>{G_topic.nodes[n]['size']} pubs")
    
    fig_topic.add_trace(go.Scatter(
        x=nx_t, y=ny_t, mode='markers+text', 
        text=[n.split()[-1][:12] for n in G_topic.nodes()],
        textposition="top center", hovertext=nl_t,
        marker=dict(size=ns_t, color=f'rgba({r},{g},{b},0.8)', 
                   line_width=2, line_color='white'),
        showlegend=False
    ))
    
    fig_topic.update_layout(
        title=f'<b>3.{topic_idx}. {topic} Collaboration Network</b><br><sub>{len(topic_insts)} institutes | {len(topic_collabs)} collaborations</sub>',
        showlegend=False, hovermode='closest', plot_bgcolor='#f8f9fa',
        height=700, width=1000, font=dict(size=10)
    )
    
    hp3 = Path(__file__).parent.parent / "artefacts" / f"viz3_{topic_idx}_{topic.replace(' & ', '_').replace(' ', '_').lower()}_network.html"
    fig_topic.write_html(str(hp3))
    
    # Matplotlib
    fig_m3, ax3 = plt.subplots(figsize=(14, 10), dpi=150)
    mpl_color = (r/255, g/255, b/255, 0.6)
    for c in topic_collabs:
        x = [pos_topic[c['i1']][0], pos_topic[c['i2']][0]]; y = [pos_topic[c['i1']][1], pos_topic[c['i2']][1]]
        ax3.plot(x, y, color=mpl_color, linewidth=c['str']*1.5, zorder=1)

    ns_m3 = [G_topic.nodes[n]['size'] * 20 for n in G_topic.nodes()]
    mpl_color_node = (r/255, g/255, b/255, 0.8)
    ax3.scatter([pos_topic[n][0] for n in G_topic.nodes()], [pos_topic[n][1] for n in G_topic.nodes()],
               s=ns_m3, color=[mpl_color_node]*len(list(G_topic.nodes())), edgecolors='white', linewidth=2, zorder=2)
    
    for n in G_topic.nodes():
        x, y = pos_topic[n]; sn = n.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:20]
        ax3.text(x, y, sn, fontsize=8, ha='center', va='center', fontweight='bold', color='white',
               bbox=dict(boxstyle='round,pad=0.3', facecolor='#333', alpha=0.7, edgecolor='white'))
    
    ax3.set_title(f'{topic} Collaboration Network at TU Wien\n{len(topic_insts)} institutes collaborating on {len(topic_collabs)} joint projects',
                 fontsize=13, fontweight='bold', pad=20)
    ax3.set_xlabel('Research Space Dimension 1', fontsize=10, fontweight='bold')
    ax3.set_ylabel('Research Space Dimension 2', fontsize=10, fontweight='bold')
    ax3.set_facecolor('#f8f9fa'); fig_m3.patch.set_facecolor('white'); ax3.grid(True, alpha=0.1, linestyle=':')
    plt.tight_layout()
    
    pp3 = Path(__file__).parent.parent / "artefacts" / f"viz3_{topic_idx}_{topic.replace(' & ', '_').replace(' ', '_').lower()}_network.png"
    plt.savefig(str(pp3), dpi=150, bbox_inches='tight', facecolor='white'); plt.close()
    print(f"✓ {topic} ({len(topic_insts)} institutes, {len(topic_collabs)} collaborations)")

print("\n" + "="*80)
print("✅ ALL 3 MODULAR VISUALIZATIONS COMPLETE!")
print("="*80)
