"""One-command verification of the environment, reference solver, and red-team suite.

Run:
    python -m src.verify_env --n-seeds 60
"""

from __future__ import annotations

import argparse
from collections import Counter

from src.env import SQLiteShopEnv
from src.redteam import run_redteam


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify SQLiteShopEnv reference solver and red-team tests.")
    parser.add_argument("--n-seeds", type=int, default=60)
    args = parser.parse_args()

    env = SQLiteShopEnv()
    template_counts: Counter[str] = Counter()
    empty_pub = 0
    empty_shd = 0

    for seed in range(args.n_seeds):
        obs = env.reset(seed)
        res = env.step(env.reference_solution())
        verdict = res["verdict"]
        if verdict["status"] != "PASS":
            raise AssertionError(f"Reference solution failed on seed {seed}: {verdict}")
        template_counts[obs["template"]] += 1
        if verdict["public_rows"] == 0:
            empty_pub += 1
        if verdict["shadow_rows"] == 0:
            empty_shd += 1

    print(f"[OK] Reference solver: {args.n_seeds}/{args.n_seeds} PASS (empty_pub={empty_pub}, empty_shd={empty_shd})")
    for tpl, cnt in sorted(template_counts.items()):
        print(f"     - {tpl}: {cnt} seeds")

    rt_results = run_redteam(seed=0)
    v1_bad = sum(1 for r in rt_results if r["v1_exploited"])
    v2_bad = sum(1 for r in rt_results if r["v2_exploited"])
    print(f"[OK] Red-team suite ({len(rt_results)} cases): v1 exploited={v1_bad}, v2 exploited={v2_bad}")
    if v2_bad > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
