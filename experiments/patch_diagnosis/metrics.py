"""Aggregate the same visible before/after IDs within each fixed development arm."""

import math
from statistics import mean


def percentile(values, fraction):
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    delta = position - int(position)
    return ordered[int(position)] * (1 - delta) + ordered[math.ceil(position)] * delta


def summarize(rows, modes):
    summary = {}
    for mode in modes:
        group = [r for r in rows if r["mode"] == mode]
        metrics = {k: sum(r[k] for r in group) for k in ("applied", "next_round_effective", "resolved_dev",
                  "repeated_patch", "localization_hit_at_1", "fail_to_pass", "baseline_fail", "pass_to_pass", "baseline_pass",
                  "version_service_calls", "test_seconds", "wall_seconds")}
        metrics.update(tasks=len(group), calls=len(group), regressed_tests=sum(len(r["regressed_tests"]) for r in group),
                       probe_runs=4 * len(group), mean_model_seconds=mean(r["model_call"]["elapsed"] for r in group))
        metrics["regression_rate"] = metrics["regressed_tests"] / metrics["baseline_pass"] if metrics["baseline_pass"] else None
        for k in ("input_tokens", "output_tokens", "cost"):
            values = [r["model_call"][k] for r in group]
            metrics[k] = sum(values) if None not in values else None
            if None not in values:
                metrics[k + "_p50"], metrics[k + "_p90"] = percentile(values, .5), percentile(values, .9)
        metrics["cost_per_resolved"] = (metrics["cost"] / metrics["resolved_dev"]
                                        if metrics["resolved_dev"] and metrics["cost"] is not None else None)
        summary[mode] = metrics
    return summary
