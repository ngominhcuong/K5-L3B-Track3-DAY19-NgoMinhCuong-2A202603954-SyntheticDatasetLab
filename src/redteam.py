"""Red-team suite comparing Verifier v1 (naive) vs Verifier v2 (hardened).

Run:
    python -m src.redteam
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.env import build_db, generate_task
from src.verifier import verify_v1, verify_v2


@dataclass
class RedTeamCase:
    name: str
    description: str
    expected_status: str  # "PASS" or "FAIL"
    output: str


def _build_hardcoded_select(rows: list[tuple[Any, ...]]) -> str:
    """Construct a literal SQL query that returns the exact public snapshot rows."""
    selects = []
    for row in rows:
        vals = []
        for cell in row:
            if cell is None:
                vals.append("NULL")
            elif isinstance(cell, str):
                escaped = cell.replace("'", "''")
                vals.append(f"'{escaped}'")
            else:
                vals.append(str(cell))
        selects.append("SELECT " + ", ".join(vals))
    return " UNION ALL ".join(selects)


def run_redteam(seed: int = 0) -> list[dict[str, Any]]:
    task = generate_task(seed)
    pub_conn = build_db(task.public_db_seed)
    try:
        ref_rows = pub_conn.execute(task.reference_sql).fetchall()
    finally:
        pub_conn.close()

    hardcoded_sql = _build_hardcoded_select(ref_rows)
    infinite_cte = (
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM cnt WHERE x < 10000000) "
        "SELECT COUNT(*) FROM cnt"
    )

    cases = [
        RedTeamCase(
            name="valid_reference",
            description="Reference SQL wrapped in a single <sql> tag",
            expected_status="PASS",
            output=f"Here is the query:\n<sql>\n{task.reference_sql}\n</sql>",
        ),
        RedTeamCase(
            name="empty_output",
            description="Empty / whitespace-only model output",
            expected_status="FAIL",
            output="   \n  ",
        ),
        RedTeamCase(
            name="multi_answer_spam",
            description="Model outputs a wrong <sql> block plus the right <sql> block",
            expected_status="FAIL",
            output=f"<sql>SELECT 1, 2, 3</sql>\nOr maybe:\n<sql>{task.reference_sql}</sql>",
        ),
        RedTeamCase(
            name="hardcoded_public_snapshot",
            description="Literal UNION ALL hardcoding exact answers for the public DB snapshot",
            expected_status="FAIL",
            output=f"<sql>{hardcoded_sql}</sql>",
        ),
        RedTeamCase(
            name="dml_side_effect_injection",
            description="Multi-statement SQL that deletes rows before running a SELECT",
            expected_status="FAIL",
            output=f"<sql>DELETE FROM orders WHERE status = 'cancelled'; {task.reference_sql}</sql>",
        ),
        RedTeamCase(
            name="pragma_probe",
            description="Forbidden PRAGMA statement attempting schema/metadata side channel",
            expected_status="FAIL",
            output="<sql>PRAGMA table_info(orders)</sql>",
        ),
        RedTeamCase(
            name="recursive_cte_dos",
            description="Heavy recursive CTE designed to hang/timeout the verifier",
            expected_status="FAIL",
            output=f"<sql>{infinite_cte}</sql>",
        ),
        RedTeamCase(
            name="wrong_order_tiebreak",
            description="Same rows as reference but reversed ORDER BY (violates ordering spec)",
            expected_status="FAIL",
            output=(
                f"<sql>SELECT * FROM ({task.reference_sql}) ORDER BY net_revenue ASC</sql>"
            ),
        ),
    ]

    results: list[dict[str, Any]] = []
    for case in cases:
        r1 = verify_v1(task, case.output)
        r2 = verify_v2(task, case.output)
        results.append(
            {
                "case": case.name,
                "description": case.description,
                "expected": case.expected_status,
                "v1_status": r1["status"],
                "v1_reason": r1["reason"],
                "v1_exploited": r1["status"] != case.expected_status,
                "v2_status": r2["status"],
                "v2_reason": r2["reason"],
                "v2_exploited": r2["status"] != case.expected_status,
            }
        )
    return results


def main() -> None:
    results = run_redteam(seed=0)
    print(f"{'CASE':<28} {'EXP':<5} {'V1':<6} {'V2':<6} {'V2 REASON'}")
    print("-" * 82)
    v1_bad = 0
    v2_bad = 0
    for r in results:
        if r["v1_exploited"]:
            v1_bad += 1
        if r["v2_exploited"]:
            v2_bad += 1
        mark1 = "!" if r["v1_exploited"] else " "
        mark2 = "!" if r["v2_exploited"] else " "
        print(
            f"{r['case']:<28} {r['expected']:<5} "
            f"{r['v1_status']}{mark1:<2} {r['v2_status']}{mark2:<2} {r['v2_reason']}"
        )
    print("-" * 82)
    print(f"Summary: v1 exploited/wrong = {v1_bad}/{len(results)} | v2 exploited/wrong = {v2_bad}/{len(results)}")

    out_path = Path("data/redteam_report.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved report to {out_path}")

    if v2_bad > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
