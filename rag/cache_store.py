import json
import re
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
import config
_mem_lock = threading.Lock()
_db_lock = threading.Lock()
_memory_cache: dict = {}
_conn: sqlite3.Connection | None = None
_migrated = False

def _get_conn() -> sqlite3.Connection:
    global _conn
    if _conn is not None:
        return _conn
    Path(config.SQLITE_CACHE_PATH).parent.mkdir(parents=True, exist_ok=True)
    _conn = sqlite3.connect(str(config.SQLITE_CACHE_PATH), check_same_thread=False, isolation_level=None)
    _conn.execute('PRAGMA journal_mode=WAL')
    _conn.execute('PRAGMA synchronous=NORMAL')
    _conn.execute('\n        CREATE TABLE IF NOT EXISTS answer_cache (\n            key        TEXT PRIMARY KEY,\n            answer     TEXT NOT NULL,\n            question   TEXT,\n            created_at TEXT NOT NULL,\n            hits       INTEGER DEFAULT 0\n        )\n    ')
    _conn.execute('CREATE INDEX IF NOT EXISTS idx_created_at ON answer_cache(created_at)')
    return _conn

def _ensure_migrated():
    global _migrated
    if _migrated:
        return
    _migrated = True
    json_path = config.CACHE_STORE_PATH
    if not json_path.exists():
        return
    migrated_marker = json_path.with_suffix('.json.migrated')
    if migrated_marker.exists():
        return
    try:
        with open(json_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return
    if not isinstance(data, dict) or not data:
        return
    conn = _get_conn()
    now = datetime.now().isoformat(timespec='seconds')
    imported = 0
    for (key, entry) in data.items():
        try:
            if isinstance(entry, str):
                (answer, ts) = (entry, now)
            elif isinstance(entry, dict):
                answer = entry.get('answer', '')
                ts = entry.get('timestamp', now)
            else:
                continue
            if not answer:
                continue
            conn.execute('INSERT OR IGNORE INTO answer_cache (key, answer, question, created_at, hits) VALUES (?, ?, ?, ?, 0)', (key, answer, None, ts))
            imported += 1
        except sqlite3.Error:
            continue
    try:
        json_path.rename(migrated_marker)
        import logging
        logging.getLogger(__name__).info(f'cache.migrate: imported {imported} entries from JSON → SQLite')
    except OSError:
        pass

def _normalize_key(question: str) -> str:
    key = question.strip().lower()
    key = re.sub('[?!.]+$', '', key)
    key = re.sub('\\s+', ' ', key)
    return key

def _is_valid(ts_iso: str) -> bool:
    if not ts_iso:
        return False
    try:
        created = datetime.fromisoformat(ts_iso)
        return datetime.now() - created <= timedelta(days=config.CACHE_TTL_DAYS)
    except ValueError:
        return False

def get_cached_answer(question: str):
    _ensure_migrated()
    key = _normalize_key(question)
    with _mem_lock:
        entry = _memory_cache.get(key)
        if entry is not None:
            if _is_valid(entry['ts']):
                return entry['answer']
            _memory_cache.pop(key, None)
    with _db_lock:
        conn = _get_conn()
        row = conn.execute('SELECT answer, created_at FROM answer_cache WHERE key = ?', (key,)).fetchone()
    if row is None:
        return None
    (answer, created_at) = row
    if not _is_valid(created_at):
        with _db_lock:
            _get_conn().execute('DELETE FROM answer_cache WHERE key = ?', (key,))
        return None
    with _mem_lock:
        _memory_cache[key] = {'answer': answer, 'ts': created_at}
    try:
        with _db_lock:
            _get_conn().execute('UPDATE answer_cache SET hits = hits + 1 WHERE key = ?', (key,))
    except sqlite3.Error:
        pass
    return answer

def set_cached_answer(question: str, answer: str):
    _ensure_migrated()
    key = _normalize_key(question)
    now = datetime.now().isoformat(timespec='seconds')
    with _mem_lock:
        _memory_cache[key] = {'answer': answer, 'ts': now}
    with _db_lock:
        conn = _get_conn()
        conn.execute('INSERT OR REPLACE INTO answer_cache (key, answer, question, created_at, hits) VALUES (?, ?, ?, ?, COALESCE(  (SELECT hits FROM answer_cache WHERE key = ?), 0))', (key, answer, question[:200], now, key))

def cleanup_expired() -> int:
    _ensure_migrated()
    cutoff = (datetime.now() - timedelta(days=config.CACHE_TTL_DAYS)).isoformat()
    with _db_lock:
        cur = _get_conn().execute('DELETE FROM answer_cache WHERE created_at < ?', (cutoff,))
        return cur.rowcount or 0

def warmup(questions: list[str]) -> dict:
    from rag.chain import answer_question
    stats = {'total': len(questions), 'newly_cached': 0, 'already_cached': 0, 'errors': 0}
    for q in questions:
        q = q.strip()
        if not q:
            continue
        if get_cached_answer(q) is not None:
            stats['already_cached'] += 1
            continue
        try:
            answer_question(q)
            stats['newly_cached'] += 1
        except Exception:
            stats['errors'] += 1
    return stats

def stats() -> dict:
    _ensure_migrated()
    with _db_lock:
        conn = _get_conn()
        total = conn.execute('SELECT COUNT(*) FROM answer_cache').fetchone()[0]
        with _mem_lock:
            mem_count = len(_memory_cache)
        top = conn.execute('SELECT question, hits FROM answer_cache WHERE question IS NOT NULL ORDER BY hits DESC LIMIT 5').fetchall()
    return {'total_entries': total, 'memory_entries': mem_count, 'ttl_days': config.CACHE_TTL_DAYS, 'db_path': str(config.SQLITE_CACHE_PATH), 'top_hit': [{'q': q, 'hits': h} for (q, h) in top if q]}

def reset_all() -> None:
    with _mem_lock:
        _memory_cache.clear()
    with _db_lock:
        _get_conn().execute('DELETE FROM answer_cache')
