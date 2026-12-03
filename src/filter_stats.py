"""Reproducibly grade raw rollouts with Verifier v2, dedupe, export datasets, and compute stats.

Run:
    python -m src.filter_stats
    python -m src.filter_stats --audit-sample 20
"""

from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from src.env import generate_task
from src.verifier import verify_v1, verify_v2


def normalize_sql(sql: str) -> str:
    """Canonicalize whitespace and trailing semicolon for exact-SQL deduplication."""
    s = re.sub(r"\s+", " ", sql.strip())
    if s.endswith(";"):
        s = s[:-1].strip()
    return s.lower()


def main() -> None:
    parser = argparse.ArgumentParser(description="Filter rollouts and compute verifiable dataset stats.")
    parser.add_argument("--raw", default="data/raw_rollouts.jsonl")
    parser.add_argument("--kept", default="data/kept.jsonl")
    parser.add_argument("--rejected", default="data/rejected.jsonl")
    parser.add_argument("--dpo", default="data/dpo_pairs.jsonl")
    parser.add_argument("--stats", default="data/stats.json")
    parser.add_argument("--audit-sample", type=int, default=20, help="Number of random samples for human spot-check")
    parser.add_argument("--audit-out", default="data/audit_sample.json")
    parser.add_argument("--overwrite-audit", action="store_true", help="Overwrite existing audit file")
    args = parser.parse_args()

    raw_path = Path(args.raw)
    if not raw_path.exists():
        print(f"No raw rollouts found at {raw_path}. Run `python -m src.generate` first.")
        raise SystemExit(1)

    records: list[dict[str, Any]] = []
    with raw_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))

    if not records:
        print(f"{raw_path} is empty.")
        raise SystemExit(1)

    kept_rows: list[dict[str, Any]] = []
    rejected_rows: list[dict[str, Any]] = []
    seen_pass_sql: set[tuple[int, str]] = set()

    v1_pass_count = 0
    v2_pass_count = 0
    dedupe_dropped = 0
    fail_reasons: Counter[str] = Counter()

    per_seed_outcomes: dict[int, list[str]] = defaultdict(list)
    per_seed_pass_outputs: dict[int, list[dict[str, Any]]] = defaultdict(list)
    per_seed_fail_outputs: dict[int, list[dict[str, Any]]] = defaultdict(list)
    per_template_counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # [pass, total]

    models_seen: set[str] = set()
    temps_seen: set[float] = set()

    for rec in records:
        seed = int(rec["seed"])
        task = generate_task(seed)
        raw_output = rec.get("raw_output", "")
        models_seen.add(str(rec.get("model", "unknown")))
        if "temperature" in rec:
            temps_seen.add(float(rec["temperature"]))

        r1 = verify_v1(task, raw_output)
        r2 = verify_v2(task, raw_output)

        if r1["status"] == "PASS":
            v1_pass_count += 1

        per_seed_outcomes[seed].append(r2["status"])
        per_template_counts[task.template][1] += 1

        if r2["status"] == "PASS":
            v2_pass_count += 1
            per_template_counts[task.template][0] += 1
            norm_sql = normalize_sql(r2["sql"])
            key = (seed, norm_sql)
            item = {
                "seed": seed,
                "template": task.template,
                "attempt": rec.get("attempt"),
                "model": rec.get("model"),
                "temperature": rec.get("temperature"),
                "prompt": rec.get("prompt"),
                "completion": raw_output,
                "sql": r2["sql"],
                "public_rows": r2.get("public_rows"),
                "shadow_rows": r2.get("shadow_rows"),
            }
            per_seed_pass_outputs[seed].append(item)
            if key in seen_pass_sql:
                dedupe_dropped += 1
            else:
                seen_pass_sql.add(key)
                kept_rows.append(item)
        else:
            reason_bucket = str(r2["reason"]).split(":")[0]
            fail_reasons[reason_bucket] += 1
            rej = {
                "seed": seed,
                "template": task.template,
                "attempt": rec.get("attempt"),
                "model": rec.get("model"),
                "temperature": rec.get("temperature"),
                "prompt": rec.get("prompt"),
                "raw_output": raw_output,
                "v1_status": r1["status"],
                "v2_status": "FAIL",
                "reason": r2["reason"],
            }
            rejected_rows.append(rej)
            per_seed_fail_outputs[seed].append(rej)

    # Build DPO preference pairs from tasks that have both PASS and FAIL
    dpo_pairs: list[dict[str, Any]] = []
    tasks_all_pass = 0
    tasks_all_fail = 0
    tasks_mixed = 0
    for seed, outcomes in sorted(per_seed_outcomes.items()):
        p = sum(1 for o in outcomes if o == "PASS")
        if p == len(outcomes):
            tasks_all_pass += 1
        elif p == 0:
            tasks_all_fail += 1
        else:
            tasks_mixed += 1
            chosen = per_seed_pass_outputs[seed][0]
            rejected = per_seed_fail_outputs[seed][0]
            dpo_pairs.append(
                {
                    "seed": seed,
                    "template": chosen["template"],
                    "prompt": chosen["prompt"],
                    "chosen": chosen["completion"],
                    "rejected": rejected["raw_output"],
                    "rejected_reason": rejected["reason"],
                }
            )

    def write_jsonl(path_str: str, rows: list[dict[str, Any]]) -> None:
        p = Path(path_str)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    write_jsonl(args.kept, kept_rows)
    write_jsonl(args.rejected, rejected_rows)
    write_jsonl(args.dpo, dpo_pairs)

    total_rollouts = len(records)
    total_tasks = len(per_seed_outcomes)
    stats: dict[str, Any] = {
        "models": sorted(models_seen),
        "temperatures": sorted(temps_seen),
        "total_tasks": total_tasks,
        "total_rollouts": total_rollouts,
        "v1_pass": v1_pass_count,
        "v2_pass": v2_pass_count,
        "v2_pass_rate": round(v2_pass_count / total_rollouts, 4) if total_rollouts else 0.0,
        "v1_only_false_positives_caught_by_v2": max(0, v1_pass_count - v2_pass_count),
        "kept_after_dedupe": len(kept_rows),
        "dedupe_dropped": dedupe_dropped,
        "rejected_total": len(rejected_rows),
        "tasks_with_at_least_one_pass": tasks_all_pass + tasks_mixed,
        "tasks_all_pass": tasks_all_pass,
        "tasks_mixed_pass_fail": tasks_mixed,
        "tasks_all_fail": tasks_all_fail,
        "dpo_pairs": len(dpo_pairs),
        "fail_reasons": dict(fail_reasons.most_common()),
        "per_template": {
            tpl: {
                "pass": cnt[0],
                "total": cnt[1],
                "pass_rate": round(cnt[0] / cnt[1], 4) if cnt[1] else 0.0,
            }
            for tpl, cnt in sorted(per_template_counts.items())
        },
    }

    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8")

    # Export a reproducible random sample for human cross-check
    rng = random.Random(19)
    half = args.audit_sample // 2
    sample_pass = rng.sample(kept_rows, k=min(half, len(kept_rows)))
    sample_fail = rng.sample(rejected_rows, k=min(args.audit_sample - len(sample_pass), len(rejected_rows)))
    audit_items = [
        {"verdict": "PASS", "seed": x["seed"], "template": x["template"], "sql": x["sql"], "human_agrees": None}
        for x in sample_pass
    ] + [
        {
            "verdict": "FAIL",
            "seed": x["seed"],
            "template": x["template"],
            "reason": x["reason"],
            "raw_output": x["raw_output"][:500],
            "human_agrees": None,
        }
        for x in sample_fail
    ]
    audit_path = Path(args.audit_out)
    if args.overwrite_audit or not audit_path.exists():
        audit_path.write_text(json.dumps(audit_items, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Human audit sample ({len(audit_items)} items) saved to {args.audit_out}")
    else:
        print(f"Kept existing human audit file at {args.audit_out} (pass --overwrite-audit to regenerate)")

    print(json.dumps(stats, indent=2, ensure_ascii=False))
    print(f"\nExported: {args.kept} ({len(kept_rows)}), {args.rejected} ({len(rejected_rows)}), {args.dpo} ({len(dpo_pairs)})")


if __name__ == "__main__":
    main()
