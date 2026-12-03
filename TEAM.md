# Team

LAB 19 · Dataset từ environment của bạn. Nhóm 1–3 người · 105 phút trong buổi · nộp 12:45–13:00.

Hai phần: **environment** (task + verifier) và **dataset** (sinh → chấm → lọc). Nộp ba thứ: code, dataset, README một trang. Cách chấm: [RUBRIC.md](RUBRIC.md).

## Thông tin nhóm

- Tên nhóm (`TenNhom`, không dấu, không khoảng trắng): `NgoMinhCuong`
- Lớp: `L3B`
- Nơi nộp (repo, notebook hoặc thư mục; hình thức tự do, miễn người khác mở ra và hiểu được): `https://github.com/ngominhcuong/K5-L3B-Track3-DAY19-NgoMinhCuong-2A202603954-SyntheticDatasetLab`
- Task nhóm chọn: `SQLiteShopEnv` — sinh và kiểm chứng truy vấn SQLite phân tích bán lẻ (6 nhóm bài toán có ràng buộc, chống gian lận bằng Shadow DB + SQLite read-only authorizer).

## Thành viên

| STT | Họ và tên | MSSV | Vai |
| --: | --------- | ---- | --- |
|   1 | Ngô Minh Cường | 2A202603954 | Toàn bộ (Environment, Verifier + Red-team, Dataset & README) |
|   2 |           |      |     |
|   3 |           |      |     |

## Cá nhân

## NgoMinhCuong-2A202603954

### Phần việc phụ trách

Phụ trách cả Phần 1 (Environment + Verifier + Red-team) và Phần 2 (Sinh rollout, chấm, lọc, chấm tay kiểm chéo và viết README):
- `src/env.py`: `SQLiteShopEnv` (`reset`, `actions`, `step`, `reference_solution`), sinh DB deterministic và 6 nhóm bài toán SQL.
- `src/verifier.py`: `verify_v1` (baseline ngây thơ) và `verify_v2` (đã vá).
- `src/redteam.py` & `data/redteam_report.json`: 8 ca thử lừa verifier so sánh v1 vs v2.
- `src/verify_env.py`: script kiểm chứng 60 seed bằng lời giải tham chiếu + chạy red-team.
- `src/generate.py` & `src/filter_stats.py`: sinh rollout bằng `lfm2.5-24b-a2b` (Liquid AI API), chấm lại bằng v2, dedupe, xuất `kept.jsonl`, `rejected.jsonl`, `dpo_pairs.jsonl`, `stats.json` và `audit_sample.json`.

### Đóng góp cụ thể

- **Task & Verifier:** Task yêu cầu sinh đúng 1 truy vấn SQLite `SELECT` trên 4 bảng bán lẻ có `NULL` discount, đơn hủy/hoàn tiền và bẫy fan-out `shipping_fee`. `verify_v2` kiểm: đúng 1 block SQL (`<sql>` hoặc ```` ```sql ````), đơn câu lệnh, chỉ `SELECT`/`WITH`, SQLite read-only authorizer, giới hạn timeout qua progress handler, khớp kết quả có thứ tự trên cả Public DB và Shadow DB độc lập.
- **Red-team:** Đã thử 8 ca biên; `verify_v1` bị lách 3/8 ca (`multi_answer_spam`, `hardcoded_public_snapshot`, `dml_side_effect_injection`). `verify_v2` đã vá cả 3 lỗ hổng này (0/8 ca lách được).
- **Dataset:** Chạy `lfm2.5-24b-a2b` (`temperature=0.7`, `max_tokens=4096`) trên 18 task × 4 lượt = **72 lượt**. Verifier v2 chấm **51 PASS (70.83%)**, giữ **44 mẫu** sau dedupe (`data/kept.jsonl`), loại **21 mẫu** (`data/rejected.jsonl`: 20 `wrong_result_public`, 1 `empty_output`), trích **3 cặp DPO** (`data/dpo_pairs.jsonl`). Kiểm chéo 20 mẫu ngẫu nhiên (`data/audit_sample.json`) đồng ý **20/20** với verifier và phát hiện nguyên nhân chính của các ca FAIL là 2 nhóm bài CTE không lặp lại công thức `discount` dạng tỉ lệ.
- **AI coding assistant:** Có sử dụng AI coding assistant để hỗ trợ viết mã nguồn và tài liệu; đã tự chạy kiểm chứng toàn bộ lệnh và kiểm tra số liệu thực tế.

### Bằng chứng

- Mã nguồn & dữ liệu: `src/env.py`, `src/verifier.py`, `src/redteam.py`, `src/verify_env.py`, `src/generate.py`, `src/filter_stats.py`, `data/raw_rollouts.jsonl`, `data/kept.jsonl`, `data/rejected.jsonl`, `data/dpo_pairs.jsonl`, `data/stats.json`, `data/redteam_report.json`, `data/audit_sample.json`.
- Lệnh tái lập cho người chấm:
  - `python -m src.verify_env --n-seeds 60` → `60/60 PASS (empty_pub=0, empty_shd=0)` và `Red-team suite (8 cases): v1 exploited=3, v2 exploited=0`.
  - `python -m src.filter_stats --audit-sample 20` → tính lại chính xác `72` lượt, `51` PASS, `44` giữ sau dedupe, `21` loại, `3` cặp DPO.
