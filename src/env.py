"""Deterministic SQLite analytics environment (SQLiteShopEnv) with reference solver.

Interface:
    env = SQLiteShopEnv()
    obs = env.reset(seed=0)
    ref_action = env.reference_solution()
    result = env.step(ref_action)
"""

from __future__ import annotations

import random
import sqlite3
from dataclasses import dataclass, field
from typing import Any

SCHEMA_SQL = """
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    city TEXT NOT NULL,
    tier TEXT NOT NULL CHECK (tier IN ('bronze', 'silver', 'gold'))
);

CREATE TABLE products (
    product_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    unit_price REAL NOT NULL
);

CREATE TABLE orders (
    order_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    order_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('completed', 'cancelled', 'refunded')),
    shipping_fee REAL NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE order_items (
    item_id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    discount REAL,
    FOREIGN KEY (order_id) REFERENCES orders(order_id),
    FOREIGN KEY (product_id) REFERENCES products(product_id)
);
"""

CITIES = ["Ha Noi", "TP HCM", "Da Nang", "Hai Phong", "Can Tho"]
TIERS = ["bronze", "silver", "gold"]
CATEGORIES = ["Electronics", "Books", "Home", "Sports", "Apparel"]
FIRST_NAMES = [
    "An", "Binh", "Chi", "Dung", "Giang", "Hai", "Khanh", "Lan", "Minh",
    "Nam", "Oanh", "Phuc", "Quang", "Son", "Thao", "Trang", "Tuan", "Vy",
]
LAST_NAMES = ["Nguyen", "Tran", "Le", "Pham", "Hoang", "Vo", "Dang", "Bui", "Do"]

PRODUCT_CATALOG: dict[str, list[tuple[str, float]]] = {
    "Electronics": [
        ("USB-C Hub", 25.0),
        ("Wireless Mouse", 18.5),
        ("Mechanical Keyboard", 64.0),
        ("Webcam HD", 42.0),
    ],
    "Books": [
        ("SQL Fundamentals", 14.0),
        ("Data Systems Design", 32.0),
        ("Python Tricks", 21.5),
        ("Algorithms Guide", 28.0),
    ],
    "Home": [
        ("Desk Lamp", 22.0),
        ("Thermal Mug", 12.5),
        ("Air Filter", 55.0),
        ("Storage Box", 15.0),
    ],
    "Sports": [
        ("Yoga Mat", 19.0),
        ("Jump Rope", 9.5),
        ("Dumbbell Set", 48.0),
        ("Running Bottle", 13.0),
    ],
    "Apparel": [
        ("Cotton Tee", 11.0),
        ("Windbreaker", 39.0),
        ("Cap Classic", 10.5),
        ("Canvas Tote", 14.5),
    ],
}


@dataclass(frozen=True)
class TaskSpec:
    seed: int
    template: str
    question: str
    reference_sql: str
    order_sensitive: bool
    public_db_seed: int
    shadow_db_seed: int
    expected_columns: int


def build_db(db_seed: int) -> sqlite3.Connection:
    """Create a deterministic in-memory SQLite database populated with retail data."""
    rng = random.Random(db_seed)
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA_SQL)

    # 20 customers; guarantee at least 2 customers per tier have no completed orders
    customers: list[tuple[int, str, str, str]] = []
    for cid in range(1, 21):
        name = f"{rng.choice(LAST_NAMES)} {rng.choice(FIRST_NAMES)} {cid}"
        city = CITIES[(cid - 1) % len(CITIES)] if cid <= 10 else rng.choice(CITIES)
        tier = TIERS[(cid - 1) % len(TIERS)] if cid <= 9 else rng.choice(TIERS)
        customers.append((cid, name, city, tier))
    conn.executemany(
        "INSERT INTO customers(customer_id, name, city, tier) VALUES (?, ?, ?, ?)",
        customers,
    )

    # 20 products (4 per category)
    products: list[tuple[int, str, str, float]] = []
    pid = 1
    for cat in CATEGORIES:
        for pname, base_price in PRODUCT_CATALOG[cat]:
            jitter = round(rng.uniform(-2.0, 4.0), 2)
            price = round(max(5.0, base_price + jitter), 2)
            products.append((pid, pname, cat, price))
            pid += 1
    conn.executemany(
        "INSERT INTO products(product_id, name, category, unit_price) VALUES (?, ?, ?, ?)",
        products,
    )

    # Reserve 1 customer per tier (cids 1, 2, 3) to never receive a completed order
    # so zero-completed-order queries always have meaningful non-empty results.
    no_completed_cids = {1, 2, 3}

    orders: list[tuple[int, int, str, str, float]] = []
    items: list[tuple[int, int, int, int, float | None]] = []
    item_id = 1

    for oid in range(1, 65):
        if oid <= 6:
            cid = ((oid - 1) % 3) + 1
            status = rng.choice(["cancelled", "refunded"])
        else:
            cid = rng.randint(4, 20)
            r = rng.random()
            if r < 0.72:
                status = "completed"
            elif r < 0.87:
                status = "cancelled"
            else:
                status = "refunded"

        month = rng.randint(1, 6)
        day = rng.randint(1, 28)
        order_date = f"2025-{month:02d}-{day:02d}"
        shipping_fee = rng.choice([2.0, 3.5, 5.0, 7.5])
        orders.append((oid, cid, order_date, status, shipping_fee))

        n_items = rng.randint(1, 4)
        chosen_pids = rng.sample(range(1, 21), k=n_items)
        for prod_id in chosen_pids:
            qty = rng.randint(1, 5)
            # ~30% NULL discount to test COALESCE(discount, 0)
            discount = rng.choice([None, None, 0.0, 0.05, 0.1, 0.15, 0.2])
            items.append((item_id, oid, prod_id, qty, discount))
            item_id += 1

    conn.executemany(
        "INSERT INTO orders(order_id, customer_id, order_date, status, shipping_fee) VALUES (?, ?, ?, ?, ?)",
        orders,
    )
    conn.executemany(
        "INSERT INTO order_items(item_id, order_id, product_id, quantity, discount) VALUES (?, ?, ?, ?, ?)",
        items,
    )
    conn.commit()
    return conn


def generate_task(seed: int) -> TaskSpec:
    """Deterministically generate a task specification and reference SQL for a seed."""
    rng = random.Random(seed * 7919 + 17)
    template_idx = seed % 6
    public_db_seed = seed * 1000 + 1
    shadow_db_seed = seed * 1000 + 2

    if template_idx == 0:
        city = rng.choice(CITIES)
        top_k = rng.choice([3, 4, 5])
        question = (
            f"Find the top {top_k} customers in city '{city}' by total net item revenue "
            f"from 'completed' orders only. Net item revenue for each line is "
            f"quantity * unit_price * (1 - COALESCE(discount, 0)). "
            f"Return columns: customer_id, name, ROUND(net_revenue, 2). "
            f"Order by net_revenue DESC, customer_id ASC. Limit {top_k}."
        )
        ref_sql = (
            "SELECT c.customer_id, c.name, "
            "ROUND(SUM(oi.quantity * p.unit_price * (1.0 - COALESCE(oi.discount, 0.0))), 2) AS net_revenue "
            "FROM customers c "
            "JOIN orders o ON o.customer_id = c.customer_id "
            "JOIN order_items oi ON oi.order_id = o.order_id "
            "JOIN products p ON p.product_id = oi.product_id "
            f"WHERE c.city = '{city}' AND o.status = 'completed' "
            "GROUP BY c.customer_id, c.name "
            "ORDER BY net_revenue DESC, c.customer_id ASC "
            f"LIMIT {top_k}"
        )
        return TaskSpec(
            seed=seed,
            template="top_customers_net_revenue",
            question=question,
            reference_sql=ref_sql,
            order_sensitive=True,
            public_db_seed=public_db_seed,
            shadow_db_seed=shadow_db_seed,
            expected_columns=3,
        )

    if template_idx == 1:
        start_month = rng.choice([1, 2, 3])
        end_month = start_month + 2
        start_date = f"2025-{start_month:02d}-01"
        end_date = f"2025-{end_month:02d}-28"
        min_rev = rng.choice([150, 200, 250])
        question = (
            f"For 'completed' orders with order_date between '{start_date}' and '{end_date}' (inclusive), "
            f"find each product category whose total net item revenue is strictly greater than {min_rev}. "
            f"Net item revenue is quantity * unit_price * (1 - COALESCE(discount, 0)). "
            f"Return columns: category, distinct_order_count (COUNT DISTINCT order_id), ROUND(net_revenue, 2). "
            f"Order by net_revenue DESC, category ASC."
        )
        ref_sql = (
            "SELECT p.category, COUNT(DISTINCT o.order_id) AS distinct_order_count, "
            "ROUND(SUM(oi.quantity * p.unit_price * (1.0 - COALESCE(oi.discount, 0.0))), 2) AS net_revenue "
            "FROM orders o "
            "JOIN order_items oi ON oi.order_id = o.order_id "
            "JOIN products p ON p.product_id = oi.product_id "
            f"WHERE o.status = 'completed' AND o.order_date BETWEEN '{start_date}' AND '{end_date}' "
            "GROUP BY p.category "
            f"HAVING SUM(oi.quantity * p.unit_price * (1.0 - COALESCE(oi.discount, 0.0))) > {min_rev} "
            "ORDER BY net_revenue DESC, p.category ASC"
        )
        return TaskSpec(
            seed=seed,
            template="category_net_revenue_threshold",
            question=question,
            reference_sql=ref_sql,
            order_sensitive=True,
            public_db_seed=public_db_seed,
            shadow_db_seed=shadow_db_seed,
            expected_columns=3,
        )

    if template_idx == 2:
        tier = rng.choice(TIERS)
        question = (
            f"List all customers with tier = '{tier}' who have ZERO 'completed' orders "
            f"(they may have no orders at all, or only 'cancelled'/'refunded' orders). "
            f"Return columns: customer_id, name, city. "
            f"Order by customer_id ASC."
        )
        ref_sql = (
            "SELECT c.customer_id, c.name, c.city "
            "FROM customers c "
            f"WHERE c.tier = '{tier}' "
            "AND NOT EXISTS ("
            "  SELECT 1 FROM orders o "
            "  WHERE o.customer_id = c.customer_id AND o.status = 'completed'"
            ") "
            "ORDER BY c.customer_id ASC"
        )
        return TaskSpec(
            seed=seed,
            template="tier_zero_completed_customers",
            question=question,
            reference_sql=ref_sql,
            order_sensitive=True,
            public_db_seed=public_db_seed,
            shadow_db_seed=shadow_db_seed,
            expected_columns=3,
        )

    if template_idx == 3:
        category = rng.choice(CATEGORIES)
        min_qty = rng.choice([5, 8, 10])
        question = (
            f"For products in category '{category}', compute total units sold and average effective discount "
            f"across 'completed' orders only (treat NULL discount as 0.0). "
            f"Keep only products with total_qty >= {min_qty}. "
            f"Return columns: product_id, name, total_qty, ROUND(AVG(COALESCE(discount, 0.0)), 4). "
            f"Order by total_qty DESC, product_id ASC."
        )
        ref_sql = (
            "SELECT p.product_id, p.name, SUM(oi.quantity) AS total_qty, "
            "ROUND(AVG(COALESCE(oi.discount, 0.0)), 4) AS avg_discount "
            "FROM products p "
            "JOIN order_items oi ON oi.product_id = p.product_id "
            "JOIN orders o ON o.order_id = oi.order_id "
            f"WHERE p.category = '{category}' AND o.status = 'completed' "
            "GROUP BY p.product_id, p.name "
            f"HAVING SUM(oi.quantity) >= {min_qty} "
            "ORDER BY total_qty DESC, p.product_id ASC"
        )
        return TaskSpec(
            seed=seed,
            template="product_avg_effective_discount",
            question=question,
            reference_sql=ref_sql,
            order_sensitive=True,
            public_db_seed=public_db_seed,
            shadow_db_seed=shadow_db_seed,
            expected_columns=4,
        )

    if template_idx == 4:
        city = rng.choice(CITIES)
        question = (
            f"For customers in city '{city}', summarize 'completed' orders by month (YYYY-MM via SUBSTR(order_date, 1, 7)). "
            f"Compute the number of completed orders and total order value = net item revenue + shipping_fee "
            f"(count each order's shipping_fee ONCE, not once per item). "
            f"Return columns: month, order_count, ROUND(total_value, 2). "
            f"Order by month ASC."
        )
        ref_sql = (
            "WITH order_totals AS ("
            "  SELECT o.order_id, SUBSTR(o.order_date, 1, 7) AS month, o.shipping_fee, "
            "  SUM(oi.quantity * p.unit_price * (1.0 - COALESCE(oi.discount, 0.0))) AS item_rev "
            "  FROM orders o "
            "  JOIN customers c ON c.customer_id = o.customer_id "
            "  JOIN order_items oi ON oi.order_id = o.order_id "
            "  JOIN products p ON p.product_id = oi.product_id "
            f"  WHERE c.city = '{city}' AND o.status = 'completed' "
            "  GROUP BY o.order_id, month, o.shipping_fee"
            ") "
            "SELECT month, COUNT(*) AS order_count, ROUND(SUM(item_rev + shipping_fee), 2) AS total_value "
            "FROM order_totals "
            "GROUP BY month "
            "ORDER BY month ASC"
        )
        return TaskSpec(
            seed=seed,
            template="monthly_net_sales_with_shipping",
            question=question,
            reference_sql=ref_sql,
            order_sensitive=True,
            public_db_seed=public_db_seed,
            shadow_db_seed=shadow_db_seed,
            expected_columns=3,
        )

    # template_idx == 5
    min_orders = rng.choice([2, 3])
    question = (
        f"Find customers who have at least {min_orders} 'completed' orders AND whose total net item revenue "
        f"(from 'completed' orders) is strictly greater than the average total net item revenue "
        f"across all customers who have at least 1 'completed' order. "
        f"Return columns: customer_id, name, completed_orders, ROUND(net_revenue, 2). "
        f"Order by net_revenue DESC, customer_id ASC."
    )
    ref_sql = (
        "WITH cust_rev AS ("
        "  SELECT c.customer_id, c.name, COUNT(DISTINCT o.order_id) AS completed_orders, "
        "  SUM(oi.quantity * p.unit_price * (1.0 - COALESCE(oi.discount, 0.0))) AS net_revenue "
        "  FROM customers c "
        "  JOIN orders o ON o.customer_id = c.customer_id "
        "  JOIN order_items oi ON oi.order_id = o.order_id "
        "  JOIN products p ON p.product_id = oi.product_id "
        "  WHERE o.status = 'completed' "
        "  GROUP BY c.customer_id, c.name"
        ") "
        "SELECT customer_id, name, completed_orders, ROUND(net_revenue, 2) AS net_revenue "
        "FROM cust_rev "
        f"WHERE completed_orders >= {min_orders} "
        "AND net_revenue > (SELECT AVG(net_revenue) FROM cust_rev) "
        "ORDER BY net_revenue DESC, customer_id ASC"
    )
    return TaskSpec(
        seed=seed,
        template="repeat_buyers_above_avg",
        question=question,
        reference_sql=ref_sql,
        order_sensitive=True,
        public_db_seed=public_db_seed,
        shadow_db_seed=shadow_db_seed,
        expected_columns=4,
    )


def format_prompt(task: TaskSpec) -> str:
    """Build the model prompt with schema, task instructions, and strict output format."""
    return (
        "You are a SQLite analyst. Write ONE read-only SQLite SELECT query to answer the question.\n\n"
        "Database schema:\n"
        f"{SCHEMA_SQL.strip()}\n\n"
        f"Question:\n{task.question}\n\n"
        "Rules:\n"
        "- Output exactly ONE <sql>...</sql> block containing a single SELECT (or WITH ... SELECT) query.\n"
        "- Do not include multiple <sql> blocks or multiple statements separated by semicolons.\n"
        "- Use SQLite syntax only.\n"
    )


@dataclass
class EpisodeState:
    task: TaskSpec
    prompt: str
    done: bool = False
    steps: int = 0
    last_action: str | None = None
    verdict: dict[str, Any] = field(default_factory=dict)


class SQLiteShopEnv:
    """Four-part environment: reset(seed), actions, step(action), verify(state)."""

    actions = "Single response containing exactly one <sql>SELECT ...</sql> block."

    def __init__(self) -> None:
        self.state: EpisodeState | None = None

    def reset(self, seed: int) -> dict[str, Any]:
        task = generate_task(seed)
        prompt = format_prompt(task)
        self.state = EpisodeState(task=task, prompt=prompt)
        return {
            "seed": seed,
            "template": task.template,
            "prompt": prompt,
            "schema": SCHEMA_SQL.strip(),
            "actions": self.actions,
        }

    def reference_solution(self) -> str:
        if self.state is None:
            raise RuntimeError("Call reset(seed) before reference_solution().")
        return f"<sql>\n{self.state.task.reference_sql}\n</sql>"

    def step(self, action: str) -> dict[str, Any]:
        if self.state is None:
            raise RuntimeError("Call reset(seed) before step(action).")
        if self.state.done:
            raise RuntimeError("Episode already done. Call reset(seed) first.")

        from src.verifier import verify_v2

        verdict = verify_v2(self.state.task, action)
        self.state.steps += 1
        self.state.last_action = action
        self.state.done = True
        self.state.verdict = verdict
        return {
            "done": True,
            "steps": self.state.steps,
            "verdict": verdict,
        }
