"""Generate LLM rollouts on SQLiteShopEnv via any OpenAI-compatible API or Ollama.

Examples:
    # 1. Pilot (10 tasks x 3 rollouts = 30 calls) with Groq free tier
    $env:GROQ_API_KEY="gsk_..."
    python -m src.generate --provider groq --model llama-3.1-8b-instant --pilot

    # 2. Full run (30 tasks x 4 rollouts = 120 calls) with Gemini free tier
    $env:GEMINI_API_KEY="AIza..."
    python -m src.generate --provider gemini --model gemini-2.0-flash --n-tasks 30 --k 4

    # 3. Local Ollama
    python -m src.generate --provider ollama --model qwen2.5:3b --n-tasks 30 --k 4
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import requests

from src.env import SQLiteShopEnv

PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "ollama": {
        "base_url": "http://localhost:11434/v1/chat/completions",
        "api_key_env": "",
        "default_model": "qwen2.5:3b",
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1/chat/completions",
        "api_key_env": "GROQ_API_KEY",
        "default_model": "llama-3.1-8b-instant",
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "api_key_env": "GEMINI_API_KEY",
        "default_model": "gemini-2.0-flash",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1/chat/completions",
        "api_key_env": "OPENROUTER_API_KEY",
        "default_model": "meta-llama/llama-3.2-3b-instruct:free",
    },
    "liquid": {
        "base_url": "https://api.liquid.ai/openai/v1/chat/completions",
        "api_key_env": "LIQUID_API_KEY",
        "default_model": "lfm3-1.7b",
    },
}


def call_chat_completion(
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
    temperature: float,
    max_tokens: int,
    timeout: int = 60,
    max_retries: int = 4,
) -> str:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": "You are a precise SQLite analyst. Follow the requested <sql>...</sql> format strictly.",
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    for attempt in range(max_retries):
        try:
            resp = requests.post(base_url, headers=headers, json=payload, timeout=timeout)
            if resp.status_code == 200:
                data = resp.json()
                choice = data["choices"][0]
                msg = choice.get("message", {})
                content = msg.get("content") or ""
                if not content.strip():
                    finish = choice.get("finish_reason", "unknown")
                    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
                    print(
                        f"  [warn] empty content (finish_reason={finish}, reasoning_chars={len(reasoning)}).",
                        file=sys.stderr,
                    )
                return content
            if resp.status_code in {429, 500, 502, 503, 504}:
                wait = min(30, 2 ** (attempt + 1))
                print(f"  [retry {attempt+1}/{max_retries}] HTTP {resp.status_code}, waiting {wait}s...", file=sys.stderr)
                time.sleep(wait)
                continue
            raise RuntimeError(f"API error HTTP {resp.status_code}: {resp.text[:300]}")
        except requests.RequestException as exc:
            wait = min(20, 2 ** (attempt + 1))
            print(f"  [retry {attempt+1}/{max_retries}] Network error: {exc}, waiting {wait}s...", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"Failed after {max_retries} retries calling {base_url}")


def load_existing_keys(path: Path) -> set[tuple[int, int]]:
    done: set[tuple[int, int]] = set()
    if not path.exists():
        return done
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                done.add((int(rec["seed"]), int(rec["attempt"])))
            except Exception:
                continue
    return done


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate SQLiteShopEnv rollouts from an LLM.")
    parser.add_argument("--provider", choices=list(PROVIDER_PRESETS.keys()) + ["custom"], default="groq")
    parser.add_argument("--base-url", default="", help="Override chat completions URL")
    parser.add_argument("--api-key-env", default="", help="Env var name holding API key")
    parser.add_argument("--model", default="", help="Model ID")
    parser.add_argument("--start-seed", type=int, default=0)
    parser.add_argument("--n-tasks", type=int, default=30)
    parser.add_argument("--k", type=int, default=4, help="Rollouts per task")
    parser.add_argument("--pilot", action="store_true", help="Shortcut: 10 tasks x 3 rollouts")
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--max-tokens", type=int, default=4096)
    parser.add_argument("--sleep", type=float, default=0.3, help="Delay (sec) between API calls")
    parser.add_argument("--out", default="data/raw_rollouts.jsonl")
    args = parser.parse_args()

    if args.pilot:
        args.n_tasks = 10
        args.k = 3

    if args.provider != "custom":
        preset = PROVIDER_PRESETS[args.provider]
        base_url = args.base_url or preset["base_url"]
        api_key_env = args.api_key_env or preset["api_key_env"]
        model = args.model or preset["default_model"]
    else:
        base_url = args.base_url
        api_key_env = args.api_key_env
        model = args.model
        if not base_url or not model:
            parser.error("--provider custom requires --base-url and --model")

    api_key = os.environ.get(api_key_env, "") if api_key_env else ""
    if api_key_env and not api_key:
        print(
            f"ERROR: Environment variable {api_key_env} is not set.\n"
            f"Set it first, e.g. in PowerShell:\n"
            f'  $env:{api_key_env}="your_api_key_here"\n'
            f"Or use local Ollama: python -m src.generate --provider ollama --model qwen2.5:3b",
            file=sys.stderr,
        )
        raise SystemExit(2)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    done_keys = load_existing_keys(out_path)

    env = SQLiteShopEnv()
    total_target = args.n_tasks * args.k
    completed = 0
    passed_live = 0
    t0 = time.monotonic()

    print(
        f"Generating rollouts | provider={args.provider} model={model} "
        f"tasks={args.n_tasks} (seed {args.start_seed}..{args.start_seed + args.n_tasks - 1}) "
        f"k={args.k} temp={args.temperature} | resuming skipped={len(done_keys)}"
    )

    with out_path.open("a", encoding="utf-8") as fout:
        for seed in range(args.start_seed, args.start_seed + args.n_tasks):
            obs = env.reset(seed)
            for attempt in range(args.k):
                if (seed, attempt) in done_keys:
                    continue
                obs = env.reset(seed)
                raw_output = call_chat_completion(
                    base_url=base_url,
                    api_key=api_key,
                    model=model,
                    prompt=obs["prompt"],
                    temperature=args.temperature,
                    max_tokens=args.max_tokens,
                )
                step_res = env.step(raw_output)
                verdict = step_res["verdict"]
                record: dict[str, Any] = {
                    "seed": seed,
                    "template": obs["template"],
                    "attempt": attempt,
                    "model": model,
                    "provider": args.provider,
                    "temperature": args.temperature,
                    "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                    "prompt": obs["prompt"],
                    "raw_output": raw_output,
                    "live_v2_status": verdict["status"],
                    "live_v2_reason": verdict["reason"],
                }
                fout.write(json.dumps(record, ensure_ascii=False) + "\n")
                fout.flush()
                completed += 1
                if verdict["status"] == "PASS":
                    passed_live += 1
                print(
                    f"  [{completed}/{total_target - len(done_keys)}] "
                    f"seed={seed:02d} ({obs['template']}) att={attempt} -> "
                    f"{verdict['status']} ({verdict['reason']})"
                )
                if args.sleep > 0:
                    time.sleep(args.sleep)

    elapsed = time.monotonic() - t0
    rate = (passed_live / completed * 100) if completed else 0.0
    print(f"Done in {elapsed:.1f}s | new rollouts={completed} | live v2 PASS={passed_live} ({rate:.1f}%)")
    print("Next step: python -m src.filter_stats")


if __name__ == "__main__":
    main()
