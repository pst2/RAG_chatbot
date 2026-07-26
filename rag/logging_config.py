import json
import logging
import logging.handlers
import sys
import time
from datetime import datetime
from pathlib import Path
import config
_PROCESS_START = time.monotonic()

class _JsonFormatter(logging.Formatter):

    def format(self, record: logging.LogRecord) -> str:
        payload = {'ts': datetime.utcfromtimestamp(record.created).isoformat() + 'Z', 'level': record.levelname, 'logger': record.name, 'msg': record.getMessage()}
        std_attrs = {'name', 'msg', 'args', 'levelname', 'levelno', 'pathname', 'filename', 'module', 'exc_info', 'exc_text', 'stack_info', 'lineno', 'funcName', 'created', 'msecs', 'relativeCreated', 'thread', 'threadName', 'processName', 'process', 'message', 'asctime', 'taskName'}
        for (key, value) in record.__dict__.items():
            if key not in std_attrs and (not key.startswith('_')):
                payload[key] = value
        if record.exc_info:
            payload['exc'] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)

class _TextFormatter(logging.Formatter):
    _COLORS = {'DEBUG': '\x1b[36m', 'INFO': '\x1b[32m', 'WARNING': '\x1b[33m', 'ERROR': '\x1b[31m', 'CRITICAL': '\x1b[35m'}
    _RESET = '\x1b[0m'

    def format(self, record: logging.LogRecord) -> str:
        use_color = sys.stdout.isatty()
        color = self._COLORS.get(record.levelname, '') if use_color else ''
        reset = self._RESET if use_color else ''
        ts = datetime.utcfromtimestamp(record.created).strftime('%H:%M:%S')
        return f'{color}{ts} {record.levelname:<7}{reset} {record.name} │ {record.getMessage()}'
_setup_done = False

def setup_logging(level: str=None) -> None:
    global _setup_done
    if _setup_done:
        return
    log_dir = Path(config.LOG_DIR)
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    log_level = getattr(logging, (level or config.LOG_LEVEL).upper(), logging.INFO)
    root.setLevel(log_level)
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(log_level)
    console.setFormatter(_TextFormatter())
    root.addHandler(console)
    file_path = log_dir / 'app.log'
    file_handler = logging.handlers.RotatingFileHandler(filename=str(file_path), maxBytes=config.LOG_FILE_MAX_MB * 1024 * 1024, backupCount=config.LOG_BACKUP_COUNT, encoding='utf-8')
    file_handler.setLevel(log_level)
    file_handler.setFormatter(_JsonFormatter())
    root.addHandler(file_handler)
    err_path = log_dir / 'error.log'
    err_handler = logging.handlers.RotatingFileHandler(filename=str(err_path), maxBytes=config.LOG_FILE_MAX_MB * 1024 * 1024, backupCount=config.LOG_BACKUP_COUNT, encoding='utf-8')
    err_handler.setLevel(logging.ERROR)
    err_handler.setFormatter(_JsonFormatter())
    root.addHandler(err_handler)
    logging.getLogger('httpx').setLevel(logging.WARNING)
    logging.getLogger('httpcore').setLevel(logging.WARNING)
    logging.getLogger('chromadb').setLevel(logging.WARNING)
    logging.getLogger('urllib3').setLevel(logging.WARNING)
    logging.getLogger('telegram').setLevel(logging.INFO)
    _setup_done = True
    logging.getLogger(__name__).info('logging.setup complete', extra={'log_dir': str(log_dir), 'level': logging.getLevelName(log_level), 'process_uptime_s': round(time.monotonic() - _PROCESS_START, 2)})

def log_request(*, user_id: int | None=None, question: str | None=None, mode: str | None=None, cache_hit: bool | None=None, latency_ms: dict | None=None, contexts_count: int | None=None, error: str | None=None, **extra) -> None:
    logger = logging.getLogger('rag.request')
    payload = {'event': 'request'}
    if user_id is not None:
        payload['user_id'] = user_id
    if question is not None:
        payload['question'] = question[:200]
    if mode is not None:
        payload['mode'] = mode
    if cache_hit is not None:
        payload['cache_hit'] = cache_hit
    if latency_ms is not None:
        payload['latency_ms'] = latency_ms
    if contexts_count is not None:
        payload['contexts_count'] = contexts_count
    if error is not None:
        payload['error'] = error
    payload.update(extra)
    level = logging.ERROR if error else logging.INFO
    logger.log(level, 'request', extra={'_payload': payload, **payload})

def log_healthcheck(service: str, status: str, latency_ms: float | None=None, detail: str | None=None) -> None:
    logger = logging.getLogger('rag.healthcheck')
    payload = {'event': 'healthcheck', 'service': service, 'status': status}
    if latency_ms is not None:
        payload['latency_ms'] = latency_ms
    if detail:
        payload['detail'] = detail
    level = logging.WARNING if status != 'ok' else logging.INFO
    logger.log(level, f'healthcheck {service}={status}', extra=payload)

def process_uptime_s() -> float:
    return round(time.monotonic() - _PROCESS_START, 2)
