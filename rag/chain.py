import logging
import sys
import time
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception, before_sleep_log, RetryError
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import StrOutputParser
import config
from rag.vector_store import get_vectorstore
from rag.guardrails import SYSTEM_PROMPT, GENERAL_SYSTEM_PROMPT, is_suspicious_input, REFUSAL_MESSAGE
from rag.pending_store import get_cached_answer, set_cached_answer
from rag.logging_config import log_request
logger = logging.getLogger(__name__)
_llm = None
_llm_fallback = None
RELEVANCE_THRESHOLD = 0.65

def _is_model_unavailable_error(exc: Exception) -> bool:
    err = str(exc).lower()
    signals = ('404', 'not found', 'not_found', 'model not found', 'is not found', 'not supported', 'permission_denied', 'permission denied', 'deprecated', 'invalid model')
    return any((s in err for s in signals))

def _is_retryable_error(exc: Exception) -> bool:
    err_str = str(exc).lower()
    retryable_codes = ('429', '503', '500', 'rate limit', 'resource_exhausted', 'service unavailable', 'quota', 'overloaded')
    return any((code in err_str for code in retryable_codes))

@retry(retry=retry_if_exception(_is_retryable_error), wait=wait_exponential(multiplier=2, min=5, max=90), stop=stop_after_attempt(5), before_sleep=before_sleep_log(logger, logging.WARNING), reraise=True)
def _invoke_chain(chain, kwargs: dict) -> str:
    return chain.invoke(kwargs)

def _wrap_api_error(exc: Exception) -> Exception:
    err_str = str(exc).lower()
    if '429' in err_str or 'rate limit' in err_str or 'resource_exhausted' in err_str or ('quota' in err_str):
        return RuntimeError('⏳ Gemini API đang bị giới hạn tốc độ (429 Rate Limit).\nBot đã tự động thử lại nhiều lần (~2-3 phút) nhưng vẫn chưa thành công.\n\n📌 Nguyên nhân: Free tier chỉ cho phép ~15 request/phút.\n✅ Cách xử lý: Chờ thêm 1-2 phút rồi gửi lại câu hỏi.')
    if '503' in err_str or 'service unavailable' in err_str or 'overloaded' in err_str:
        return RuntimeError('🔧 Máy chủ Gemini tạm thời quá tải (503 Service Unavailable).\nBot đã thử lại nhiều lần. Vui lòng thử lại sau 1-2 phút.')
    return exc

def _invoke_chain_with_fallback(chain, kwargs: dict, use_fallback: bool=False) -> str:
    try:
        return _invoke_chain(chain, kwargs)
    except Exception as exc:
        if use_fallback or not config.GEMINI_FALLBACK_ENABLED:
            raise
        if not _is_model_unavailable_error(exc):
            raise
        logger.warning(f"⚠ LLM chính '{config.GEMINI_CHAT_MODEL}' không khả dụng ({type(exc).__name__}), chuyển sang fallback '{config.GEMINI_FALLBACK_MODEL}'")
        fallback_chain = _rebind_chain_with_fallback(chain)
        return _invoke_chain_with_fallback(fallback_chain, kwargs, use_fallback=True)

def _rebind_chain_with_fallback(chain):
    try:
        nodes = list(chain.steps) if hasattr(chain, 'steps') else None
    except Exception:
        nodes = None
    if nodes and len(nodes) == 3:
        return nodes[0] | get_llm_fallback() | nodes[2]
    return None

def get_llm():
    global _llm
    if _llm is None:
        _llm = ChatGoogleGenerativeAI(model=config.GEMINI_CHAT_MODEL, google_api_key=config.GEMINI_API_KEY, max_output_tokens=config.MAX_TOKENS, temperature=0.1, request_timeout=config.GEMINI_REQUEST_TIMEOUT)
    return _llm

def get_llm_fallback():
    global _llm_fallback
    if _llm_fallback is None:
        _llm_fallback = ChatGoogleGenerativeAI(model=config.GEMINI_FALLBACK_MODEL, google_api_key=config.GEMINI_API_KEY, max_output_tokens=config.MAX_TOKENS, temperature=0.1, request_timeout=config.GEMINI_REQUEST_TIMEOUT)
    return _llm_fallback

def _format_docs(docs) -> str:
    if not docs:
        return '(Không có ngữ cảnh phù hợp)'
    parts = []
    for d in docs:
        src = d.metadata.get('source', 'không rõ')
        page = d.metadata.get('page', '?')
        if isinstance(page, int):
            page = page + 1
        parts.append(f'[Nguồn: {src}, trang {page}]\n{d.page_content}')
    return '\n\n---\n\n'.join(parts)

def _retrieve_with_score(question: str, k: int=3):
    vs = get_vectorstore(config.CHROMA_COLLECTION_MAIN)
    results = vs.similarity_search_with_relevance_scores(question, k=k)
    if not results:
        return ([], 0.0)
    docs = [r[0] for r in results]
    max_score = max((r[1] for r in results))
    return (docs, max_score)

def has_relevant_context(question: str, threshold: int=2) -> bool:
    (_, score) = _retrieve_with_score(question, k=1)
    return score >= RELEVANCE_THRESHOLD

def answer_question(question: str, chat_history: list=None) -> dict:
    if is_suspicious_input(question):
        log_request(question=question[:80], mode='blocked', cache_hit=False, latency_ms={'total': 0}, error=None)
        return {'answer': REFUSAL_MESSAGE, 'contexts': [], 'question': question, 'from_cache': False, 'mode': 'blocked'}
    t_start = time.monotonic()
    if not chat_history:
        cached = get_cached_answer(question)
        if cached:
            total_ms = (time.monotonic() - t_start) * 1000
            log_request(question=question[:80], mode='cache', cache_hit=True, latency_ms={'total': total_ms})
            return {'answer': cached, 'contexts': [], 'question': question, 'from_cache': True, 'mode': 'cache'}
    t_retrieval_start = time.monotonic()
    (docs, max_score) = _retrieve_with_score(question)
    retrieval_ms = (time.monotonic() - t_retrieval_start) * 1000
    context_texts = [d.page_content for d in docs]
    if max_score >= RELEVANCE_THRESHOLD:
        context_str = _format_docs(docs)
        messages = [('system', SYSTEM_PROMPT)]
        if chat_history:
            for msg in chat_history[-(config.MEMORY_WINDOW * 2):]:
                role = 'human' if msg['role'] == 'user' else 'ai'
                messages.append((role, msg['content']))
        messages.append(('human', '{question}'))
        prompt = ChatPromptTemplate.from_messages(messages)
        chain = prompt | get_llm() | StrOutputParser()
        t_llm_start = time.monotonic()
        try:
            answer = _invoke_chain_with_fallback(chain, {'context': context_str, 'question': question})
        except Exception as exc:
            llm_ms = (time.monotonic() - t_llm_start) * 1000
            total_ms = (time.monotonic() - t_start) * 1000
            log_request(question=question[:80], mode='rag', cache_hit=False, latency_ms={'retrieval': retrieval_ms, 'llm': llm_ms, 'total': total_ms}, contexts_count=len(docs), error=str(exc)[:200])
            raise _wrap_api_error(exc)
        llm_ms = (time.monotonic() - t_llm_start) * 1000
        mode = 'rag'
    else:
        messages = [('system', GENERAL_SYSTEM_PROMPT)]
        if chat_history:
            for msg in chat_history[-(config.MEMORY_WINDOW * 2):]:
                role = 'human' if msg['role'] == 'user' else 'ai'
                messages.append((role, msg['content']))
        messages.append(('human', '{question}'))
        prompt = ChatPromptTemplate.from_messages(messages)
        chain = prompt | get_llm() | StrOutputParser()
        t_llm_start = time.monotonic()
        try:
            answer = _invoke_chain_with_fallback(chain, {'question': question})
        except Exception as exc:
            llm_ms = (time.monotonic() - t_llm_start) * 1000
            total_ms = (time.monotonic() - t_start) * 1000
            log_request(question=question[:80], mode='general', cache_hit=False, latency_ms={'retrieval': retrieval_ms, 'llm': llm_ms, 'total': total_ms}, error=str(exc)[:200])
            raise _wrap_api_error(exc)
        llm_ms = (time.monotonic() - t_llm_start) * 1000
        context_texts = []
        mode = 'general'
    if not chat_history:
        set_cached_answer(question, answer)
    total_ms = (time.monotonic() - t_start) * 1000
    log_request(question=question[:80], mode=mode, cache_hit=False, latency_ms={'retrieval': retrieval_ms, 'llm': llm_ms, 'total': total_ms}, contexts_count=len(context_texts))
    return {'answer': answer, 'contexts': context_texts, 'question': question, 'from_cache': False, 'mode': mode}

def _build_stream_generator(question: str, chat_history: list=None):
    t_start = time.monotonic()
    if is_suspicious_input(question):
        log_request(question=question[:80], mode='blocked', cache_hit=False, latency_ms={'total': (time.monotonic() - t_start) * 1000})
        yield REFUSAL_MESSAGE
        yield {'answer': REFUSAL_MESSAGE, 'contexts': [], 'question': question, 'from_cache': False, 'mode': 'blocked', 'is_final': True}
        return
    if not chat_history:
        cached = get_cached_answer(question)
        if cached:
            total_ms = (time.monotonic() - t_start) * 1000
            log_request(question=question[:80], mode='cache', cache_hit=True, latency_ms={'total': total_ms})
            yield cached
            yield {'answer': cached, 'contexts': [], 'question': question, 'from_cache': True, 'mode': 'cache', 'is_final': True}
            return
    t_retrieval_start = time.monotonic()
    (docs, max_score) = _retrieve_with_score(question)
    retrieval_ms = (time.monotonic() - t_retrieval_start) * 1000
    context_texts = [d.page_content for d in docs]
    if max_score >= RELEVANCE_THRESHOLD:
        context_str = _format_docs(docs)
        messages = [('system', SYSTEM_PROMPT)]
        if chat_history:
            for msg in chat_history[-(config.MEMORY_WINDOW * 2):]:
                role = 'human' if msg['role'] == 'user' else 'ai'
                messages.append((role, msg['content']))
        messages.append(('human', '{question}'))
        prompt = ChatPromptTemplate.from_messages(messages)
        stream_kwargs = {'context': context_str, 'question': question}
        mode = 'rag'
    else:
        messages = [('system', GENERAL_SYSTEM_PROMPT)]
        if chat_history:
            for msg in chat_history[-(config.MEMORY_WINDOW * 2):]:
                role = 'human' if msg['role'] == 'user' else 'ai'
                messages.append((role, msg['content']))
        messages.append(('human', '{question}'))
        prompt = ChatPromptTemplate.from_messages(messages)
        stream_kwargs = {'question': question}
        context_texts = []
        mode = 'general'
    t_llm_start = time.monotonic()
    full_answer = ''
    chain = prompt | get_llm() | StrOutputParser()
    try:
        for chunk in chain.stream(stream_kwargs):
            if chunk:
                full_answer += chunk
                yield chunk
    except Exception as exc:
        if config.GEMINI_FALLBACK_ENABLED and (not full_answer) and _is_model_unavailable_error(exc):
            logger.warning(f"⚠ Stream model chính '{config.GEMINI_CHAT_MODEL}' lỗi ({type(exc).__name__}), chuyển sang fallback '{config.GEMINI_FALLBACK_MODEL}'")
            fallback_chain = prompt | get_llm_fallback() | StrOutputParser()
            for chunk in fallback_chain.stream(stream_kwargs):
                if chunk:
                    full_answer += chunk
                    yield chunk
        else:
            llm_ms = (time.monotonic() - t_llm_start) * 1000
            total_ms = (time.monotonic() - t_start) * 1000
            log_request(question=question[:80], mode=mode, cache_hit=False, latency_ms={'retrieval': retrieval_ms, 'llm': llm_ms, 'total': total_ms}, contexts_count=len(context_texts), error=str(exc)[:200])
            raise _wrap_api_error(exc)
    llm_ms = (time.monotonic() - t_llm_start) * 1000
    if not chat_history:
        set_cached_answer(question, full_answer)
    total_ms = (time.monotonic() - t_start) * 1000
    log_request(question=question[:80], mode=mode, cache_hit=False, latency_ms={'retrieval': retrieval_ms, 'llm': llm_ms, 'total': total_ms}, contexts_count=len(context_texts))
    yield {'answer': full_answer, 'contexts': context_texts, 'question': question, 'from_cache': False, 'mode': mode, 'is_final': True}
if __name__ == '__main__':
    config.validate_config()
    print('╔══════════════════════════════════════════════╗')
    print('║  Chatbot RAG - Canh tác lúa ĐBSCL (1 triệu ha) ║')
    print('╚══════════════════════════════════════════════╝')
    print("Gõ 'exit' để thoát.\n")
    while True:
        q = input('Câu hỏi: ').strip()
        if q.lower() in ('exit', 'quit', 'thoat'):
            break
        if not q:
            continue
        result = answer_question(q)
        print(f"\nBot [{result['mode']}]: {result['answer']}\n")
        if result.get('from_cache'):
            print('[Từ cache]\n')
