import argparse
import json
import os
import sys
import types
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')
from datetime import datetime
from pathlib import Path
import config
config.validate_config()

def _apply_ragas_compat_shim():
    mod_path = 'langchain_community.chat_models.vertexai'
    if mod_path in sys.modules:
        return
    try:
        __import__(mod_path)
    except ImportError:
        stub = types.ModuleType(mod_path)

        class ChatVertexAI:

            def __init__(self, *a, **kw):
                raise RuntimeError('ChatVertexAI stub — đây chỉ là compat shim. Script dùng Gemini LLM nên không cần VertexAI thật.')
        stub.ChatVertexAI = ChatVertexAI
        for prefix in ('langchain_community', 'langchain_community.chat_models'):
            if prefix not in sys.modules:
                try:
                    __import__(prefix)
                except ImportError:
                    sys.modules[prefix] = types.ModuleType(prefix)
        sys.modules[mod_path] = stub
_apply_ragas_compat_shim()
from datasets import Dataset
from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings
from rag.chain import answer_question
from rag.logging_config import setup_logging
setup_logging()

def _load_metrics():
    import importlib
    metrics_mod = importlib.import_module('ragas.metrics')
    candidates = [('faithfulness', 'faithfulness'), ('answer_relevancy', 'answer_relevancy'), ('context_precision', 'context_precision')]
    metrics = []
    for (obj_name, display) in candidates:
        m = getattr(metrics_mod, obj_name, None)
        if m is None:
            raise ImportError(f"ragas không có metric '{obj_name}'. Kiểm tra phiên bản ragas.")
        if isinstance(m, type):
            try:
                m = m()
            except Exception:
                pass
        metrics.append(m)
    return metrics

def _run_evaluate(dataset: Dataset, metrics: list) -> dict:
    from ragas import evaluate
    llm = ChatGoogleGenerativeAI(model=config.GEMINI_CHAT_MODEL, google_api_key=config.GEMINI_API_KEY, temperature=0)
    embeddings = GoogleGenerativeAIEmbeddings(model=config.GEMINI_EMBED_MODEL, google_api_key=config.GEMINI_API_KEY)
    try:
        return evaluate(dataset=dataset, metrics=metrics, llm=llm, embeddings=embeddings, raise_exceptions=False)
    except TypeError:
        return evaluate(dataset=dataset, metrics=metrics, llm=llm, embeddings=embeddings)
DEFAULT_QUESTIONS = ['Lượng hạt giống gieo sạ tối đa cho 1 ha là bao nhiêu kg?', 'Quy trình tưới ướt khô xen kẽ AWD áp dụng như thế nào?', 'Khi nào cần rút nước trước khi thu hoạch lúa?', 'Làm thế nào để xử lý rạ trên đồng sau khi thu hoạch vụ Đông Xuân?', 'Máy sạ hàng khí động 16 hàng có công suất sạ bao nhiêu ha/giờ?', 'San phẳng laser cần thực hiện bao lâu một lần?', 'Lượng phân đạm (N) cho đất phù sa vụ Đông Xuân là bao nhiêu kg/ha?', 'Rơm sau khi thu gom có thể dùng cho những mục đích nào?', 'Thời điểm thu hoạch lúa phù hợp là khi lúa chín bao nhiêu phần trăm?', 'Quy trình ngâm ủ hạt giống trước khi gieo cần bao nhiêu giờ?']

def load_questions(path: str) -> list:
    lines = Path(path).read_text(encoding='utf-8').splitlines()
    return [l.strip() for l in lines if l.strip() and (not l.lstrip().startswith('#'))]

def run_rag_on_questions(questions: list) -> list:
    records = []
    print(f"\n{'═' * 60}")
    print(f'Đang chạy RAG cho {len(questions)} câu hỏi...')
    print(f"{'═' * 60}")
    for (i, q) in enumerate(questions, 1):
        suffix = '...' if len(q) > 70 else ''
        print(f'[{i}/{len(questions)}] {q[:70]}{suffix}')
        result = answer_question(q)
        records.append({'question': q, 'answer': result['answer'], 'contexts': result['contexts'] if result['contexts'] else ['(không có context)'], 'mode': result.get('mode', '?'), 'from_cache': result.get('from_cache', False)})
    return records

def build_ragas_dataset(records: list) -> Dataset:
    return Dataset.from_dict({'question': [r['question'] for r in records], 'answer': [r['answer'] for r in records], 'contexts': [r['contexts'] for r in records]})

def print_report(result, records: list):
    scores = result.to_pandas()
    print(f"\n{'═' * 65}")
    print(f"  RAGAS EVALUATION REPORT — {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f'  Mô hình: {config.GEMINI_CHAT_MODEL} | DB: {config.CHROMA_COLLECTION_MAIN}')
    print(f"{'═' * 65}")
    faith_avg = scores['faithfulness'].mean()
    rel_avg = scores['answer_relevancy'].mean()
    prec_avg = scores['context_precision'].mean()
    overall = (faith_avg + rel_avg + prec_avg) / 3
    print(f"\n{'ĐIỂM TRUNG BÌNH':─<40}")
    print(f'  Faithfulness      (độ trung thực)  : {faith_avg:.3f}')
    print(f'  Answer Relevancy  (độ liên quan)   : {rel_avg:.3f}')
    print(f'  Context Precision (độ chính xác)   : {prec_avg:.3f}')
    print(f"  {'─' * 35}")
    print(f'  Overall Score                      : {overall:.3f}')

    def grade(s):
        if s >= 0.85:
            return '✅ Tốt'
        if s >= 0.7:
            return '🟡 Trung bình'
        return '❌ Cần cải thiện'
    print(f"\n{'ĐÁNH GIÁ':─<40}")
    print(f'  Faithfulness     : {grade(faith_avg)}  (mục tiêu ≥ 0.85)')
    print(f'  Answer Relevancy : {grade(rel_avg)}  (mục tiêu ≥ 0.85)')
    print(f'  Context Precision: {grade(prec_avg)}  (mục tiêu ≥ 0.80)')
    print(f"\n{'CHI TIẾT TỪNG CÂU HỎI':─<65}")
    for (i, row) in scores.iterrows():
        q = records[i]['question'][:55]
        print(f'\n  [{i + 1}] {q}...')
        print(f"       Faith={row['faithfulness']:.2f}  Relev={row['answer_relevancy']:.2f}  Prec={row['context_precision']:.2f}")
    print(f"\n{'═' * 65}\n")

def save_json(result, records: list, output_path: str):
    scores = result.to_pandas()
    data = {'meta': {'timestamp': datetime.now().isoformat(), 'model': config.GEMINI_CHAT_MODEL, 'collection': config.CHROMA_COLLECTION_MAIN, 'num_questions': len(records)}, 'summary': {'faithfulness': round(float(scores['faithfulness'].mean()), 4), 'answer_relevancy': round(float(scores['answer_relevancy'].mean()), 4), 'context_precision': round(float(scores['context_precision'].mean()), 4), 'overall': round(float((scores['faithfulness'].mean() + scores['answer_relevancy'].mean() + scores['context_precision'].mean()) / 3), 4)}, 'details': [{'question': records[i]['question'], 'answer': records[i]['answer'], 'mode': records[i].get('mode', '?'), 'from_cache': records[i].get('from_cache', False), 'contexts_count': len(records[i]['contexts']), 'faithfulness': round(float(scores.loc[i, 'faithfulness']), 4), 'answer_relevancy': round(float(scores.loc[i, 'answer_relevancy']), 4), 'context_precision': round(float(scores.loc[i, 'context_precision']), 4)} for i in range(len(records))]}
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'✅ Kết quả đã lưu: {output_path}')

def print_comparison(result_path: str, current_result_path: str):
    old = json.loads(Path(result_path).read_text(encoding='utf-8'))
    new = json.loads(Path(current_result_path).read_text(encoding='utf-8'))
    print(f"\n{'═' * 65}")
    print(f'  SO SÁNH TRƯỚC / SAU')
    print(f"  Trước: {old.get('meta', {}).get('timestamp', '?')[:19]}")
    print(f"  Sau  : {new.get('meta', {}).get('timestamp', '?')[:19]}")
    print(f"{'═' * 65}")
    print(f"\n{'CHỈ SỐ':─<30}{'TRƯỚC':>10}{'SAU':>10}{'Δ':>10}{'ĐÁNH GIÁ':>15}")
    print('─' * 75)
    for (key, target) in [('faithfulness', 0.85), ('answer_relevancy', 0.85), ('context_precision', 0.8)]:
        o = old.get('summary', {}).get(key)
        n = new.get('summary', {}).get(key)
        if o is None or n is None:
            continue
        delta = n - o
        sign = '+' if delta >= 0 else ''
        verdict = '✅' if n >= target else '❌'
        print(f'  {key:<28}{o:>10.3f}{n:>10.3f}{sign}{delta:>9.3f}  {verdict}')
    print(f"\n{'═' * 65}\n")

def main():
    parser = argparse.ArgumentParser(description='RAGAS Offline Evaluation')
    parser.add_argument('--questions', help="File câu hỏi (mỗi dòng 1 câu, '#' = comment)")
    parser.add_argument('--output', default=None, help='File JSON output (mặc định: data/eval/ragas_result_<ts>.json)')
    parser.add_argument('--compare', default=None, help='File JSON kết quả cũ để so sánh before/after')
    args = parser.parse_args()
    output_path = args.output or f"data/eval/ragas_result_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    questions = load_questions(args.questions) if args.questions else DEFAULT_QUESTIONS
    print(f'Số câu hỏi: {len(questions)}')
    records = run_rag_on_questions(questions)
    dataset = build_ragas_dataset(records)
    print('\n⚙ Đang tải ragas metrics...')
    metrics = _load_metrics()
    print(f'  → {len(metrics)} metrics: faithfulness, answer_relevancy, context_precision')
    print('\n⚙ Đang chạy RAGAS evaluation (Gemini judge)...')
    result = _run_evaluate(dataset, metrics)
    print_report(result, records)
    save_json(result, records, output_path)
    if args.compare:
        print_comparison(args.compare, output_path)
if __name__ == '__main__':
    main()
