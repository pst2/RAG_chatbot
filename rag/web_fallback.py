from urllib.parse import urlparse
from tavily import TavilyClient
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import StrOutputParser
import config
from rag.chain import get_llm
from rag.pending_store import add_pending_item
_DRAFT_PROMPT = ChatPromptTemplate.from_messages([('system', 'Bạn là trợ lý nông nghiệp. Dựa CHỈ vào các đoạn trích web dưới đây, hãy soạn một câu trả lời ngắn gọn, chính xác bằng tiếng Việt cho câu hỏi. Nếu các đoạn trích không đủ thông tin, hãy nói rõ là chưa đủ dữ liệu.\n\nCác đoạn trích web:\n{web_context}'), ('human', '{question}')])

def _is_whitelisted(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any((host == d or host.endswith('.' + d) for d in config.WHITELIST_DOMAINS))

def search_whitelisted(question: str, max_results: int=5):
    client = TavilyClient(api_key=config.TAVILY_API_KEY)
    resp = client.search(query=question, max_results=max_results)
    results = resp.get('results', [])
    filtered = [r for r in results if _is_whitelisted(r.get('url', ''))]
    return filtered

def fallback_and_queue_for_review(question: str) -> str:
    if not config.TAVILY_API_KEY or 'your_tavily_api' in config.TAVILY_API_KEY:
        return 'Tôi chưa có dữ liệu về câu hỏi này trong sổ tay kỹ thuật nội bộ, và tính năng tìm kiếm mở rộng trên Web (Tavily) chưa được cấu hình API Key.'
    results = search_whitelisted(question)
    if not results:
        return 'Tôi chưa có dữ liệu về câu hỏi này, và cũng không tìm thấy nguồn tin cậy (.gov.vn, vaas.vn, ...) trên web. Vui lòng thử diễn đạt lại câu hỏi.'
    web_context = '\n\n'.join((f"- ({r['url']}) {r.get('content', '')[:500]}" for r in results))
    draft_chain = _DRAFT_PROMPT | get_llm() | StrOutputParser()
    draft_answer = draft_chain.invoke({'web_context': web_context, 'question': question})
    sources = [r['url'] for r in results]
    item_id = add_pending_item(question, draft_answer, sources)
    return f'Tôi chưa có sẵn dữ liệu này, nhưng đã tìm được thông tin từ nguồn tin cậy và soạn một câu trả lời nháp. Câu trả lời đã được gửi tới Admin để duyệt trước khi chính thức đưa vào hệ thống (mã tham chiếu: {item_id}).'
