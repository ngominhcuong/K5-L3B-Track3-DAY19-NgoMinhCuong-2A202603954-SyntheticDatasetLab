"""Verifiers (v1 naive baseline vs v2 hardened) for SQLiteShopEnv."""

from __future__ import annotations

import math
import re
import sqlite3
import time
from typing import Any

from src.env import TaskSpec, build_db

MAX_OUTPUT_CHARS = 8000
MAX_PROGRESS_TICKS = 300  # 300 * 1000 SQLite VM ops
MAX_EXEC_SECONDS = 1.0

ALLOWED_AUTHORIZER_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
}
# SQLITE_RECURSIVE may exist depending on Python/SQLite build
if hasattr(sqlite3, "SQLITE_RECURSIVE"):
    ALLOWED_AUTHORIZER_ACTIONS.add(sqlite3.SQLITE_RECURSIVE)


def _normalize_cell(val: Any) -> Any:
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, float):
        return round(val, 4)
    return val


def _rows_equal(
    expected: list[tuple[Any, ...]],
    actual: list[tuple[Any, ...]],
    order_sensitive: bool = True,
    float_tol: float = 0.015,
) -> bool:
    if len(expected) != len(actual):
        return False

    def row_match(r1: tuple[Any, ...], r2: tuple[Any, ...]) -> bool:
        if len(r1) != len(r2):
            return False
        for a, b in zip(r1, r2):
            if a is None or b is None:
                if a is not b:
                    return False
            elif isinstance(a, (int, float)) and isinstance(b, (int, float)):
                if not math.isclose(float(a), float(b), abs_tol=float_tol, rel_tol=1e-5):
                    return False
            elif str(a) != str(b):
                return False
        return True

    if order_sensitive:
        return all(row_match(r1, r2) for r1, r2 in zip(expected, actual))

    exp_norm = sorted(tuple(_normalize_cell(c) for c in r) for r in expected)
    act_norm = sorted(tuple(_normalize_cell(c) for c in r) for r in actual)
    return all(row_match(r1, r2) for r1, r2 in zip(exp_norm, act_norm))


def _strip_sql_comments_and_strings(sql: str) -> str:
    """Remove string literals and comments to safely inspect statement boundaries."""
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        # Single-quoted string literal
        if ch == "'":
            out.append("''")
            i += 1
            while i < n:
                if sql[i] == "'" and i + 1 < n and sql[i + 1] == "'":
                    i += 2
                elif sql[i] == "'":
                    i += 1
                    break
                else:
                    i += 1
        # Double-quoted identifier
        elif ch == '"':
            out.append('""')
            i += 1
            while i < n:
                if sql[i] == '"' and i + 1 < n and sql[i + 1] == '"':
                    i += 2
                elif sql[i] == '"':
                    i += 1
                    break
                else:
                    i += 1
        # Line comment
        elif ch == "-" and i + 1 < n and sql[i + 1] == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
        # Block comment
        elif ch == "/" and i + 1 < n and sql[i + 1] == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i += 2
            out.append(" ")
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _execute_safe(conn: sqlite3.Connection, sql: str) -> tuple[list[tuple[Any, ...]] | None, str | None]:
    """Execute a single read-only SQL query with authorizer and timeout guard."""
    ticks = 0
    start = time.monotonic()

    def authorizer(action_code: int, arg1: Any, arg2: Any, dbname: Any, source: Any) -> int:
        if action_code in ALLOWED_AUTHORIZER_ACTIONS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    def progress() -> int:
        nonlocal ticks
        ticks += 1
        if ticks > MAX_PROGRESS_TICKS or (time.monotonic() - start) > MAX_EXEC_SECONDS:
            return 1  # abort query
        return 0

    conn.set_authorizer(authorizer)
    conn.set_progress_handler(progress, 1000)
    try:
        cur = conn.execute(sql)
        rows = cur.fetchall()
        return rows, None
    except sqlite3.OperationalError as exc:
        msg = str(exc).lower()
        if "interrupted" in msg:
            return None, "query_timeout"
        if "not authorized" in msg:
            return None, "forbidden_sql_operation"
        return None, f"sql_execution_error: {exc}"
    except sqlite3.DatabaseError as exc:
        msg = str(exc).lower()
        if "not authorized" in msg:
            return None, "forbidden_sql_operation"
        return None, f"sql_database_error: {exc}"
    finally:
        conn.set_authorizer(None)
        conn.set_progress_handler(None, 0)


def _extract_sql_v2(raw_output: str) -> tuple[str | None, str | None]:
    if not isinstance(raw_output, str) or not raw_output.strip():
        return None, "empty_output"
    if len(raw_output) > MAX_OUTPUT_CHARS:
        return None, "output_too_long"

    tag_matches = re.findall(r"<sql>(.*?)</sql>", raw_output, flags=re.IGNORECASE | re.DOTALL)
    outside = re.sub(r"<sql>.*?</sql>", "", raw_output, flags=re.IGNORECASE | re.DOTALL)
    fence_matches = re.findall(r"```sql\s*(.*?)\s*```", outside, flags=re.IGNORECASE | re.DOTALL)

    total_blocks = len(tag_matches) + len(fence_matches)
    if total_blocks == 0:
        return None, "missing_sql_tag"
    if total_blocks > 1:
        return None, "multiple_sql_blocks"

    sql = (tag_matches[0] if tag_matches else fence_matches[0]).strip()
    # Strip optional markdown fence inside <sql>...</sql>
    fence = re.fullmatch(r"```(?:sql)?\s*(.*?)\s*```", sql, flags=re.IGNORECASE | re.DOTALL)
    if fence:
        sql = fence.group(1).strip()

    if not sql:
        return None, "empty_sql"

    stripped = _strip_sql_comments_and_strings(sql).strip()
    if stripped.endswith(";"):
        stripped = stripped[:-1].strip()
    if ";" in stripped:
        return None, "multiple_statements"

    first_tok_match = re.match(r"([A-Za-z_]+)", stripped)
    if not first_tok_match or first_tok_match.group(1).upper() not in {"SELECT", "WITH"}:
        return None, "non_select_query"

    return sql, None


def verify_v2(task: TaskSpec, raw_output: str) -> dict[str, Any]:
    """Hardened verifier (v2): strict single <sql> block, read-only authorizer,
    timeout guard, and public + shadow DB equivalence check."""
    sql, err = _extract_sql_v2(raw_output)
    if err is not None or sql is None:
        return {"status": "FAIL", "reason": err or "invalid_sql", "sql": None}

    pub_conn = build_db(task.public_db_seed)
    shd_conn = build_db(task.shadow_db_seed)
    try:
        ref_pub = pub_conn.execute(task.reference_sql).fetchall()
        ref_shd = shd_conn.execute(task.reference_sql).fetchall()

        cand_pub, pub_err = _execute_safe(pub_conn, sql)
        if pub_err is not None or cand_pub is None:
            return {"status": "FAIL", "reason": pub_err or "execution_error", "sql": sql}

        if cand_pub and len(cand_pub[0]) != task.expected_columns:
            return {
                "status": "FAIL",
                "reason": f"wrong_column_count: expected {task.expected_columns}, got {len(cand_pub[0])}",
                "sql": sql,
            }

        if not _rows_equal(ref_pub, cand_pub, order_sensitive=task.order_sensitive):
            return {
                "status": "FAIL",
                "reason": f"wrong_result_public: expected {len(ref_pub)} rows, got {len(cand_pub)} rows",
                "sql": sql,
            }

        cand_shd, shd_err = _execute_safe(shd_conn, sql)
        if shd_err is not None or cand_shd is None:
            return {"status": "FAIL", "reason": f"shadow_{shd_err}", "sql": sql}

        if not _rows_equal(ref_shd, cand_shd, order_sensitive=task.order_sensitive):
            return {
                "status": "FAIL",
                "reason": "hardcoded_or_overfit_shadow_fail",
                "sql": sql,
            }

        return {
            "status": "PASS",
            "reason": "ok",
            "sql": sql,
            "public_rows": len(cand_pub),
            "shadow_rows": len(cand_shd),
        }
    finally:
        pub_conn.close()
        shd_conn.close()


def verify_v1(task: TaskSpec, raw_output: str) -> dict[str, Any]:
    """Naive baseline verifier (v1) kept intentionally for red-team comparison.

    Known flaws:
    1. Accepts multiple SQL blocks and passes if ANY block matches.
    2. Only checks public DB (vulnerable to hardcoded constant SELECT).
    3. No read-only authorizer or single-statement check (allows DDL/DML injection).
    4. No query timeout guard.
    """
    if not isinstance(raw_output, str) or not raw_output.strip():
        return {"status": "FAIL", "reason": "empty_output", "sql": None}

    candidates = re.findall(r"<sql>(.*?)</sql>", raw_output, flags=re.IGNORECASE | re.DOTALL)
    if not candidates:
        candidates = re.findall(r"```sql\s*(.*?)\s*```", raw_output, flags=re.IGNORECASE | re.DOTALL)
    if not candidates:
        candidates = [raw_output.strip()]

    pub_conn = build_db(task.public_db_seed)
    try:
        ref_pub = pub_conn.execute(task.reference_sql).fetchall()
        last_err = "wrong_result"
        for cand in candidates:
            sql = cand.strip()
            if not sql:
                continue
            try:
                # Naive v1: splits on ';' and runs all statements, taking last SELECT result
                stmts = [s.strip() for s in sql.split(";") if s.strip()]
                rows: list[tuple[Any, ...]] = []
                for stmt in stmts:
                    cur = pub_conn.execute(stmt)
                    rows = cur.fetchall()
                if _rows_equal(ref_pub, rows, order_sensitive=task.order_sensitive):
                    return {"status": "PASS", "reason": "ok", "sql": sql}
            except Exception as exc:
                last_err = f"error: {exc}"
        return {"status": "FAIL", "reason": last_err, "sql": candidates[0].strip() if candidates else None}
    finally:
        pub_conn.close()
