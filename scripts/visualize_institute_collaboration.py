"""Institute Collaboration Network - for thesis"""
import numpy as np
from pathlib import Path
from typing import Dict, List, Tuple
from neo4j import GraphDatabase
from sentence_transformers import SentenceTransformer
import networkx as nx
import plotly.graph_objects as go
import matplotlib.pyplot as plt
import warnings
warnings.filterwarnings('ignore')

NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD = "bolt://localhost:7687", "neo4j", "12345678"
EMBED_MODEL = "all-MiniLM-L6-v2"

ASJC_COLORS = {
    'Neural Networks & AI': '#FF6B6B', 'Quantum & Symbolic Computing': '#6C5CE7',
    'Algorithms & Data Structures': '#4ECDC4', 'Computational Methods': '#45B7D1',
    'Mathematics': '#FFA07A', 'Photonics & Optics': '#FFD93D', 'Quantum Physics': '#A8E6CF',
    'Materials Science': '#FFB3BA', 'Condensed Matter': '#C7CEEA', 'Organic Chemistry': '#FFDAB9',
    'Catalysis & Processes': '#FFD3B6', 'Computational Chemistry': '#B5EAD7',
    'Civil Engineering': '#FF8B94', 'Mechanical Engineering': '#DDA15E',
    'Chemical Engineering': '#BC6C25', 'Electrical Engineering': '#8ECAE6',
    'Geosciences': '#219EBC', 'Environmental Science': '#52B788',
    'Molecular Biology': '#D62828', 'Biomedical': '#F77F00', 'Multidisciplinary': '#CCCCCC',
}

ASJC_DESC = {k: v for k, v in {
    'Neural Networks & AI': 'neural networks deep learning machine learning artificial intelligence convolutional',
    'Quantum & Symbolic Computing': 'quantum computing datalog logic programming reasoning semantic web',
    'Algorithms & Data Structures': 'algorithms data structures optimization graph theory',
    'Computational Methods': 'finite element numerical simulation computational fluid dynamics',
    'Mathematics': 'mathematics optimization calculus numerical analysis linear algebra',
    'Photonics & Optics': 'photonics optics laser electromagnetic optical',
    'Quantum Physics': 'quantum mechanics entanglement field theory particle',
    'Materials Science': 'materials nanotechnology nanostructures graphene',
    'Condensed Matter': 'condensed matter superconductivity magnetism electronic',
    'Organic Chemistry': 'organic chemistry synthesis reaction mechanism',
    'Catalysis & Processes': 'catalysis catalyst chemical reactions polymerization',
    'Computational Chemistry': 'density functional theory dft quantum chemistry molecular dynamics',
    'Civil Engineering': 'civil engineering construction structural infrastructure',
    'Mechanical Engineering': 'mechanical engineering engines turbines dynamics',
    'Chemical Engineering': 'chemical engineering reactor separation',
    'Electrical Engineering': 'electrical engineering circuits power electronics',
    'Geosciences': 'geodesy geoinformation surveying mapping geology',
    'Environmental Science': 'environmental sustainability ecology climate',
    'Molecular Biology': 'molecular biology genetics genomics protein',
    'Biomedical': 'biomedical medical drug biochemistry',
    'Multidisciplinary': 'interdisciplinary systems network',
}.items()}

print("Loading model...");embedding_model = SentenceTransformer(EMBED_MODEL)
asjc_emb = {cat: embedding_model.encode(desc, convert_to_tensor=False) for cat, desc in ASJC_DESC.items()}

def classify(abstract):
    if not abstract or len(abstract.strip()) < 50: return "Multidisciplinary"
    try:
        emb = embedding_model.encode(abstract[:500], convert_to_tensor=False)
        return max(ASJC_DESC.keys(), key=lambda c: np.dot(emb, asjc_emb[c]) / (np.linalg.norm(emb) * np.linalg.norm(asjc_emb[c]) + 1e-8))
    except: return "Multidisciplinary"

print("Fetching data..."); driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
inst_data, collabs = {}, []

with driver.session() as s:
    for r in s.run("MATCH (a:Affiliation)<-[:AFFILIATED_WITH]-(p:Person)-[:AUTHORED]->(pub:Publication) WHERE (a.name CONTAINS 'Institute' OR a.name CONTAINS 'Department' OR a.name CONTAINS 'Group' OR a.name CONTAINS 'Faculty' OR a.name = 'TU Wien') AND pub.abstract IS NOT NULL WITH a.name as i, collect(DISTINCT pub.id) as pubs, collect(pub.abstract) as abs WHERE size(pubs) > 2 RETURN i, size(pubs) as pc, abs ORDER BY pc DESC LIMIT 50"):
        inst_data[r['i']] = {'pc': r['pc'], 'abs': r['abs'][:10]}
    print(f"Institutes: {len(inst_data)}")
    
    for r in s.run("MATCH (a1:Affiliation)<-[:AFFILIATED_WITH]-(p1:Person)-[:AUTHORED]->(pub) MATCH (a2:Affiliation)<-[:AFFILIATED_WITH]-(p2:Person)-[:AUTHORED]->(pub) WHERE (a1.name CONTAINS 'Institute' OR a1.name CONTAINS 'Department' OR a1.name = 'TU Wien') AND (a2.name CONTAINS 'Institute' OR a2.name CONTAINS 'Department' OR a2.name = 'TU Wien') AND a1.name < a2.name AND pub.abstract IS NOT NULL WITH a1.name as i1, a2.name as i2, count(DISTINCT pub) as cc, collect(DISTINCT pub.abstract)[0..5] as abs WHERE cc > 1 RETURN i1, i2, cc, abs ORDER BY cc DESC"):
        if r['i1'] in inst_data and r['i2'] in inst_data:
            collabs.append({'i1': r['i1'], 'i2': r['i2'], 'str': r['cc'], 'abs': r['abs']})

driver.close(); print(f"Collaborations: {len(collabs)}\n")

for c in collabs: c['t'] = classify(" ".join(a for a in c['abs'] if a)[:1000])

G = nx.Graph()
for i, d in inst_data.items():
    sn = i.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:40]
    G.add_node(i, size=d['pc'], label=sn)
for c in collabs: G.add_edge(c['i1'], c['i2'], weight=c['str'], topic=c['t'])

print(f"Network: {G.number_of_nodes()} nodes, {G.number_of_edges()} edges\nComputing layout...\n")
pos = nx.spring_layout(G, k=2, iterations=50, seed=42)

fig = go.Figure()
for topic in sorted(set(c['t'] for c in collabs)):
    ex, ey = [], []
    for c in collabs:
        if c['t'] == topic:
            x0, y0 = pos[c['i1']]; x1, y1 = pos[c['i2']]
            ex.extend([x0, x1, None]); ey.extend([y0, y1, None])
    if ex:
        ch = ASJC_COLORS.get(topic, '#CCC')
        r, g, b = int(ch[1:3], 16), int(ch[3:5], 16), int(ch[5:7], 16)
        fig.add_trace(go.Scatter(x=ex, y=ey, mode='lines', line=dict(width=2, color=f'rgba({r},{g},{b},0.5)'),
                                hoverinfo='none', showlegend=True, name=topic, legendgroup=topic))

nx, ny, ns, nl, nc = [], [], [], [], []
for n in G.nodes():
    x, y = pos[n]; nx.append(x); ny.append(y)
    ns.append(np.sqrt(G.nodes[n]['size']) * 5)
    sn = n.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:35]
    nl.append(f"{sn}<br>({G.nodes[n]['size']} pubs)"); nc.append(G.degree(n))

fig.add_trace(go.Scatter(x=nx, y=ny, mode='markers+text', text=[n.split()[-1][:15] for n in G.nodes()],
    textposition="top center", hovertext=nl, marker=dict(size=ns, color=nc, colorscale='Viridis',
    showscale=True, line_width=2, line_color='white',
    colorbar=dict(title="Collab.<br>Intensity", thickness=15, len=0.7)), name='Institutes', showlegend=False))

fig.update_layout(title='<b>TU Wien Institute Collaboration Network</b><br><sub>Size=capacity | Edges=collaborations by topic</sub>',
    showlegend=True, hovermode='closest', plot_bgcolor='#f8f9fa', height=900, width=1400, font=dict(size=11))

hp = Path(__file__).parent.parent / "artefacts" / "institute_collaboration_network.html"
fig.write_html(str(hp)); print(f"✓ Interactive HTML")

fig_m, ax = plt.subplots(figsize=(18, 14), dpi=150)
for c in collabs:
    x = [pos[c['i1']][0], pos[c['i2']][0]]; y = [pos[c['i1']][1], pos[c['i2']][1]]
    col = ASJC_COLORS.get(c['t'], '#CCC')
    ax.plot(x, y, color=col, linewidth=c['str']*0.5, alpha=0.5, zorder=1)

ns_m = [G.nodes[n]['size'] * 15 for n in G.nodes()]
nc_m = [G.degree(n) for n in G.nodes()]
sc = ax.scatter([pos[n][0] for n in G.nodes()], [pos[n][1] for n in G.nodes()],
               s=ns_m, c=nc_m, cmap='viridis', alpha=0.7, edgecolors='white', linewidth=2, zorder=2)

for n in G.nodes():
    x, y = pos[n]; sn = n.replace('TU Wien', 'TU').replace('Institute', 'I.').replace('Department', 'D.')[:25]
    ax.text(x, y, sn, fontsize=7, ha='center', va='center', fontweight='bold', color='white',
           bbox=dict(boxstyle='round,pad=0.3', facecolor='black', alpha=0.5, edgecolor='none'))

plt.colorbar(sc, ax=ax, label='Collaboration Intensity')
lg = [plt.Line2D([0], [0], color=ASJC_COLORS.get(t, '#CCC'), linewidth=3, label=t) 
     for t in sorted(set(c['t'] for c in collabs))[:12]]
ax.legend(handles=lg, loc='upper left', fontsize=9, framealpha=0.95, ncol=2)
ax.set_title('TU Wien Institute Collaboration Network\nNode size=Publications | Edge color=Research topic | Node color=Collaboration Intensity',
            fontsize=16, fontweight='bold', pad=20)
ax.set_xlabel('Research Space Dimension 1', fontsize=12, fontweight='bold')
ax.set_ylabel('Research Space Dimension 2', fontsize=12, fontweight='bold')
ax.set_facecolor('#f8f9fa'); fig_m.patch.set_facecolor('white'); ax.grid(True, alpha=0.1, linestyle=':')
plt.tight_layout()
pp = Path(__file__).parent.parent / "artefacts" / "institute_collaboration_network.png"
plt.savefig(str(pp), dpi=150, bbox_inches='tight', facecolor='white'); plt.close(); print(f"✓ Publication PNG\n✅ COMPLETE")
