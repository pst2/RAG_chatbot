"""
Cấu hình trung tâm cho toàn bộ hệ thống Chatbot RAG.
Mọi module khác import từ đây thay vì tự đọc os.environ.

Tuần 5-6 bổ sung:
  - Logging có cấu trúc (LOG_DIR, LOG_LEVEL, ...)
  - Timeout & fallback model cho Gemini
  - Rate limiting per user
  - Cache bền vững SQLite + TTL
  - Healthcheck & cảnh báo Admin
"""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent

# ---- Gemini ----
# Sửa: gemini-3.5-flash không phải model hợp lệ của Google → đổi mặc định sang 2.0-flash
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_CHAT_MODEL = os.getenv("GEMINI_CHAT_MODEL", "gemini-2.0-flash")
# Model dự phòng khi model chính gặp lỗi 404/quota (Tuần 5-6, Ngày 4)
GEMINI_FALLBACK_MODEL = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-1.5-flash")
GEMINI_EMBED_MODEL = os.getenv("GEMINI_EMBED_MODEL", "models/text-embedding-004")
MAX_TOKENS = int(os.getenv("MAX_TOKENS", "1024"))
# Timeout cho mỗi lời gọi Gemini (giây) — tránh bot "treo" vô thời hạn (Tuần 5-6, Ngày 4)
GEMINI_REQUEST_TIMEOUT = int(os.getenv("GEMINI_REQUEST_TIMEOUT", "30"))
# Cho phép tự động fallback sang model dự phòng khi model chính lỗi (Ngày 4)
GEMINI_FALLBACK_ENABLED = os.getenv("GEMINI_FALLBACK_ENABLED", "true").lower() == "true"

# ---- Web search fallback (Tuần 4) ----
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")
WHITELIST_DOMAINS = [
    "gov.vn",
    "vaas.vn",       # Viện Khoa học Nông nghiệp Việt Nam
    "mard.gov.vn",   # Bộ Nông nghiệp
    "vukhuyennong.gov.vn",
]

# ---- Telegram (Tuần 3) ----
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
ADMIN_IDS = {
    int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()
}

# ---- ChromaDB ----
CHROMA_PERSIST_DIR = str(BASE_DIR / os.getenv("CHROMA_PERSIST_DIR", "./chroma_db"))
CHROMA_COLLECTION_MAIN = os.getenv("CHROMA_COLLECTION_MAIN", "rice_knowledge_base")
CHROMA_COLLECTION_PENDING = os.getenv("CHROMA_COLLECTION_PENDING", "hop_thu_cho_duyet")

# ---- Chunking (Tuần 1) ----
CHUNK_SIZE = 800
CHUNK_OVERLAP = 150

# ---- Bộ nhớ hội thoại (Tuần 5 - tối ưu chi phí) ----
MEMORY_WINDOW = int(os.getenv("MEMORY_WINDOW", "6"))

# ---- Nơi lưu dữ liệu thô & hàng chờ duyệt ----
RAW_DATA_DIR = BASE_DIR / "data" / "raw"
PENDING_STORE_PATH = BASE_DIR / "data" / "pending" / "pending_items.json"
# Cache JSON cũ (sẽ tự migrate sang SQLite ở lần chạy đầu — Ngày 6)
CACHE_STORE_PATH = BASE_DIR / "data" / "pending" / "answer_cache.json"

# ---- Structured Logging (Ngày 1) ----
LOG_DIR = BASE_DIR / os.getenv("LOG_DIR", "./logs")
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
LOG_FILE_MAX_MB = int(os.getenv("LOG_FILE_MAX_MB", "10"))
LOG_BACKUP_COUNT = int(os.getenv("LOG_BACKUP_COUNT", "7"))
# Định dạng log: "json" (mặc định, cho phân tích) hoặc "text" (dễ đọc console)
LOG_FORMAT = os.getenv("LOG_FORMAT", "json").lower()

# ---- Cache bền vững (Ngày 6) ----
# SQLite thay JSON để chịu restart & query nhanh. Mặc định 7 ngày (kế hoạch Ngày 6).
SQLITE_CACHE_PATH = BASE_DIR / os.getenv("SQLITE_CACHE_PATH", "./data/cache/answer_cache.db")
CACHE_TTL_DAYS = int(os.getenv("CACHE_TTL_DAYS", "7"))

# ---- Rate limiting (Ngày 4) ----
# Giới hạn số câu hỏi mỗi user trong cửa thời gian trượt (sliding window)
RATE_LIMIT_PER_MIN = int(os.getenv("RATE_LIMIT_PER_MIN", "10"))
RATE_LIMIT_WINDOW = int(os.getenv("RATE_LIMIT_WINDOW", "60"))  # giây

# ---- Cache warm-up (Ngày 8) ----
POPULAR_QUESTIONS_PATH = BASE_DIR / os.getenv(
    "POPULAR_QUESTIONS_PATH", "./data/questions/popular_questions.txt"
)

# ---- Healthcheck & cảnh báo (Ngày 6-7) ----
# Có gửi cảnh báo cho Admin qua Telegram khi healthcheck fail không?
HEALTHCHECK_ALERT_ADMIN = os.getenv("HEALTHCHECK_ALERT_ADMIN", "true").lower() == "true"
HEALTHCHECK_INTERVAL_MIN = int(os.getenv("HEALTHCHECK_INTERVAL_MIN", "15"))
# Timeout cho từng dependency check (giây)
HEALTHCHECK_TIMEOUT = int(os.getenv("HEALTHCHECK_TIMEOUT", "10"))


def validate_config(require_telegram: bool = False):
    """Kiểm tra nhanh các biến bắt buộc, báo lỗi rõ ràng thay vì lỗi khó hiểu ở giữa chừng."""
    missing = []
    if not GEMINI_API_KEY:
        missing.append("GEMINI_API_KEY")
    if require_telegram and not TELEGRAM_BOT_TOKEN:
        missing.append("TELEGRAM_BOT_TOKEN")
    if missing:
        raise EnvironmentError(
            f"Thiếu biến môi trường: {', '.join(missing)}. "
            f"Hãy copy .env.example thành .env và điền giá trị thật."
        )
