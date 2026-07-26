import argparse
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')
import config
config.validate_config()
from rag.chain import answer_question
from rag.logging_config import setup_logging
setup_logging()
DEFAULT_QUESTIONS = ['Lượng hạt giống gieo sạ tối đa cho 1 ha là bao nhiêu kg?', 'Quy trình tưới ướt khô xen kẽ AWD áp dụng như thế nào?', 'Thời điểm thu hoạch lúa phù hợp là khi lúa chín bao nhiêu phần trăm?', 'Lượng phân đạm (N) cho đất phù sa vụ Đông Xuân là bao nhiêu kg/ha?', 'Khi nào cần rút nước trước khi thu hoạch lúa?']

def load_questions(path: str) -> list:
    from pathlib import Path
    lines = Path(path).read_text(encoding='utf-8').splitlines()
    return [l.strip() for l in lines if l.strip() and (not l.lstrip().startswith('#'))]

def _worker(qid: int, question: str, results: list, lock: threading.Lock):
    t0 = time.monotonic()
    try:
        res = answer_question(question)
        elapsed_ms = (time.monotonic() - t0) * 1000
        with lock:
            results.append({'qid': qid, 'ok': True, 'ms': elapsed_ms, 'mode': res.get('mode', '?'), 'from_cache': res.get('from_cache', False), 'answer_len': len(res.get('answer', ''))})
    except Exception as exc:
        elapsed_ms = (time.monotonic() - t0) * 1000
        with lock:
            results.append({'qid': qid, 'ok': False, 'ms': elapsed_ms, 'error': str(exc)[:150]})

def run_load_test(questions: list, concurrency: int, repeat: int):
    tasks = []
    for r in range(repeat):
        for (i, q) in enumerate(questions):
            tasks.append((r * len(questions) + i, q))
    print(f"\n{'═' * 65}")
    print(f'  LOAD TEST — {len(tasks)} request, concurrency={concurrency}')
    print(f'  Mô hình: {config.GEMINI_CHAT_MODEL} | DB: {config.CHROMA_COLLECTION_MAIN}')
    print(f"{'═' * 65}")
    print(f'⏳ Đang chạy... (mỗi request có thể mất 2-5s)\n')
    results = []
    lock = threading.Lock()
    t_start = time.monotonic()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(_worker, qid, q, results, lock) for (qid, q) in tasks]
        done = 0
        for fut in as_completed(futures):
            done += 1
            print(f'  [{done}/{len(tasks)}] hoàn thành', end='\r')
    total_wall = time.monotonic() - t_start
    ok_results = [r for r in results if r['ok']]
    err_results = [r for r in results if not r['ok']]
    latencies = [r['ms'] for r in ok_results]
    cache_hits = sum((1 for r in ok_results if r.get('from_cache')))
    print(f"\n\n{'═' * 65}")
    print(f'  KẾT QUẢ LOAD TEST')
    print(f"{'═' * 65}")
    print(f'\n📊 Tổng quan:')
    print(f'  Tổng request           : {len(results)}')
    print(f'  Thành công             : {len(ok_results)} ({len(ok_results) / len(results) * 100:.0f}%)')
    print(f'  Thất bại               : {len(err_results)}')
    print(f'  Wall-clock time        : {total_wall:.1f}s')
    print(f'  Throughput             : {len(results) / total_wall:.2f} req/s')
    if latencies:
        latencies_sorted = sorted(latencies)
        n = len(latencies_sorted)
        p50 = latencies_sorted[n // 2]
        p95 = latencies_sorted[int(n * 0.95)]
        print(f'\n⏱ Latency (mili-giây, chỉ tính request thành công):')
        print(f'  min / mean / max       : {min(latencies):.0f} / {statistics.mean(latencies):.0f} / {max(latencies):.0f}')
        print(f'  p50 / p95              : {p50:.0f} / {p95:.0f}')
        print(f'  Cache hits             : {cache_hits}/{len(ok_results)}')
    if err_results:
        print(f'\n❌ Lỗi gặp phải:')
        from collections import Counter
        err_types = Counter()
        for r in err_results:
            err_types[r['error'][:60]] += 1
        for (err, cnt) in err_types.most_common():
            print(f'  {cnt}x  {err}')
    print(f'\n🎯 Đánh giá (mục tiêu: p95 ≤ 6000ms, error rate < 2%):')
    if latencies:
        p95_ok = '✅' if p95 <= 6000 else '❌'
        print(f'  p95 latency {p95:.0f}ms {p95_ok}')
    err_rate = len(err_results) / len(results) * 100 if results else 0
    err_ok = '✅' if err_rate < 2 else '❌'
    print(f'  Error rate {err_rate:.1f}% {err_ok}')
    print(f"\n{'═' * 65}\n")
    import json
    from datetime import datetime
    report = {'timestamp': datetime.now().isoformat(), 'total_requests': len(results), 'concurrency': concurrency, 'success': len(ok_results), 'failed': len(err_results), 'wall_seconds': round(total_wall, 2), 'throughput_req_s': round(len(results) / total_wall, 2), 'p50_ms': round(p50, 0) if latencies else None, 'p95_ms': round(p95, 0) if latencies else None, 'cache_hits': cache_hits}
    from pathlib import Path
    out_dir = Path('data/eval')
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"loadtest_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'💾 Báo cáo đã lưu: {out_path}\n')

def main():
    parser = argparse.ArgumentParser(description='Load test cho RAG pipeline')
    parser.add_argument('--questions', help='File câu hỏi (mỗi dòng 1 câu)')
    parser.add_argument('--concurrency', type=int, default=20, help='Số request đồng thời (mặc định 20)')
    parser.add_argument('--repeat', type=int, default=1, help='Lặp lại bộ câu hỏi bao nhiêu lần (mặc định 1)')
    args = parser.parse_args()
    questions = load_questions(args.questions) if args.questions else DEFAULT_QUESTIONS
    if not questions:
        print('❌ Không có câu hỏi để test.')
        sys.exit(1)
    run_load_test(questions, args.concurrency, args.repeat)
if __name__ == '__main__':
    main()
