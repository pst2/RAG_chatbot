import asyncio
import time
import config
from rag.logging_config import log_healthcheck

def _check_chromadb() -> dict:
    from rag.vector_store import healthcheck_vectorstore
    return healthcheck_vectorstore()

def _check_gemini() -> dict:
    from rag.chain import get_llm
    t0 = time.monotonic()
    try:
        llm = get_llm()
        resp = llm.invoke('Trả lời đúng 1 chữ: ok')
        text = resp.content if hasattr(resp, 'content') else str(resp)
        ok = bool(text) and len(text.strip()) > 0
        return {'ok': ok, 'latency_ms': round((time.monotonic() - t0) * 1000, 1), 'model': config.GEMINI_CHAT_MODEL, 'error': None if ok else 'Phản hồi rỗng'}
    except Exception as exc:
        return {'ok': False, 'latency_ms': round((time.monotonic() - t0) * 1000, 1), 'model': config.GEMINI_CHAT_MODEL, 'error': str(exc)[:200]}

def _check_telegram() -> dict:
    import httpx
    t0 = time.monotonic()
    try:
        url = f'https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/getMe'
        with httpx.Client(timeout=config.HEALTHCHECK_TIMEOUT) as client:
            r = client.get(url)
        data = r.json()
        ok = data.get('ok') is True
        bot_info = data.get('result', {})
        return {'ok': ok, 'latency_ms': round((time.monotonic() - t0) * 1000, 1), 'bot_username': bot_info.get('username'), 'error': None if ok else f'HTTP {r.status_code}'}
    except Exception as exc:
        return {'ok': False, 'latency_ms': round((time.monotonic() - t0) * 1000, 1), 'bot_username': None, 'error': str(exc)[:200]}

def check_health() -> dict:
    from datetime import datetime
    services = {'chromadb': _check_chromadb(), 'gemini': _check_gemini(), 'telegram': _check_telegram()}
    for (name, result) in services.items():
        log_healthcheck(service=name, status='ok' if result['ok'] else 'fail', latency_ms=result.get('latency_ms'), detail=result.get('error'))
    all_ok = all((s['ok'] for s in services.values()))
    failed = [name for (name, s) in services.items() if not s['ok']]
    if all_ok:
        summary = '✅ Tất cả dịch vụ hoạt động bình thường'
    else:
        summary = f"❌ Lỗi: {', '.join(failed)}"
    return {'ok': all_ok, 'timestamp': datetime.now().isoformat(timespec='seconds'), 'services': services, 'summary': summary}

def format_health_text(report: dict) -> str:
    lines = ['🩺 <b>Trạng thái hệ thống</b>', '']
    icons = {'chromadb': '🗄', 'gemini': '🤖', 'telegram': '✈'}
    for (name, s) in report['services'].items():
        icon = icons.get(name, '•')
        status = '✅ OK' if s['ok'] else '❌ Lỗi'
        latency = s.get('latency_ms', '?')
        line = f'{icon} <b>{name}</b>: {status} ({latency}ms)'
        if not s['ok'] and s.get('error'):
            line += f"\n   └ <i>{s['error']}</i>"
        lines.append(line)
    lines.append('')
    lines.append(f"<i>Cập nhật: {report['timestamp']}</i>")
    return '\n'.join(lines)
if __name__ == '__main__':
    import json
    import sys
    if sys.platform == 'win32':
        sys.stdout.reconfigure(encoding='utf-8')
    config.validate_config(require_telegram=True)
    report = check_health()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report['ok'] else 1)
