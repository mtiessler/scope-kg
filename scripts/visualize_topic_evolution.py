"""
Topic Evolution Visualization: Research trends over time (2018-2025)
Generates interactive HTML and PNG charts showing how research areas evolve.
"""

import json
from pathlib import Path
from typing import Dict, List, Tuple
from neo4j import GraphDatabase
import plotly.graph_objects as go
import plotly.io as pio
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

NEO4J_URI = "bolt://localhost:7687"
NEO4J_USER = "neo4j"
NEO4J_PASSWORD = "12345678"

TOPICS_OF_INTEREST = [
    "machine learning",
    "artificial intelligence",
    "semantics",
    "chemistry",
    "density functional theory",
    "general physics and astronomy",
    "general materials science",
    "controlled study",
]


def fetch_topic_evolution() -> Dict[str, List[Tuple[int, int]]]:
    """
    Query Neo4j for publication counts by topic and year.
    Returns: {topic_name: [(year, count), ...]}
    """
    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
    
    topic_evolution = {}
    
    with driver.session() as session:
        for topic in TOPICS_OF_INTEREST:
            result = session.run("""
                MATCH (p:Publication)-[:PUBLICATION_HAS_KEYWORD]->(k:Keyword)
                WHERE k.keyword = $topic AND p.year IS NOT NULL AND p.year <> ""
                WITH p.year AS year, count(p) AS count
                RETURN year, count
                ORDER BY year
            """, topic=topic)
            
            data = []
            for record in result:
                try:
                    year = int(record['year'])
                    count = record['count']
                    data.append((year, count))
                except (ValueError, TypeError):
                    continue
            
            if data:
                topic_evolution[topic] = data
                print(f"✓ {topic}: {len(data)} years of data")
    
    driver.close()
    return topic_evolution


def create_plotly_viz(topic_evolution: Dict[str, List[Tuple[int, int]]]) -> go.Figure:
    """Create interactive Plotly line chart with publication trends."""
    
    fig = go.Figure()
    
    # Color palette for topics
    colors = [
        "#FF6B6B",  # red
        "#4ECDC4",  # teal
        "#45B7D1",  # blue
        "#FFA07A",  # salmon
        "#98D8C8",  # mint
        "#6C5CE7",  # purple
        "#00B894",  # green
        "#FDCB6E",  # yellow
    ]
    
    for idx, (topic, data) in enumerate(sorted(topic_evolution.items())):
        if not data:
            continue
        
        years = [d[0] for d in data]
        counts = [d[1] for d in data]
        
        fig.add_trace(go.Scatter(
            x=years,
            y=counts,
            mode='lines+markers',
            name=topic.title(),
            line=dict(color=colors[idx % len(colors)], width=3),
            marker=dict(size=8),
            hovertemplate='<b>%{fullData.name}</b><br>Year: %{x}<br>Publications: %{y}<extra></extra>',
        ))
    
    fig.update_layout(
        title={
            'text': '<b>Research Topic Evolution at TU Wien (2018–2025)</b>',
            'font': {'size': 24, 'color': '#1a1a2e'},
            'x': 0.5,
            'xanchor': 'center',
        },
        xaxis_title='Year',
        yaxis_title='Number of Publications',
        hovermode='x unified',
        template='plotly_white',
        font=dict(family='Arial, sans-serif', size=12),
        plot_bgcolor='#f8f9fa',
        paper_bgcolor='white',
        height=600,
        width=1200,
        legend=dict(
            x=1.02,
            y=1,
            xanchor='left',
            yanchor='top',
            bgcolor='rgba(255, 255, 255, 0.8)',
            bordercolor='#ddd',
            borderwidth=1,
        ),
        margin=dict(l=80, r=200, t=100, b=80),
        xaxis=dict(showgrid=True, gridwidth=1, gridcolor='#e0e0e0'),
        yaxis=dict(showgrid=True, gridwidth=1, gridcolor='#e0e0e0'),
    )
    
    return fig


def create_matplotlib_png(topic_evolution: Dict[str, List[Tuple[int, int]]]) -> str:
    """Create PNG chart using matplotlib for thesis inclusion."""
    
    # Color palette
    colors = [
        "#FF6B6B", "#4ECDC4", "#45B7D1", "#FFA07A",
        "#98D8C8", "#6C5CE7", "#00B894", "#FDCB6E",
    ]
    
    fig, ax = plt.subplots(figsize=(14, 7), dpi=150)
    
    for idx, (topic, data) in enumerate(sorted(topic_evolution.items())):
        if not data:
            continue
        
        years = [d[0] for d in data]
        counts = [d[1] for d in data]
        
        ax.plot(
            years,
            counts,
            marker='o',
            markersize=8,
            linewidth=2.5,
            label=topic.title(),
            color=colors[idx % len(colors)],
        )
    
    ax.set_xlabel('Year', fontsize=14, fontweight='bold')
    ax.set_ylabel('Number of Publications', fontsize=14, fontweight='bold')
    ax.set_title('Research Topic Evolution at TU Wien (2018–2025)', fontsize=16, fontweight='bold', pad=20)
    
    ax.grid(True, alpha=0.3, linestyle='--', linewidth=0.7)
    ax.legend(loc='upper left', fontsize=11, framealpha=0.95, edgecolor='#ddd')
    
    ax.set_facecolor('#f8f9fa')
    fig.patch.set_facecolor('white')
    
    # Set x-axis to show all years
    years_all = set()
    for data in topic_evolution.values():
        years_all.update([d[0] for d in data])
    ax.set_xticks(sorted(years_all))
    
    plt.tight_layout()
    
    # Save PNG
    png_path = Path(__file__).parent.parent / "artefacts" / "topic_evolution.png"
    png_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(str(png_path), dpi=150, bbox_inches='tight', facecolor='white')
    plt.close()
    
    return str(png_path)


def save_html(fig: go.Figure, output_dir: Path = None):
    """Save interactive HTML chart."""
    
    if output_dir is None:
        output_dir = Path(__file__).parent.parent / "artefacts"
    
    output_dir.mkdir(parents=True, exist_ok=True)
    
    html_path = output_dir / "topic_evolution.html"
    fig.write_html(str(html_path))
    
    return str(html_path)


def main():
    print("📊 Generating Topic Evolution Visualization...\n")
    
    # Fetch data from Neo4j
    print("Querying Neo4j...")
    topic_evolution = fetch_topic_evolution()
    
    if not topic_evolution:
        print("✗ No data found. Ensure Neo4j is running and data is loaded.")
        return
    
    # Create visualizations
    print("\nCreating visualizations...")
    
    # Plotly HTML
    fig = create_plotly_viz(topic_evolution)
    html_path = save_html(fig)
    print(f"✓ Saved interactive chart: {html_path}")
    
    # Matplotlib PNG (for thesis)
    png_path = create_matplotlib_png(topic_evolution)
    print(f"✓ Saved static chart for thesis: {png_path}")
    
    print("\n✅ Topic Evolution visualization complete!")
    print(f"\n📈 Interactive: {html_path}")
    print(f"📄 For thesis: {png_path}")


if __name__ == "__main__":
    main()
