import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')
import config

def _percentile(values: list[float], p: float) -> float:
    if not values:
        return float('nan')
    s = sorted(values)
    k = max(0, min(len(s) - 1, math.ceil(p / 100 * len(s)) - 1))
    return s[k]

def _parse_log_line(line: str) -> dict | None:
    line = line.strip()
    if not line or not line.startswith('{'):
        return None
    try:
        return json.loads(line)
    except json.JSONDecodeError:
        return None

def _iter_records(log_path: Path):
    files = [log_path] + sorted(log_path.parent.glob(log_path.name + '.*'))
    for f in files:
        if not f.exists():
            continue
        with open(f, 'r', encoding='utf-8') as fh:
            for line in fh:
                rec = _parse_log_line(line)
                if rec:
                    yield rec

def _filter_since(records, since_str: str):
    try:
        amount = float(since_str[:-1])
        unit = since_str[-1].lower()
        if unit == 'h':
            delta = timedelta(hours=amount)
        elif unit == 'd':
            delta = timedelta(days=amount)
        elif unit == 'm':
            delta = timedelta(minutes=amount)
        else:
            return records
    except (ValueError, IndexError):
        return records
    cutoff = datetime.now(timezone.utc) - delta
    out = []
    for r in records:
        ts = r.get('ts')
        if not ts:
            continue
        try:
            t = datetime.fromisoformat(ts.replace('Z', '+00:00'))
            if t >= cutoff:
                out.append(r)
        except ValueError:
            continue
    return out

def analyze(records: list[dict]) -> dict:
    req = [r for r in records if r.get('event') == 'request' or 'latency_ms' in r]
    total = len(req)
    if total == 0:
        return {'total': 0}
    latency = {'retrieval': [], 'llm': [], 'total': []}
    cache_hits = 0
    modes = Counter()
    errors = 0
    slow_questions = []
    for r in req:
        lm = r.get('latency_ms')
        if isinstance(lm, dict):
            for step in ('retrieval', 'llm', 'total'):
                v = lm.get(step)
                if isinstance(v, (int, float)) and v >= 0:
                    latency[step].append(v)
        if r.get('cache_hit') is True:
            cache_hits += 1
        mode = r.get('mode')
        if mode:
            modes[mode] += 1
        if r.get('error'):
            errors += 1
        t = lm.get('total') if isinstance(lm, dict) else None
        if isinstance(t, (int, float)):
            slow_questions.append((t, r.get('question', '?')[:80]))
    stats = {'total_requests': total, 'cache_hit_rate': cache_hits / total if total else 0, 'modes': dict(modes), 'errors': errors, 'percentiles': {step: {'p50': _percentile(vals, 50), 'p95': _percentile(vals, 95), 'p99': _percentile(vals, 99), 'mean': sum(vals) / len(vals) if vals else float('nan'), 'count': len(vals)} for (step, vals) in latency.items()}, 'slowest': sorted(slow_questions, reverse=True)[:10]}
    return stats

def print_report(stats: dict):
    if stats.get('total_requests', 0) == 0:
        print('⚠ Chưa có bản ghi request nào có latency trong log.')
        print('  Gợi ý: chạy bot, gửi vài câu hỏi, rồi phân tích lại.')
        return
    print(f"\n{'═' * 65}")
    print(f"  BÁO CÁO HIỆU NĂNG — {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"{'═' * 65}")
    print(f'\n📈 Tổng quan:')
    print(f"  Tổng số request đã ghi   : {stats['total_requests']}")
    print(f"  Cache hit rate           : {stats['cache_hit_rate'] * 100:.1f}%")
    print(f"  Lỗi request              : {stats['errors']}")
    print(f"  Phân bố mode             : {stats['modes']}")
    print(f'\n⏱ Latency (mili-giây):')
    print(f"  {'Bước':<12}{'count':>7}{'mean':>10}{'p50':>10}{'p95':>10}{'p99':>10}")
    print('  ' + '─' * 59)
    targets = {'total': 6000, 'retrieval': 1000, 'llm': 5000}
    for step in ('retrieval', 'llm', 'total'):
        s = stats['percentiles'].get(step, {})
        if not s or s.get('count', 0) == 0:
            continue
        target = targets.get(step)
        ok = '✅' if target and s['p95'] <= target else '⚠'
        print(f"  {step:<12}{s['count']:>7}{s['mean']:>10.0f}{s['p50']:>10.0f}{s['p95']:>10.0f}{s['p99']:>10.0f}  {ok}")
    print(f'\n  Mục tiêu: p50 total ≤ 3000ms, p95 ≤ 6000ms')
    slowest = stats.get('slowest', [])
    if slowest:
        print(f'\n🐌 Top câu hỏi chậm nhất:')
        for (i, (ms, q)) in enumerate(slowest[:5], 1):
            print(f'  {i}. {ms:.0f}ms — {q}')
    print(f"\n{'═' * 65}\n")

def main():
    parser = argparse.ArgumentParser(description='Phân tích log hiệu năng RAG')
    parser.add_argument('--log', default=str(Path(config.LOG_DIR) / 'app.log'), help='Đường dẫn file log JSONL')
    parser.add_argument('--since', default=None, help="Chỉ xem log gần đây: '24h', '7d', '30m' ...")
    args = parser.parse_args()
    log_path = Path(args.log)
    if not log_path.exists():
        print(f'❌ Không tìm thấy file log: {log_path}')
        print('  Gợi ý: chạy bot trước để tạo log, rồi chạy lại script này.')
        sys.exit(1)
    records = list(_iter_records(log_path))
    if args.since:
        records = _filter_since(records, args.since)
        print(f'📍 Đã lọc {len(records)} bản ghi trong {args.since} qua.')
    stats = analyze(records)
    print_report(stats)
if __name__ == '__main__':
    main()
