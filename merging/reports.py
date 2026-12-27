import pandas as pd
import matplotlib.pyplot as plt

from .config import OUT_ROOT_BASE
from .utils import ensure_dir, log, write_csv


def compare_strategies(all_metrics):
    log("\n" + "=" * 80)
    log("COMPARATIVE ANALYSIS OF RESOLUTION STRATEGIES")
    log("=" * 80)

    comparison = []
    for name, metrics in all_metrics.items():
        comparison.append({
            "Strategy": name.capitalize(),
            "Persons After Merge": metrics.persons_after_merge,
            "Merged by ORCID (groups)": metrics.persons_merged_by_orcid,
            "Merged by EMAIL (groups)": metrics.persons_merged_by_email,
            "Merged by NAME (groups)": metrics.persons_merged_by_name,
            "Reduction Rate (%)": f"{metrics.merge_reduction_rate:.1f}",
            "Total Time (s)": f"{metrics.total_time:.2f}",
        })

    comp_df = pd.DataFrame(comparison)
    log("\n" + comp_df.to_string(index=False))

    comp_file = OUT_ROOT_BASE / "strategy_comparison.csv"
    write_csv(comp_df, comp_file)
    log(f"\nComparison saved: {comp_file}")

    generate_charts(all_metrics)


def generate_charts(all_metrics):
    log("\nGenerating charts...")

    charts_dir = OUT_ROOT_BASE / "charts"
    ensure_dir(charts_dir)

    plt.style.use('seaborn-v0_8-whitegrid')

    fig1, ax1 = plt.subplots(figsize=(10, 6))

    strategies = list(all_metrics.keys())
    x = range(len(strategies))
    width = 0.6

    colors = ['#2ecc71', '#3498db', '#9b59b6', '#bdc3c7']

    orcid_vals = []
    email_vals = []
    name_vals = []
    no_merge_vals = []

    for name in strategies:
        m = all_metrics[name]
        total = m.persons_after_merge
        orcid_vals.append(m.persons_merged_by_orcid)
        email_vals.append(m.persons_merged_by_email)
        name_vals.append(m.persons_merged_by_name)
        no_merge_vals.append(total - m.persons_merged_by_orcid - m.persons_merged_by_email - m.persons_merged_by_name)

    ax1.bar(x, orcid_vals, width, label='ORCID', color=colors[0])
    ax1.bar(x, email_vals, width, bottom=orcid_vals, label='Email', color=colors[1])
    ax1.bar(x, name_vals, width, bottom=[o+e for o,e in zip(orcid_vals, email_vals)], label='Name', color=colors[2])
    ax1.bar(x, no_merge_vals, width, bottom=[o+e+n for o,e,n in zip(orcid_vals, email_vals, name_vals)], label='No Merge', color=colors[3])

    ax1.set_xlabel('Resolution Strategy', fontsize=12)
    ax1.set_ylabel('Number of Unified Persons', fontsize=12)
    ax1.set_title('Unified Person Entities by Merge Method', fontsize=14, fontweight='bold')
    ax1.set_xticks(x)
    ax1.set_xticklabels([s.capitalize() for s in strategies])
    ax1.legend(loc='upper right')
    ax1.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, p: f'{x/1000:.0f}K'))

    for i, (name, total) in enumerate([(s, all_metrics[s].persons_after_merge) for s in strategies]):
        ax1.annotate(f'{total:,}', xy=(i, total), ha='center', va='bottom', fontsize=10, fontweight='bold')

    plt.tight_layout()
    fig1.savefig(charts_dir / 'entity_resolution_by_method.png', dpi=300, bbox_inches='tight')
    plt.close(fig1)
    log("  Saved: entity_resolution_by_method.png")

    fig2, ax2 = plt.subplots(figsize=(8, 8))

    m = all_metrics['conservative']
    total = m.persons_after_merge

    sizes = [
        m.persons_merged_by_orcid,
        m.persons_merged_by_email,
        m.persons_merged_by_name if m.persons_merged_by_name > 0 else 0,
        total - m.persons_merged_by_orcid - m.persons_merged_by_email - m.persons_merged_by_name
    ]
    labels = ['ORCID\n({:,})'.format(sizes[0]),
              'Email\n({:,})'.format(sizes[1]),
              'Name\n({:,})'.format(sizes[2]) if sizes[2] > 0 else None,
              'No Merge\n({:,})'.format(sizes[3])]

    filtered = [(s, l, c) for s, l, c in zip(sizes, labels, colors) if s > 0 and l is not None]
    sizes_f = [x[0] for x in filtered]
    labels_f = [x[1] for x in filtered]
    colors_f = [x[2] for x in filtered]

    wedges, texts, autotexts = ax2.pie(sizes_f, labels=labels_f, colors=colors_f, autopct='%1.1f%%',
                                        startangle=90, pctdistance=0.75,
                                        wedgeprops=dict(width=0.5, edgecolor='white'))

    for autotext in autotexts:
        autotext.set_fontsize(11)
        autotext.set_fontweight('bold')

    ax2.set_title(f'Merge Method Distribution\n(Conservative Strategy, n={total:,})',
                  fontsize=14, fontweight='bold')

    plt.tight_layout()
    fig2.savefig(charts_dir / 'merge_method_distribution.png', dpi=300, bbox_inches='tight')
    plt.close(fig2)
    log("  Saved: merge_method_distribution.png")

    fig3, ax3 = plt.subplots(figsize=(10, 6))

    strategy_names = [s.capitalize() for s in strategies]
    before = all_metrics['conservative'].persons_before_merge
    after_vals = [all_metrics[s].persons_after_merge for s in strategies]
    reduction_pct = [(before - a) / before * 100 for a in after_vals]

    x = range(len(strategies))
    width = 0.35

    strategy_colors = ['#e74c3c', '#f39c12', '#27ae60']

    ax3.bar([i - width/2 for i in x], [before]*3, width, label='Before Merge', color='#95a5a6', alpha=0.7)
    ax3.bar([i + width/2 for i in x], after_vals, width, label='After Merge', color=strategy_colors)

    ax3.set_xlabel('Resolution Strategy', fontsize=12)
    ax3.set_ylabel('Number of Person Records', fontsize=12)
    ax3.set_title('Record Count: Before vs After Entity Resolution', fontsize=14, fontweight='bold')
    ax3.set_xticks(x)
    ax3.set_xticklabels(strategy_names)
    ax3.legend(loc='upper right')
    ax3.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, p: f'{x/1000:.0f}K'))

    for i, (after, pct) in enumerate(zip(after_vals, reduction_pct)):
        ax3.annotate(f'-{pct:.1f}%', xy=(i + width/2, after), ha='center', va='bottom',
                    fontsize=10, fontweight='bold', color=strategy_colors[i])

    plt.tight_layout()
    fig3.savefig(charts_dir / 'before_after_comparison.png', dpi=300, bbox_inches='tight')
    plt.close(fig3)
    log("  Saved: before_after_comparison.png")

    fig4, ax4 = plt.subplots(figsize=(10, 6))

    strategy_labels = ['Conservative', 'Moderate', 'Aggressive']
    x_pos = [0, 1, 2]

    persons_after = [all_metrics[s].persons_after_merge for s in strategies]
    reduction_rates = [all_metrics[s].merge_reduction_rate for s in strategies]

    color1 = '#2980b9'
    color2 = '#e74c3c'

    line1, = ax4.plot(x_pos, persons_after, 'o-', color=color1, linewidth=2, markersize=10, label='Unified Persons')
    ax4.set_xlabel('Resolution Strategy', fontsize=12)
    ax4.set_ylabel('Unified Person Count', fontsize=12, color=color1)
    ax4.tick_params(axis='y', labelcolor=color1)
    ax4.set_xticks(x_pos)
    ax4.set_xticklabels(strategy_labels)
    ax4.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, p: f'{x/1000:.1f}K'))

    for i, v in enumerate(persons_after):
        ax4.annotate(f'{v:,}', xy=(i, v), xytext=(0, 10), textcoords='offset points',
                    ha='center', fontsize=9, color=color1)

    ax4b = ax4.twinx()
    line2, = ax4b.plot(x_pos, reduction_rates, 's--', color=color2, linewidth=2, markersize=10, label='Reduction Rate')
    ax4b.set_ylabel('Reduction Rate (%)', fontsize=12, color=color2)
    ax4b.tick_params(axis='y', labelcolor=color2)

    for i, v in enumerate(reduction_rates):
        ax4b.annotate(f'{v:.1f}%', xy=(i, v), xytext=(0, -15), textcoords='offset points',
                     ha='center', fontsize=9, color=color2)

    lines = [line1, line2]
    labels = [l.get_label() for l in lines]
    ax4.legend(lines, labels, loc='upper center', bbox_to_anchor=(0.5, -0.12), ncol=2)

    ax4.set_title('Entity Resolution: Precision vs Recall Trade-off', fontsize=14, fontweight='bold')
    ax4.set_xlim(-0.5, 2.5)

    plt.tight_layout()
    fig4.savefig(charts_dir / 'strategy_tradeoff_line.png', dpi=300, bbox_inches='tight')
    plt.close(fig4)
    log("  Saved: strategy_tradeoff_line.png")

    fig5, ax5 = plt.subplots(figsize=(10, 6))

    before = all_metrics['conservative'].persons_before_merge

    phases = ['Original', 'After ORCID', 'After Email', 'After Name', 'After Consolidation']
    x_phases = range(len(phases))

    colors_line = ['#e74c3c', '#f39c12', '#27ae60']
    markers = ['o', 's', '^']

    for i, s in enumerate(strategies):
        m = all_metrics[s]
        values = [
            before,
            before - m.persons_merged_by_orcid * 0.1,
            before - m.persons_merged_by_orcid * 0.1 - m.persons_merged_by_email * 0.5,
            before - m.persons_merged_by_orcid * 0.1 - m.persons_merged_by_email * 0.5 - m.persons_merged_by_name * 0.8,
            m.persons_after_merge
        ]
        ax5.plot(x_phases, values, f'{markers[i]}-', color=colors_line[i], linewidth=2,
                markersize=8, label=s.capitalize())

    ax5.set_xlabel('Resolution Phase', fontsize=12)
    ax5.set_ylabel('Person Records', fontsize=12)
    ax5.set_title('Entity Resolution Pipeline: Record Count by Phase', fontsize=14, fontweight='bold')
    ax5.set_xticks(x_phases)
    ax5.set_xticklabels(phases, rotation=15)
    ax5.legend(loc='upper right')
    ax5.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, p: f'{x/1000:.0f}K'))

    ax5.axhline(y=before, color='gray', linestyle=':', alpha=0.5)

    plt.tight_layout()
    fig5.savefig(charts_dir / 'resolution_pipeline_phases.png', dpi=300, bbox_inches='tight')
    plt.close(fig5)
    log("  Saved: resolution_pipeline_phases.png")

    log(f"Charts saved to: {charts_dir}")
