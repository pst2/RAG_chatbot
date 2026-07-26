import json
import threading
import uuid
from datetime import datetime
import config
config.PENDING_STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
_lock = threading.Lock()

def _load(path):
    if path.exists():
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return {}
    return {}

def _save(path, data):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def add_pending_item(question: str, draft_answer: str, sources: list) -> str:
    with _lock:
        items = _load(config.PENDING_STORE_PATH)
        item_id = uuid.uuid4().hex[:8]
        items[item_id] = {'question': question, 'draft_answer': draft_answer, 'sources': sources, 'created_at': datetime.now().isoformat(timespec='seconds'), 'status': 'pending'}
        _save(config.PENDING_STORE_PATH, items)
    return item_id

def get_pending_item(item_id: str):
    items = _load(config.PENDING_STORE_PATH)
    return items.get(item_id)

def mark_item(item_id: str, status: str):
    with _lock:
        items = _load(config.PENDING_STORE_PATH)
        if item_id in items:
            items[item_id]['status'] = status
            _save(config.PENDING_STORE_PATH, items)

def list_pending():
    items = _load(config.PENDING_STORE_PATH)
    pending = {k: v for (k, v) in items.items() if v.get('status') == 'pending'}
    return dict(sorted(pending.items(), key=lambda kv: kv[1].get('created_at', ''), reverse=True))

def get_cached_answer(question: str):
    from rag.cache_store import get_cached_answer as _get
    return _get(question)

def set_cached_answer(question: str, answer: str):
    from rag.cache_store import set_cached_answer as _set
    _set(question, answer)
