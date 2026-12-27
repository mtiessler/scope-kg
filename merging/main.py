import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.append(str(Path(__file__).resolve().parents[1]))
    from merging.pipeline import funnel
    from merging.reports import compare_strategies
    from merging.strategies import STRATEGIES
    from merging.utils import log
    from merging.validation import (
        validate_person,
        validate_relationship_integrity,
        write_person_summary,
    )
else:
    from .pipeline import funnel
    from .reports import compare_strategies
    from .strategies import STRATEGIES
    from .utils import log
    from .validation import (
        validate_person,
        validate_relationship_integrity,
        write_person_summary,
    )


def load_spot_check_people():
    """Optional people to spot-check after a run, as [first_name, last_name, orcid_or_null].

    Read from merging/overrides/spot_check_people.json, which is not tracked
    because it names real people. An ORCID separates people who share a name.
    """
    path = Path(__file__).resolve().parent / "overrides" / "spot_check_people.json"
    if not path.exists():
        return []
    return [tuple(entry) for entry in json.loads(path.read_text(encoding="utf-8"))]


def main():
    parser = argparse.ArgumentParser(
        description="SCOPE Knowledge Graph Funneling with Multi-Strategy Entity Resolution"
    )
    parser.add_argument(
        "--mode",
        choices=["conservative", "moderate", "aggressive", "all"],
        default="all",
        help="Entity resolution strategy (default: all)"
    )

    args = parser.parse_args()

    try:
        if args.mode == "all":
            log("Running ALL strategies for comparison...")
            all_metrics = {}
            people = load_spot_check_people()

            validation_failed = False

            for mode_name, strategy in STRATEGIES.items():
                log(f"\n{'='*80}")
                log(f"Running {mode_name.upper()} strategy...")
                log(f"{'='*80}\n")

                metrics = funnel(strategy, mode_name)
                all_metrics[mode_name] = metrics
                if not validate_relationship_integrity(mode_name):
                    log(f"[VALIDATION] Relationship integrity failed for strategy: {mode_name}")
                    validation_failed = True
                for first_name, last_name, orcid in people:
                    if not validate_person(mode_name, first_name, last_name, orcid=orcid):
                        log(f"[VALIDATION] Failed for {first_name} {last_name} in strategy: {mode_name}")
                        validation_failed = True
                    if not write_person_summary(mode_name, first_name, last_name, orcid=orcid):
                        log(f"[VALIDATION] Summary failed for {first_name} {last_name} in strategy: {mode_name}")
                        validation_failed = True

            compare_strategies(all_metrics)

            if validation_failed:
                log("\nAll strategies completed with validation warnings.")
            else:
                log("\nAll strategies completed successfully!")
            log("\nOutputs:")
            log("  - data/common_conservative/")
            log("  - data/common_moderate/")
            log("  - data/common_aggressive/")
            log("  - data/strategy_comparison.csv")
        else:
            validation_failed = False
            strategy = STRATEGIES[args.mode]
            _ = funnel(strategy, args.mode)
            if not validate_relationship_integrity(args.mode):
                log(f"[VALIDATION] Relationship integrity failed for strategy: {args.mode}")
                validation_failed = True
            people = load_spot_check_people()
            for first_name, last_name, orcid in people:
                if not validate_person(args.mode, first_name, last_name, orcid=orcid):
                    log(f"[VALIDATION] Failed for {first_name} {last_name} in strategy: {args.mode}")
                    validation_failed = True
                if not write_person_summary(args.mode, first_name, last_name, orcid=orcid):
                    log(f"[VALIDATION] Summary failed for {first_name} {last_name} in strategy: {args.mode}")
                    validation_failed = True
            if validation_failed:
                log(f"\n{args.mode.capitalize()} strategy completed with validation warnings!")
            else:
                log(f"\n{args.mode.capitalize()} strategy completed successfully!")
            log(f"\nOutput: data/common_{args.mode}/")

        return 0

    except Exception as e:
        print(f"\nError: {e}")
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
