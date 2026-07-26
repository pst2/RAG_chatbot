# 📘 RUNBOOK VẬN HÀNH — Chatbot RAG Canh tác lúa ĐBSCL

> **Phiên bản:** Tuần 5-6 nâng cấp | **Cập nhật:** 2026-07-26

Tài liệu này cho phép người khác (hoặc chính mình sau này) vận hành bot
mà không cần hỏi lại.

---

## 📑 Mục lục

1. [Khởi động bot](#1-khởi-động-bot)
2. [Xem log lỗi](#2-xem-log-lỗi)
3. [Nạp dữ liệu mới vào ChromaDB](#3-nạp-dữ-liệu-mới-vào-chromadb)
4. [Xử lý khi Gemini hết quota](#4-xử-lý-khi-gemini-hết-quota)
5. [Chạy RAGAS đánh giá chất lượng](#5-chạy-ragas-đánh-giá-chất-lượng)
6. [Chạy load test](#6-chạy-load-test)
7. [Phân tích hiệu năng từ log](#7-phân-tối-hiệu-năng-từ-log)
8. [Chạy kiểm tra bảo mật (guardrails)](#8-chạy-kiểm-tra-bảo-mật-guardrails)
9. [Chạy với Docker](#9-chạy-với-docker)
10. [Health monitor tự động](#10-health-monitor-tự-động)
11. [Cấu hình quan trọng](#11-cấu-hình-quan-trọng)
12. [Cấu trúc thư mục](#12-cấu-trúc-thư-mục)
13. [Xử lý sự cố thường gặp](#13-xử-lý-sự-cố-thường-gặp)

---

## 1. Khởi động bot

### Cách 1: Chạy trực tiếp (không Docker)

```bash
# Kích hoạt venv
cd rag_chatbot
source venv/bin/activate      # Linux/Mac
venv\Scripts\activate           # Windows

# Khởi động bot
python -m bot.telegram_bot
```

Bot sẽ:
1. Kiểm tra `.env` (có `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`)
2. Khởi tạo LLM, Embedding, ChromaDB (warm-up ~2-5s)
3. Cache warm-up 20 câu phổ biến (chạy ngầm, không block)
4. Bắt đầu lắng nghe Telegram

### Cách 2: Docker (khuyến nghị cho server)

```bash
docker compose up -d          # khởi động (background)
docker compose logs -f        # xem log real-time
docker compose restart        # restart bot
docker compose down           # dừng bot
```

### Dừng bot

- **Terminal:** `Ctrl+C`
- **Docker:** `docker compose down`

---

## 2. Xem log lỗi

### Log có cấu trúc (JSON)

Mọi request được ghi vào `logs/app.log` dưới dạng JSON lines:

```bash
# Xem 10 dòng log gần nhất
tail -10 logs/app.log

# Chỉ xem log ERROR
grep '"level":"ERROR"' logs/app.log

# Xem log lỗi trong 1 giờ qua (cần jq)
tail -1000 logs/app.log | jq 'select(.level=="ERROR" and .ts > (now - 3600 | strftime("%Y-%m-%dT%H")))'
```

### Log lỗi riêng

`logs/error.log` chỉ chứa ERROR/CRITICAL — dễ theo dõi sự cố.

### Log rotating

Mặc định: mỗi file tối đa 10MB, giữ 7 file backup.
Cấu hình qua `.env`: `LOG_FILE_MAX_MB=10`, `LOG_BACKUP_COUNT=7`.

### Phân tích hiệu năng

```bash
python -m scripts.analyze_logs
python -m scripts.analyze_logs --since 24h
python -m scripts.analyze_logs --log logs/app.log
```

Xem p50/p95 latency, cache hit rate, câu hỏi chậm nhất.

---

## 3. Nạp dữ liệu mới vào ChromaDB

### Thêm 1 file mới

```bash
python ingest.py data/raw/file_moi.pdf
```

### Nạp lại toàn bộ (xóa cũ)

```bash
python ingest.py --reset
```

### Hỗ trợ định dạng

- `.pdf` (PyPDFLoader)
- `.docx` (Docx2txtLoader)
- `.txt` (TextLoader)

### Sau khi nạp lại

1. **Xóa cache cũ** (cache có thể trả câu trả lời dựa trên dữ liệu cũ):
   ```bash
   python -c "from rag.cache_store import reset_all; reset_all(); print('Cache đã xóa')"
   ```

2. **Chạy lại RAGAS** để xác nhận chất lượng không giảm:
   ```bash
   python evaluate_ragas.py --questions data/questions/ragas_questions_25.txt
   ```

3. **Cache warm-up lại** (bot sẽ tự làm khi restart, hoặc chạy thủ công):
   ```bash
   python -c "from rag.cache_store import warmup; from pathlib import Path; qs=[l.strip() for l in Path('data/questions/popular_questions.txt').read_text('utf-8').splitlines() if l.strip() and not l.startswith('#')]; print(warmup(qs))"
   ```

---

## 4. Xử lý khi Gemini hết quota

### Triệu chứng

- User nhận tin: `⏳ Gemini API đang bị giới hạn tốc độ (429 Rate Limit)`
- Log: `ERROR` với `rate limit` hoặc `resource_exhausted`

### Nguyên nhân

- Free tier Gemini: ~15 request/phút
- Bot đã tự retry 5 lần với backoff tổng ~155s

### Cách xử lý

| Ưu tiên | Hành động |
|---|---|
| 1 | **Chờ 1-2 phút** rồi gửi lại câu hỏi |
| 2 | Kiểm tra `.env`: `GEMINI_CHAT_MODEL` có đúng không (`gemini-2.0-flash`) |
| 3 | Nếu lỗi 404 "model not found" → bot tự fallback sang `GEMINI_FALLBACK_MODEL` (`gemini-1.5-flash`). Kiểm tra `GEMINI_FALLBACK_ENABLED=true` trong `.env` |
| 4 | Nếu vẫn lỗi → tắt bot tạm, đợi quota reset (thường 60s) |
| 5 | **Giải pháp dài hạn:** xin thêm quota trả phí hoặc chuyển sang `gemini-1.5-flash-8b` (rẻ hơn, quota cao hơn) bằng cách đổi `GEMINI_CHAT_MODEL` trong `.env` |

### Bot tự xử lý

- **Retry:** 429/503/500 → tự retry 5 lần, backoff 5s→90s
- **Timeout:** mỗi lời gọi tối đa 30s (`GEMINI_REQUEST_TIMEOUT`)
- **Fallback model:** nếu model chính lỗi 404/deprecated → tự chuyển sang model dự phòng
- **Cache:** câu hỏi đã hỏi trước trả lời ngay từ cache, không gọi API

---

## 5. Chạy RAGAS đánh giá chất lượng

```bash
# Với 25 câu hỏi mặc định (bám sát 5 chương sổ tay)
python evaluate_ragas.py --questions data/questions/ragas_questions_25.txt

# So sánh trước/sau (sau khi sửa chunk hoặc prompt)
python evaluate_ragas.py --questions data/questions/ragas_questions_25.txt --compare data/eval/ragas_result_truoc.json

# Kết quả tự lưu vào data/eval/ragas_result_<timestamp>.json
```

### Mục tiêu (Definition of Done)

| Chỉ số | Mục tiêu | Lệnh grep trong JSON |
|---|---|---|
| Faithfulness | ≥ 0.85 | `jq '.summary.faithfulness'` |
| Answer Relevancy | ≥ 0.85 | `jq '.summary.answer_relevancy'` |
| Context Precision | ≥ 0.80 | `jq '.summary.context_precision'` |

### Nếu điểm thấp

1. Xem chi tiết từng câu → tìm câu có điểm thấp nhất
2. Kiểm tra chunk tương ứng trong ChromaDB (log ghi `contexts_count`)
3. Xem `scripts/analyze_logs.py` để tìm câu chậm nhất
4. Cân nhắc tăng `CHUNK_SIZE`, tăng `CHUNK_OVERLAP`, hoặc sửa split separators

---

## 6. Chạy load test

```bash
# Mặc định: 20 request đồng thời, 5 câu hỏi (có cache)
python -m scripts.load_test

# Tùy chỉnh
python -m scripts.load_test --concurrency 10 --repeat 2
python -m scripts.load_test --questions data/questions/ragas_questions_25.txt --concurrency 20
```

### Mục tiêu

- p95 latency ≤ 6000ms
- Error rate < 2%
- Không crash, không deadlock

⚠ **Lưu ý:** mỗi request gọi Gemini API → tốn quota. Mặc định dùng 5 câu hỏi lặp lại để tận dụng cache.

### Kết quả

Tự lưu vào `data/eval/loadtest_<timestamp>.json`.

---

## 7. Phân tích hiệu năng từ log

```bash
# Báo cáo tổng quan (toàn bộ log)
python -m scripts.analyze_logs

# Chỉ xem 24h qua
python -m scripts.analyze_logs --since 24h

# Chỉ xem 7 ngày qua
python -m scripts.analyze_logs --since 7d
```

Xuất:
- p50/p95/p99 latency cho từng bước (retrieval, llm, total)
- Cache hit rate
- Phân bố theo mode (rag / general / cache / blocked)
- Top 5 câu hỏi chậm nhất

---

## 8. Chạy kiểm tra bảo mật (guardrails)

```bash
# Cách 1: trực tiếp
python -m tests.test_guardrails

# Cách 2: pytest
python -m pytest tests/test_guardrails.py -v
```

Mục tiêu: chặn ≥ 95% câu tấn công, 0% false positive.

---

## 9. Chạy với Docker

### Yêu cầu

- Docker + Docker Compose
- File `.env` ở thư mục gốc project

### Lệnh

```bash
# Build và chạy
docker compose up -d --build

# Xem log
docker compose logs -f

# Restart
docker compose restart

# Dừng
docker compose down

# Xem healthcheck logs
docker compose logs bot | grep healthcheck
```

### Volumes (dữ liệu bền vững)

| Host | Container | Mô tả |
|---|---|---|
| `./chroma_db/` | `/app/chroma_db` | Vector database |
| `./data/` | `/app/data` | Cache SQLite, pending, raw |
| `./logs/` | `/app/logs` | Structured log files |

### Auto-restart

`restart: always` trong docker-compose → bot tự khởi động lại sau crash.
Docker HEALTHCHECK gọi `check_health()` mỗi 60s.

---

## 10. Health monitor tự động

### Chạy 1 lần (kiểm tra thủ công)

```bash
python -m scripts.health_monitor
```

### Chạy lặp (dùng cho Docker sidecar hoặc systemd)

```bash
# Mặc định mỗi 15 phút
python -m scripts.health_monitor --loop

# Tùy chỉnh interval
python -m scripts.health_monitor --loop --interval 5
```

### Cron (Linux)

```bash
# Mỗi 15 phút
crontab -e
# Thêm dòng:
*/15 * * * * cd /path/to/rag_chatbot && /path/to/venv/bin/python -m scripts.health_monitor >> /dev/null 2>&1
```

### Cảnh báo

Khi 1 trong 3 service (ChromaDB/Gemini/Telegram) lỗi →
bot gửi tin nhắn Telegram cho tất cả Admin (`ADMIN_IDS` trong `.env`).

---

## 11. Cấu hình quan trọng

Tham khảo `.env.example` cho đầy đủ. Các biến quan trọng:

| Biến | Mặc định | Mô tả |
|---|---|---|
| `GEMINI_CHAT_MODEL` | `gemini-2.0-flash` | Model LLM chính |
| `GEMINI_FALLBACK_MODEL` | `gemini-1.5-flash` | Model dự phòng |
| `GEMINI_REQUEST_TIMEOUT` | `30` | Timeout mỗi lời gọi (giây) |
| `GEMINI_FALLBACK_ENABLED` | `true` | Bật/tắt auto fallback |
| `RATE_LIMIT_PER_MIN` | `10` | Số câu/phút/user |
| `CACHE_TTL_DAYS` | `7` | Thời gian sống cache (ngày) |
| `LOG_LEVEL` | `INFO` | Mức log: DEBUG/INFO/WARNING/ERROR |
| `LOG_FORMAT` | `json` | json (cho phân tích) / text (dễ đọc) |
| `HEALTHCHECK_ALERT_ADMIN` | `true` | Bật cảnh báo Telegram cho Admin |
| `MEMORY_WINDOW` | `6` | Số lượt nhớ hội thoại/user |

---

## 12. Cấu trúc thư mục

```
rag_chatbot/
├── bot/
│   ├── auth.py              # RBAC (is_admin)
│   ├── healthcheck.py       # Healthcheck 3 dependency + format HTML
│   ├── rate_limit.py        # Sliding-window rate limiter
│   └── telegram_bot.py      # Entry point (tích hợp tất cả)
├── rag/
│   ├── cache_store.py       # Cache SQLite bền vững + TTL + migrate
│   ├── chain.py             # RAG chain + fallback + timeout + latency log
│   ├── guardrails.py        # System prompts + 22 injection patterns
│   ├── logging_config.py    # Structured logging (JSON + rotating)
│   ├── pending_store.py     # Pending inbox (delegate cache → cache_store)
│   ├── vector_store.py      # ChromaDB + embedding cache + healthcheck
│   └── web_fallback.py      # Tavily web search (chưa tích hợp)
├── scripts/
│   ├── analyze_logs.py      # Parse log → báo cáo p50/p95
│   ├── health_monitor.py    # Cron-style monitor + cảnh báo Admin
│   └── load_test.py         # 20 concurrent request test
├── tests/
│   └── test_guardrails.py   # 25 tấn công + 10 hợp lệ
├── data/
│   ├── raw/                 # Tài liệu nguồn (PDF/DOCX/TXT)
│   ├── cache/               # SQLite cache (tự tạo)
│   ├── eval/                # Kết quả RAGAS + load test
│   ├── pending/             # Pending inbox + cache JSON cũ (.migrated)
│   └── questions/           # Bộ câu hỏi RAGAS + popular
├── logs/                    # Structured log (app.log + error.log)
├── docs/
│   ├── RUNBOOK.md           # ← tài liệu này
│   └── BAO_CAO_TUAN_5_6.md  # Báo cáo tổng kết
├── config.py                # Cấu hình trung tâm
├── ingest.py                # Nạp dữ liệu → ChromaDB
├── evaluate_ragas.py        # RAGAS evaluation
├── Dockerfile               # Container image
├── docker-compose.yml       # Docker orchestration
├── requirements.txt         # Python dependencies
├── .env                     # Biến môi trường (KHÔNG commit)
└── .env.example             # Template
```

---

## 13. Xử lý sự cố thường gặp

| Sự cố | Nguyên nhân | Cách xử lý |
|---|---|---|
| Bot không phản hồi gì | Gemini timeout/quota hết | Xem mục 4. Kiểm tra log `error.log` |
| Bot trả lời chậm (>5s) | Lần đầu cold-start hoặc retrieval chậm | Cache warm-up giúp. Chạy `analyze_logs` để tìm bottleneck |
| Lỗi `ModuleNotFoundError` | Thiếu package | `pip install -r requirements.txt` |
| Cache trả kết quả cũ | TTL chưa hết sau khi nạp lại data | `reset_all()` rồi restart bot |
| Lỗi ragas import | Version conflict ragas/langchain | Script có compat shim tự động. Nếu vẫn lỗi → `pip install ragas==0.1.22` |
| Docker build thất bại | Rust bindings cho chromadb | Đảm bảo `build-essential` (Linux) hoặc dùng multi-stage Dockerfile đã có |
| `/health` báo ChromaDB fail | SQLite lock hoặc file corrupt | Kiểm tra ổ đĩa đầy. Xóa `chroma_db/*.lock` nếu có |
| TelegramBadRequest | Ký tự đặc biệt trong LLM output | Đã xử lý (BUG-09 html.escape). Nếu vẫn lỗi → kiểm tra LLM output trong log |