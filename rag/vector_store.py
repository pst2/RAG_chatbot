import hashlib
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_chroma import Chroma
import config
_embeddings = None
_vs_cache: dict = {}
_query_embed_cache: dict = {}
_EMBED_CACHE_MAX = 200

def _cache_key(text: str) -> str:
    normalized = ' '.join(text.strip().lower().split())
    return hashlib.sha256(normalized.encode()).hexdigest()[:16]

class _CachedEmbeddings(GoogleGenerativeAIEmbeddings):

    def embed_query(self, text: str) -> list:
        key = _cache_key(text)
        if key in _query_embed_cache:
            return _query_embed_cache[key]
        vector = super().embed_query(text)
        if len(_query_embed_cache) >= _EMBED_CACHE_MAX:
            oldest_key = next(iter(_query_embed_cache))
            del _query_embed_cache[oldest_key]
        _query_embed_cache[key] = vector
        return vector

def get_embeddings() -> _CachedEmbeddings:
    global _embeddings
    if _embeddings is None:
        _embeddings = _CachedEmbeddings(model=config.GEMINI_EMBED_MODEL, google_api_key=config.GEMINI_API_KEY)
    return _embeddings

def get_vectorstore(collection_name: str) -> Chroma:
    if collection_name not in _vs_cache:
        _vs_cache[collection_name] = Chroma(collection_name=collection_name, embedding_function=get_embeddings(), persist_directory=config.CHROMA_PERSIST_DIR)
    return _vs_cache[collection_name]

def get_retriever(k: int=3):
    vectorstore = get_vectorstore(config.CHROMA_COLLECTION_MAIN)
    return vectorstore.as_retriever(search_type='mmr', search_kwargs={'k': k, 'fetch_k': 15, 'lambda_mult': 0.7})

def get_embed_cache_stats() -> dict:
    return {'cached_queries': len(_query_embed_cache), 'max': _EMBED_CACHE_MAX}

def healthcheck_vectorstore() -> dict:
    import time
    t0 = time.monotonic()
    try:
        vs = get_vectorstore(config.CHROMA_COLLECTION_MAIN)
        count = vs._collection.count()
        return {'ok': True, 'latency_ms': round((time.monotonic() - t0) * 1000, 1), 'chunks': count, 'error': None}
    except Exception as exc:
        return {'ok': False, 'latency_ms': round((time.monotonic() - t0) * 1000, 1), 'chunks': 0, 'error': str(exc)[:200]}
