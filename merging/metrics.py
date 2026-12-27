class FunnelMetrics:
    def __init__(self):
        self.strategy_name = ""
        self.strategy_description = ""

        self.total_time = 0.0
        self.person_merge_time = 0.0
        self.node_export_time = 0.0
        self.rel_export_time = 0.0

        self.persons_before_merge = 0
        self.persons_after_merge = 0
        self.persons_merged_by_orcid = 0
        self.persons_merged_by_email = 0
        self.persons_merged_by_name = 0
        self.persons_lazy_candidates = 0
        self.persons_removed_by_orcid = 0
        self.persons_removed_by_email = 0
        self.persons_removed_by_name = 0
        self.persons_removed_postpass = 0
        self.persons_removed_phase4_attach = 0
        self.persons_removed_overrides = 0
        self.persons_removed_other = 0

        self.node_counts = {}
        self.rel_counts = {}

        self.sources_processed = 0
        self.nodes_with_provenance = 0
        self.rels_with_provenance = 0

        self.orcid_coverage = 0.0
        self.merge_reduction_rate = 0.0
        self.precision_estimate = 0.0

    def to_dict(self):
        return dict(self.__dict__)
