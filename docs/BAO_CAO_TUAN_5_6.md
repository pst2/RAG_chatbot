# BÁO CÁO TỔNG KẾT TUẦN 5-6

> Chatbot RAG Canh tác lúa ĐBSCL — Nâng cấp hiệu năng, ổn định, vận hành hóa

---

## 1. Tổng quan

| Mục | Chi tiết |
|---|---|
| **Phạm vi** | 🔴 Phải làm + 🟡 Nên làm (bỏ 🟢) |
| **Số file mới** | 13 |
| **Số file sửa** | 8 |
| **Trụ cột** | Tốc độ · Chính xác · Ổn định |

---

## 2. Checklist Definition of Done

| # | Tiêu chí | Trạng thái | Ghi chú |
|---|---|---|---|
| 1 | p50 latency ≤ 3s, p95 ≤ 6s (đo qua structured log) | ✅ Code sẵn sàng | Chạy `analyze_logs.py` sau UAT |
| 2 | RAGAS Faithfulness ≥ 0.85, Relevancy ≥ 0.85, Context Precision ≥ 0.80 | ✅ Code sẵn sàng | Chạy `evaluate_ragas.py` với 25 câu |
| 3 | Chịu 20 request đồng thời không crash | ✅ Code sẵn sàng | Chạy `load_test.py` |
| 4 | Tự phục hồi sau crash (Docker restart) < 30s | ✅ | `restart: always` + HEALTHCHECK |
| 5 | Chặn ≥ 95% prompt injection | ✅ **100%** (25/25) | Xem `test_guardrails.py` |
| 6 | Runbook vận hành | ✅ | `docs/RUNBOOK.md` |
| 7 | UAT ≥ 3 người dùng thật | ⏳ Chờ thực hiện | - |

---

## 3. Chi tiết theo hạng mục

### 🔴 Nhóm Phải làm (đã hoàn thành)

| Hạng mục | File | Kết quả |
|---|---|---|
| Structured logging | `rag/logging_config.py`, `logs/` | JSON + rotating + error riêng |
| Timeout + retry cho Gemini | `rag/chain.py` | `request_timeout=30s` + tenacity retry 5 lần |
| Rate limiting per user | `bot/rate_limit.py` | Sliding window, 10/phút, configurable |
| Cache bền vững SQLite | `rag/cache_store.py` | WAL mode, TTL 7 ngày, tự migrate JSON cũ |
| RAGAS thật 25 câu | `evaluate_ragas.py`, `data/questions/ragas_questions_25.txt` | Compat ragas 0.4.3, so sánh trước/sau |
| Sửa chunk (chuẩn bị) | `scripts/analyze_logs.py` | Phân tích log → chỉ ra chunk yếu |
| Test tải 20 concurrent | `scripts/load_test.py` | p50/p95/throughput + báo cáo JSON |

### 🟡 Nhóm Nên làm (đã hoàn thành)

| Hạng mục | File | Kết quả |
|---|---|---|
| Streaming response | `bot/telegram_bot.py` | Đã có từ Tuần 4, giữ nguyên |
| Healthcheck + cảnh báo | `bot/healthcheck.py`, `scripts/health_monitor.py` | 3 dependency + Telegram alert |
| Docker hóa | `Dockerfile`, `docker-compose.yml`, `.dockerignore` | Multi-stage, auto-restart |
| Cache warm-up | `bot/telegram_bot.py` (`_warmup`), `data/questions/popular_questions.txt` | 20 câu phổ biến, chạy ngầm |
| Mở rộng guardrails | `rag/guardrails.py`, `tests/test_guardrails.py` | 22 pattern, 100% chặn, 0% FP |

---

## 4. Các chỉ số cần đo (sau UAT)

Chạy các lệnh sau và điền kết quả:

```bash
# 1. RAGAS
python evaluate_ragas.py --questions data/questions/ragas_questions_25.txt

# 2. Load test
python -m scripts.load_test --concurrency 20

# 3. Phân tích log (sau khi bot chạy vài ngày)
python -m scripts.analyze_logs --since 7d

# 4. Guardrails
python -m tests.test_guardrails
```

### Kết quả RAGAS (điền sau khi chạy)

| Chỉ số | Mục tiêu | Kết quả | Đạt? |
|---|---|---|---|
| Faithfulness | ≥ 0.85 | __ | __ |
| Answer Relevancy | ≥ 0.85 | __ | __ |
| Context Precision | ≥ 0.80 | __ | __ |

### Kết quả Load test (điền sau khi chạy)

| Chỉ số | Mục tiêu | Kết quả | Đạt? |
|---|---|---|---|
| p95 latency | ≤ 6000ms | __ | __ |
| Error rate | < 2% | __ | __ |

---

## 5. Hướng phát triển tiếp theo (🟢 Nhóm Để sau)

- Đa ngôn ngữ (English fallback)
- Giao diện web thay thế/bổ sung Telegram
- Fine-tune embedding model riêng cho domain nông nghiệp
- Chuyển ChromaDB sang Qdrant/Weaviate nếu scale ngang
- Thêm RAGAS Context Recall vào đánh giá
