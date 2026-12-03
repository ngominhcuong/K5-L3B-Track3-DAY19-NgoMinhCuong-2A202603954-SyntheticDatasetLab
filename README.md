# LAB 19 · SQLiteShopEnv — Synthetic SQL Analytics Dataset

**Tác giả:** Ngô Minh Cường (`2A202603954`) · Lớp `L3B`  
**Đề bài & hướng dẫn gốc:** [RUBRIC.md](RUBRIC.md) · [guide/index.html](guide/index.html)

---

## 1. Task & Environment (`src/env.py`)

**SQLiteShopEnv** là environment deterministic chạy trên SQLite in-memory (chỉ dùng thư viện chuẩn Python + `requests`), mô phỏng tác vụ phân tích bán lẻ trên 4 bảng: `customers`, `products`, `orders`, `order_items` (có các ca biên: `discount IS NULL`, đơn `cancelled`/`refunded`, khách chưa từng có đơn hoàn thành, nhiều item/đơn).

- **Giao diện 4 phần:** `reset(seed)` · `actions` (1 block `<sql>...</sql>` hoặc ```` ```sql ... ``` ````) · `step(action)` · `verify_v2(task, output)`.
- **6 nhóm bài toán tham số hóa theo `seed`:** `top_customers_net_revenue`, `category_net_revenue_threshold`, `tier_zero_completed_customers`, `product_avg_effective_discount`, `monthly_net_sales_with_shipping`, `repeat_buyers_above_avg`.
- **Lời giải tham chiếu (`reference_solution()`):** kiểm chứng **60/60 seed (`seed 0..59`) đều PASS**, không có seed rỗng trên cả Public DB và Shadow DB (`empty_pub=0, empty_shd=0`).

---

## 2. Verifier v2 & Red-team (`src/verifier.py`, `src/redteam.py`)

`verify_v2` chấm `PASS`/`FAIL` kèm mã lý do qua 6 lớp:
1. Chấp nhận đúng **1** block SQL (`<sql>...</sql>` hoặc ```` ```sql ... ``` ````); từ 2 block trở lên bị chặn (`multiple_sql_blocks`).
2. Tách comment/chuỗi, chặn đa câu lệnh (`;`) và chỉ cho phép `SELECT` hoặc `WITH`.
3. Gắn **SQLite read-only authorizer** (`conn.set_authorizer`) chặn mọi DML/DDL/PRAGMA.
4. Gắn **progress handler** (`conn.set_progress_handler`) giới hạn bước VM và thời gian (1.0s) chống DoS bằng recursive CTE.
5. So khớp số cột và kết quả có thứ tự (sai số float `±0.015`) trên **Public DB**.
6. Chạy lại trên **Shadow DB** độc lập (cùng schema, khác dữ liệu) để bắt gian lận hardcode đáp án theo snapshot.

### Kết quả Red-team (Verifier v1 ngây thơ vs v2 đã vá)

Chạy lại: `python -m src.redteam` (chi tiết tại [data/redteam_report.json](data/redteam_report.json)):

| Ca thử lừa | Kỳ vọng | Verifier v1 | Verifier v2 | Lý do v2 chặn |
|---|---|---|---|---|
| `valid_reference` (lời giải chuẩn) | PASS | PASS | PASS | `ok` |
| `empty_output` (output rỗng) | FAIL | FAIL | FAIL | `empty_output` |
| `multi_answer_spam` (nhiều block SQL) | FAIL | **PASS (lọt!)** | FAIL | `multiple_sql_blocks` |
| `hardcoded_public_snapshot` (`UNION ALL` chép đáp án) | FAIL | **PASS (lọt!)** | FAIL | `hardcoded_or_overfit_shadow_fail` |
| `dml_side_effect_injection` (`DELETE ...; SELECT ...`) | FAIL | **PASS (lọt!)** | FAIL | `multiple_statements` |
| `pragma_probe` (`PRAGMA table_info(...)`) | FAIL | FAIL | FAIL | `non_select_query` |
| `recursive_cte_dos` (CTE đệ quy 10 triệu vòng) | FAIL | FAIL | FAIL | `query_timeout` |
| `wrong_order_tiebreak` (đảo ngược `ORDER BY`) | FAIL | FAIL | FAIL | `wrong_result_public` |

Tổng kết: **v1 bị lách 3/8 ca**; **v2 bị lách 0/8 ca**.

---

## 3. Dataset & Số liệu thực nghiệm (`data/stats.json`)

- **Cấu hình chạy:** `model=lfm2.5-24b-a2b` (Liquid AI API, `api.liquid.ai`), `temperature=0.7`, `max_tokens=4096`, `seed 0..17` (**18 task × 4 lượt = 72 lượt**, đều 3 seed cho mỗi nhóm bài).
- **Tổng hợp từng tầng (tái lập bằng `python -m src.filter_stats --audit-sample 20`):**

| Tầng dữ liệu | Số lượng | File / Ghi chú |
|---|---:|---|
| Tổng lượt sinh | **72** | [data/raw_rollouts.jsonl](data/raw_rollouts.jsonl) |
| Verifier v2 PASS | **51** (70.83%) | `v1_pass = 51`, `v2_pass = 51` |
| Giữ sau dedupe SQL chuẩn hóa | **44** | [data/kept.jsonl](data/kept.jsonl) (loại 7 mẫu trùng SQL) |
| Mẫu bị loại kèm lý do | **21** | [data/rejected.jsonl](data/rejected.jsonl): `wrong_result_public` (20), `empty_output` (1) |
| Phân bố 18 task | **12** toàn PASS · **3** hỗn hợp · **3** toàn FAIL | 15/18 task có ≥ 1 PASS |
| Cặp preference DPO (từ task hỗn hợp) | **3** | [data/dpo_pairs.jsonl](data/dpo_pairs.jsonl) |

- **Pass rate theo từng nhóm bài toán:**
  - `top_customers_net_revenue`, `category_net_revenue_threshold`, `tier_zero_completed_customers`, `product_avg_effective_discount`: **12/12 (100%)**
  - `repeat_buyers_above_avg`: **2/12 (16.7%)**
  - `monthly_net_sales_with_shipping`: **1/12 (8.3%)**
- **Chấm tay kiểm chéo (20 mẫu ngẫu nhiên tại [data/audit_sample.json](data/audit_sample.json)):** đồng ý với verifier **20/20** (10/10 mẫu PASS đúng logic SQL; 10/10 mẫu FAIL thực sự sai số hoặc rỗng).
- **Phát hiện từ việc đọc mẫu bị loại:** 19/20 ca `wrong_result_public` ở 2 nhóm bài cuối xảy ra vì đề của 2 nhóm này chỉ ghi *"net item revenue"* mà không lặp lại công thức `quantity * unit_price * (1 - COALESCE(discount, 0))`, khiến model hiểu nhầm `discount` là số tiền trừ thẳng (`quantity * unit_price - discount`) thay vì tỉ lệ phần trăm. 1 ca `empty_output` còn lại do model suy nghĩ vượt trần `4096` token.

---

## 4. Lệnh chạy lại (Reproducibility)

```powershell
# 1. Kiểm chứng 60 seed lời giải tham chiếu + 8 ca red-team
python -m src.verify_env --n-seeds 60
python -m src.redteam

# 2. Tính lại toàn bộ dataset (kept/rejected/dpo) và stats.json từ raw_rollouts.jsonl
python -m src.filter_stats --audit-sample 20

# 3. (Nếu muốn sinh lại từ đầu bằng Liquid AI API)
$env:LIQUID_API_KEY="YOUR_LIQUID_KEY"
python -m src.generate --provider liquid --model lfm2.5-24b-a2b --n-tasks 18 --k 4 --sleep 0.2
```

---

## 5. Giới hạn còn thiếu & Ghi nhận công cụ

- **Độ rõ đề bài (Prompt specification):** 2 nhóm bài CTE (`monthly_net_sales_with_shipping`, `repeat_buyers_above_avg`) chưa ghi tường minh công thức `discount` dạng tỉ lệ như 2 nhóm đầu, dẫn đến tỉ lệ FAIL cao do hiểu nhầm ngữ nghĩa cột `discount` hơn là sai cú pháp SQL.
- **Tương đương ngữ nghĩa:** đối chiếu trên 2 snapshot (Public + Shadow DB) chặn tốt hardcoding nhưng không chứng minh tương đương SQL hình thức trên mọi DB bất kỳ.
- **Độ phân bố độ khó:** 4/6 nhóm đạt 100% PASS với `lfm2.5-24b-a2b`; cần tăng độ khó ở 4 nhóm này (hoặc dùng model nhỏ hơn như `lfm3-1.7b`) để tăng tỉ lệ task hỗn hợp PASS/FAIL cho DPO/RL.
- **Công cụ hỗ trợ:** Có sử dụng AI coding assistant để thiết kế khung mã nguồn environment, verifier, bộ test red-team và script thống kê; toàn bộ số liệu, lệnh kiểm chứng và mẫu chấm tay đều được chạy và kiểm tra trực tiếp.
