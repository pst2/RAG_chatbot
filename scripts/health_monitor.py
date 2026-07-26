import argparse
import json
import logging
import sys
import time
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')
import config
config.validate_config(require_telegram=True)
from bot.healthcheck import check_health
from rag.logging_config import setup_logging
setup_logging()
logger = logging.getLogger(__name__)

def _send_alert(report: dict):
    if not config.ADMIN_IDS or not config.HEALTHCHECK_ALERT_ADMIN:
        logger.warning('health_monitor: không có ADMIN_IDS hoặc cảnh báo bị tắt')
        return
    import httpx
    bot_token = config.TELEGRAM_BOT_TOKEN
    failed = [name for (name, s) in report['services'].items() if not s['ok']]
    lines = ['🚨 <b>Cảnh báo hệ thống</b>', '']
    for name in failed:
        s = report['services'][name]
        lines.append(f"❌ <b>{name}</b>: {s.get('error', 'không xác định')}")
    lines.append('')
    lines.append(f"<i>{report['timestamp']}</i>")
    text = '\n'.join(lines)
    for admin_id in config.ADMIN_IDS:
        url = f'https://api.telegram.org/bot{bot_token}/sendMessage'
        try:
            with httpx.Client(timeout=10) as client:
                client.post(url, json={'chat_id': admin_id, 'text': text, 'parse_mode': 'HTML'})
        except Exception as exc:
            logger.error(f'health_monitor: không gửi được cảnh báo cho {admin_id}: {exc}')

def run_once():
    report = check_health()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report['ok']:
        logger.error(f"health_monitor: phát hiện lỗi — {report['summary']}")
        _send_alert(report)
    else:
        logger.info(f'health_monitor: hệ thống bình thường')
    return report['ok']

def main():
    parser = argparse.ArgumentParser(description='Health Monitor — kiểm tra định kỳ')
    parser.add_argument('--loop', action='store_true', help='Chạy lặp liên tục (dùng cho Docker sidecar)')
    parser.add_argument('--interval', type=int, default=config.HEALTHCHECK_INTERVAL_MIN, help=f'Khoảng cách giữa các lần check (phút, mặc định {config.HEALTHCHECK_INTERVAL_MIN})')
    args = parser.parse_args()
    if args.loop:
        print(f'🔄 Health monitor chạy lặp, mỗi {args.interval} phút. Ctrl+C để thoát.')
        while True:
            try:
                run_once()
            except Exception as exc:
                logger.error(f'health_monitor loop error: {exc}')
            time.sleep(args.interval * 60)
    else:
        ok = run_once()
        sys.exit(0 if ok else 1)
if __name__ == '__main__':
    main()
