import threading
import time
from collections import deque
from datetime import datetime, timezone
import config
_lock = threading.Lock()
_hits: dict[int, deque] = {}

def _prune(window: deque, now: float, window_s: int) -> deque:
    cutoff = now - window_s
    while window and window[0] < cutoff:
        window.popleft()
    return window

def check_rate_limit(user_id: int) -> tuple[bool, int, str]:
    limit = config.RATE_LIMIT_PER_MIN
    window_s = config.RATE_LIMIT_WINDOW
    now = time.time()
    with _lock:
        dq = _hits.setdefault(user_id, deque())
        _prune(dq, now, window_s)
        if len(dq) >= limit:
            oldest = dq[0]
            retry_after = max(1, int(oldest + window_s - now) + 1)
            return (False, retry_after, f'⏳ Bạn đang hỏi nhanh quá. Bot giới hạn {limit} câu / {window_s}s / mỗi người để giữ dịch vụ ổn định.\n\nVui lòng đợi khoảng {retry_after}s rồi gửi lại nhé.')
        dq.append(now)
        current_count = len(dq)
    return (True, 0, '')

def remaining(user_id: int) -> int:
    now = time.time()
    with _lock:
        dq = _hits.get(user_id)
        if dq is None:
            return config.RATE_LIMIT_PER_MIN
        _prune(dq, now, config.RATE_LIMIT_WINDOW)
        return max(0, config.RATE_LIMIT_PER_MIN - len(dq))

def reset_user(user_id: int) -> None:
    with _lock:
        _hits.pop(user_id, None)

def stats() -> dict:
    now = time.time()
    with _lock:
        active = sum((1 for dq in _hits.values() if len(_prune(dq, now, config.RATE_LIMIT_WINDOW)) > 0))
        total_tracked = sum((len(dq) for dq in _hits.values()))
    return {'active_users_in_window': active, 'total_tracked_users': len(_hits), 'total_hits_in_window': total_tracked, 'limit_per_user': config.RATE_LIMIT_PER_MIN, 'window_seconds': config.RATE_LIMIT_WINDOW}

def cleanup_all() -> None:
    with _lock:
        _hits.clear()
