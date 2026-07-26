import sys
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')
from pathlib import Path
from langchain_community.document_loaders import PyPDFLoader, Docx2txtLoader, TextLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
import chromadb
import config
from rag.vector_store import get_vectorstore
LOADER_MAP = {'.pdf': PyPDFLoader, '.docx': Docx2txtLoader, '.txt': TextLoader}
MIN_CHUNK_LEN = 50
CHUNK_SIZE = 800
CHUNK_OVERLAP = 150

def load_file(path: Path):
    loader_cls = LOADER_MAP.get(path.suffix.lower())
    if not loader_cls:
        print(f'  [BỎ QUA] Định dạng không hỗ trợ: {path.name}')
        return []
    docs = loader_cls(str(path)).load()
    for d in docs:
        d.metadata['source'] = path.name
    return docs

def chunk_documents(docs):
    splitter = RecursiveCharacterTextSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP, separators=['\n\n', '\n', '. ', '。', ' ', ''])
    chunks = splitter.split_documents(docs)
    filtered = [c for c in chunks if len(c.page_content.strip()) >= MIN_CHUNK_LEN]
    dropped = len(chunks) - len(filtered)
    if dropped:
        print(f'  → Bỏ {dropped} chunks ngắn (<{MIN_CHUNK_LEN} ký tự)')
    return filtered

def reset_collection():
    client = chromadb.PersistentClient(path=config.CHROMA_PERSIST_DIR)
    try:
        client.delete_collection(config.CHROMA_COLLECTION_MAIN)
        print(f"✓ Đã xóa collection '{config.CHROMA_COLLECTION_MAIN}'")
    except Exception:
        print('(Collection chưa tồn tại, bỏ qua)')

def ingest_paths(paths):
    all_docs = []
    for p in paths:
        p = Path(p)
        if not p.exists():
            print(f'  [LỖI] Không tìm thấy: {p}')
            continue
        print(f'  ⏳ Đang nạp: {p.name}')
        docs = load_file(p)
        print(f'     → {len(docs)} trang/đoạn')
        all_docs.extend(docs)
    if not all_docs:
        print('Không có tài liệu nào được nạp.')
        return
    print(f'\n⚙ Đang chia chunk (size={CHUNK_SIZE}, overlap={CHUNK_OVERLAP})...')
    chunks = chunk_documents(all_docs)
    print(f'  → Tổng {len(chunks)} chunks')
    print(f'\n⚙ Đang nhúng vector và lưu vào ChromaDB...')
    vs = get_vectorstore(config.CHROMA_COLLECTION_MAIN)
    batch_size = 100
    for i in range(0, len(chunks), batch_size):
        batch = chunks[i:i + batch_size]
        vs.add_documents(batch)
        print(f'  → Đã nạp {min(i + batch_size, len(chunks))}/{len(chunks)} chunks')
    print(f"\n✅ Hoàn tất! {len(chunks)} chunks trong collection '{config.CHROMA_COLLECTION_MAIN}'")

def main():
    config.validate_config()
    do_reset = '--reset' in sys.argv
    paths_arg = [a for a in sys.argv[1:] if not a.startswith('--')]
    if do_reset:
        reset_collection()
    if paths_arg:
        ingest_paths(paths_arg)
    else:
        config.RAW_DATA_DIR.mkdir(parents=True, exist_ok=True)
        paths = [str(p) for p in config.RAW_DATA_DIR.iterdir() if p.suffix.lower() in LOADER_MAP]
        if not paths:
            print(f'Thư mục {config.RAW_DATA_DIR} trống. Hãy đặt file PDF/Word/TXT vào đó.')
            return
        ingest_paths(paths)
if __name__ == '__main__':
    main()
