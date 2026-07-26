# ── Build stage ──────────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /app

# Cài system dependencies cần thiết cho chromadb (Rust bindings)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# ── Runtime stage ───────────────────────────────────────────────────────────
FROM python:3.11-slim

WORKDIR /app

# Copy packages từ builder (không cần build tools ở runtime)
COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Copy source code
COPY . .

# Tạo thư mục dữ liệu (volume mount sẽ che phủ nếu cần)
RUN mkdir -p logs data/cache data/eval data/pending data/raw chroma_db

# Environment: dùng env file khi chạy docker-compose
# ENV_FILE=.env được chỉ định trong docker-compose.yml

# Bot lắng nghe Telegram polling — không cần expose port
# HEALTHCHECK dùng curl hoặc python script nội bộ
HEALTHCHECK --interval=60s --timeout=10s --retries=3 \
    CMD python -c "from bot.healthcheck import check_health; r=check_health(); exit(0 if r['ok'] else 1)" \
    || exit 1

# Khởi động bot
CMD ["python", "-m", "bot.telegram_bot"]
