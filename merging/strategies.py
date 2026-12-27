import os as _os


def _env_threshold(default: float) -> float:
    """Allow a sweep to override the fuzzy name threshold without editing code.

    Set MERGING_NAME_THRESHOLD to run a sensitivity analysis over theta.
    Unset or unparsable values fall back to the committed default.
    """
    raw = (_os.getenv("MERGING_NAME_THRESHOLD") or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


class ResolutionStrategy:
    def __init__(
        self,
        name,
        description,
        use_orcid=True,
        use_email=True,
        use_name_matching=False,
        name_threshold=0.0,
        allow_within_source_exact_name=False,
        allow_within_source_fuzzy_name=False,
        within_source_fuzzy_threshold=0.85,
        manual_review_threshold=0.85,
        manual_review_min_similarity=0.70,
        post_orcid_name_threshold=None,
        email_require_same_last_name=True,
        name_exact_only=False,
    ):
        self.name = name
        self.description = description
        self.use_orcid = use_orcid
        self.use_email = use_email
        self.use_name_matching = use_name_matching
        self.name_threshold = name_threshold
        self.allow_within_source_exact_name = allow_within_source_exact_name
        self.allow_within_source_fuzzy_name = allow_within_source_fuzzy_name
        self.within_source_fuzzy_threshold = within_source_fuzzy_threshold
        self.manual_review_threshold = manual_review_threshold
        self.manual_review_min_similarity = manual_review_min_similarity
        self.post_orcid_name_threshold = post_orcid_name_threshold
        self.email_require_same_last_name = email_require_same_last_name
        self.name_exact_only = name_exact_only


STRATEGIES = {
    "conservative": ResolutionStrategy(
        name="Conservative",
        description="Deterministic merging by exact ORCID and exact normalized email only. No name-based merging.",
        use_orcid=True,
        use_email=True,
        use_name_matching=False,
        name_threshold=0.0,
        allow_within_source_exact_name=False,
        manual_review_threshold=0.90,
        manual_review_min_similarity=0.70,
        email_require_same_last_name=True,
        name_exact_only=False,
    ),
    "moderate": ResolutionStrategy(
        name="Moderate",
        description="ORCID + email (same-last-name + first initial) + within-source exact-name dedup + cross-source exact-name matching.",
        use_orcid=True,
        use_email=True,
        use_name_matching=True,
        name_threshold=1.0,
        allow_within_source_exact_name=True,
        allow_within_source_fuzzy_name=False,
        manual_review_threshold=1.0,
        manual_review_min_similarity=0.90,
        email_require_same_last_name=True,
        name_exact_only=True,
        post_orcid_name_threshold=1.0,
    ),
    "aggressive": ResolutionStrategy(
        name="Aggressive",
        description="ORCID + email + within-source exact-name dedup + cross-source fuzzy name matching (WRatio >= 0.90).",
        use_orcid=True,
        use_email=True,
        use_name_matching=True,
        name_threshold=_env_threshold(0.90),
        allow_within_source_exact_name=True,
        allow_within_source_fuzzy_name=False,
        within_source_fuzzy_threshold=0.90,
        manual_review_threshold=0.85,
        manual_review_min_similarity=0.80,
        post_orcid_name_threshold=_env_threshold(0.90),
        email_require_same_last_name=True,
        name_exact_only=False,
    ),
}
