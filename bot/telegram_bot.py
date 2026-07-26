import asyncio
import html
import logging
import sys
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters
import config
from bot.auth import is_admin
from bot.rate_limit import check_rate_limit, remaining as rate_remaining, stats as rate_stats
from bot.healthcheck import check_health, format_health_text
from rag.chain import answer_question, _build_stream_generator
from rag.web_fallback import fallback_and_queue_for_review
from rag.pending_store import get_pending_item, mark_item, list_pending
from rag.vector_store import get_vectorstore
from rag.cache_store import stats as cache_stats, cleanup_expired
from langchain_core.documents import Document
from rag.logging_config import setup_logging, log_request, process_uptime_s
setup_logging()
logger = logging.getLogger(__name__)
_user_histories: dict = {}

def _h(text: str) -> str:
    return html.escape(str(text))

def _build_footer(meta: dict) -> str:
    n_ctx = len(meta.get('contexts', []))
    if meta.get('from_cache'):
        return '\n\n⚡ <i>[Từ bộ nhớ đệm]</i>'
    if meta.get('mode') == 'rag' and n_ctx:
        return f'\n\n📚 <i>[Dựa trên {n_ctx} đoạn tài liệu kỹ thuật]</i>'
    return ''

def _truncate_for_telegram(text: str, limit: int=4000) -> str:
    if len(text) <= limit:
        return text
    return text[:limit - 20] + '\n\n⏹ <i>(Câu trả lời dài, đã cắt bớt)</i>'

async def _keep_typing(chat_id: int, context: ContextTypes.DEFAULT_TYPE, stop_event: asyncio.Event):
    while not stop_event.is_set():
        try:
            await context.bot.send_chat_action(chat_id=chat_id, action='typing')
        except Exception:
            pass
        try:
            await asyncio.wait_for(asyncio.shield(stop_event.wait()), timeout=4.0)
        except asyncio.TimeoutError:
            pass

async def _send_review_message(chat_id, context, item_id, item):
    keyboard = InlineKeyboardMarkup([[InlineKeyboardButton('Đồng ý ✅ — Thêm vào CSDL', callback_data=f'approve:{item_id}'), InlineKeyboardButton('Bỏ qua ❌', callback_data=f'reject:{item_id}')]])
    text = f"📥 <b>Kiến thức mới chờ duyệt</b> (mã: <code>{_h(item_id)}</code>)\n\n❓ <b>Câu hỏi:</b> {_h(item['question'])}\n\n💡 <b>Trả lời nháp:</b>\n{_h(item['draft_answer'][:800])}\n\n🔗 <b>Nguồn:</b> {_h(', '.join(item['sources'][:3]))}"
    await context.bot.send_message(chat_id=chat_id, text=text, parse_mode='HTML', reply_markup=keyboard)

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    role = '🔑 Quản trị viên (Admin)' if is_admin(uid) else '👤 Người dùng'
    await update.message.reply_text(f'👋 Xin chào! Tôi là trợ lý kỹ thuật canh tác lúa vùng ĐBSCL.\n\n📋 Vai trò của bạn: {role}\n\n💬 Hãy đặt câu hỏi về kỹ thuật sản xuất lúa chất lượng cao và phát thải thấp!\n\n📚 Dữ liệu: Sổ tay hướng dẫn Quy trình 1 triệu ha ĐBSCL (IRRI/Cục Trồng trọt, 2024)', parse_mode='HTML')

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    base = 'ℹ️ <b>Hướng dẫn sử dụng</b>\n\nGõ bất kỳ câu hỏi về:\n• Làm đất, gieo sạ, quản lý nước\n• Bón phân, quản lý dịch hại\n• Thu hoạch, sấy, bảo quản\n• Quản lý rơm rạ\n• Công nghệ số trong nông nghiệp\n\n<b>Lệnh:</b> /start /help /clearmemory'
    admin_extra = '\n\n🔑 <b>Lệnh Admin:</b>\n/health  — Trạng thái hệ thống\n/pending — Kiến thức chờ duyệt\n/stats   — Thống kê hệ thống'
    text = base + (admin_extra if is_admin(uid) else '')
    await update.message.reply_text(text, parse_mode='HTML')

async def health_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text('❌ Lệnh này chỉ dành cho Admin.')
        return
    await update.message.reply_text('🔍 Đang kiểm tra hệ thống...')
    report = check_health()
    text = format_health_text(report)
    await update.message.reply_text(text, parse_mode='HTML')

async def pending_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text('❌ Lệnh này chỉ dành cho Admin.')
        return
    items = list_pending()
    if not items:
        await update.message.reply_text('✅ Hộp thư chờ duyệt đang trống.')
        return
    await update.message.reply_text(f'📬 Có {len(items)} mục chờ duyệt:')
    for (item_id, item) in list(items.items())[:5]:
        await _send_review_message(update.effective_chat.id, context, item_id, item)

async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text('❌ Lệnh này chỉ dành cho Admin.')
        return
    try:
        vs = get_vectorstore(config.CHROMA_COLLECTION_MAIN)
        count = vs._collection.count()
    except Exception:
        count = '?'
    pending = len(list_pending())
    active_users = len(_user_histories)
    cs = cache_stats()
    rs = rate_stats()
    uptime_s = process_uptime_s()
    uptime_str = f'{uptime_s / 3600:.1f}h' if uptime_s > 3600 else f'{uptime_s / 60:.0f}m'
    await update.message.reply_text(f"📊 <b>Thống kê hệ thống</b>\n\n🕐 Uptime          : <code>{uptime_str}</code>\n🗄 Chunks ChromaDB : <code>{count}</code>\n📬 Chờ duyệt      : <code>{pending}</code>\n👥 User active     : <code>{active_users}</code>\n\n⚡ Cache (SQLite)  : <code>{cs['total_entries']}</code> entries (RAM: {cs['memory_entries']})\n   TTL            : <code>{cs['ttl_days']} ngày</code>\n\n🚦 Rate limit     : <code>{rs['active_users_in_window']}</code> user trong window, giới hạn <code>{rs['limit_per_user']}/{rs['window_seconds']}s</code>\n\n🤖 Mô hình        : <code>{_h(config.GEMINI_CHAT_MODEL)}</code>\n📁 Collection     : <code>{_h(config.CHROMA_COLLECTION_MAIN)}</code>", parse_mode='HTML')

async def clearmemory_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    _user_histories.pop(uid, None)
    await update.message.reply_text('🧹 Đã xóa lịch sử hội thoại. Bot sẽ bắt đầu cuộc trò chuyện mới.', parse_mode='HTML')

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    question = update.message.text.strip()
    if not question:
        return
    uid = update.effective_user.id
    (allowed, wait_seconds, rate_msg) = check_rate_limit(uid)
    if not allowed:
        await update.message.reply_text(rate_msg, parse_mode='HTML')
        log_request(user_id=uid, question=question[:80], mode='rate_limited', cache_hit=False, latency_ms={'total': 0})
        return
    chat_id = update.effective_chat.id
    chat_history = _user_histories.get(uid, [])
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    chunk_queue: asyncio.Queue = asyncio.Queue()

    def _run_stream():
        try:
            for item in _build_stream_generator(question, chat_history):
                loop.call_soon_threadsafe(chunk_queue.put_nowait, item)
        except Exception as exc:
            loop.call_soon_threadsafe(chunk_queue.put_nowait, {'error': str(exc), 'is_final': True})
        finally:
            loop.call_soon_threadsafe(chunk_queue.put_nowait, None)
    loop.run_in_executor(None, _run_stream)
    stop_typing = asyncio.Event()
    typing_task = asyncio.create_task(_keep_typing(chat_id, context, stop_typing))
    sent_msg = None
    full_text = ''
    final_meta = None
    last_edit = 0.0
    EDIT_INTERVAL = 1.2
    try:
        while True:
            item = await chunk_queue.get()
            if item is None:
                break
            if isinstance(item, dict):
                if 'error' in item:
                    stop_typing.set()
                    typing_task.cancel()
                    err_text = f"⚠️ {_h(item['error'])}"
                    if sent_msg:
                        try:
                            await sent_msg.edit_text(err_text, parse_mode='HTML')
                        except Exception:
                            await update.message.reply_text(err_text, parse_mode='HTML')
                    else:
                        await update.message.reply_text(err_text, parse_mode='HTML')
                    return
                if item.get('is_final'):
                    final_meta = item
                continue
            full_text += item
            if sent_msg is None:
                stop_typing.set()
                typing_task.cancel()
                sent_msg = await update.message.reply_text(_h(full_text) + ' ▌', parse_mode='HTML')
                last_edit = loop.time()
            else:
                now = loop.time()
                if now - last_edit >= EDIT_INTERVAL:
                    try:
                        await sent_msg.edit_text(_h(full_text) + ' ▌', parse_mode='HTML')
                        last_edit = now
                    except Exception:
                        pass
    finally:
        stop_typing.set()
        typing_task.cancel()
    if final_meta and sent_msg:
        footer = _build_footer(final_meta)
        final_display = _truncate_for_telegram(_h(full_text) + footer)
        try:
            await sent_msg.edit_text(final_display, parse_mode='HTML')
        except Exception:
            pass
        mode = final_meta.get('mode', 'rag')
        if mode in ('rag', 'general') and (not final_meta.get('from_cache')):
            updated = chat_history + [{'role': 'user', 'content': question}, {'role': 'assistant', 'content': full_text}]
            _user_histories[uid] = updated[-(config.MEMORY_WINDOW * 2):]
    elif sent_msg is None and full_text:
        fallback = _truncate_for_telegram(_h(full_text))
        await update.message.reply_text(fallback, parse_mode='HTML')

async def handle_review_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not is_admin(query.from_user.id):
        await query.edit_message_text('❌ Chỉ Admin mới có quyền duyệt nội dung.')
        return
    (action, item_id) = query.data.split(':', 1)
    item = get_pending_item(item_id)
    if not item:
        await query.edit_message_text('⚠️ Mục này không còn tồn tại (đã được xử lý).')
        return
    if action == 'approve':
        vs = get_vectorstore(config.CHROMA_COLLECTION_MAIN)
        doc = Document(page_content=item['draft_answer'], metadata={'source': 'web_fallback_approved', 'question': item['question'], 'page': 'web'})
        vs.add_documents([doc])
        mark_item(item_id, 'approved')
        await query.edit_message_text(f"✅ Đã duyệt và nạp vào CSDL chính thức.\n\n❓ {_h(item['question'][:100])}", parse_mode='HTML')
    else:
        mark_item(item_id, 'rejected')
        await query.edit_message_text(f"❌ Đã từ chối, không thêm vào CSDL.\n\n❓ {_h(item['question'][:100])}", parse_mode='HTML')

def _warmup():
    from rag.vector_store import get_embeddings, get_vectorstore
    from rag.chain import get_llm
    try:
        logger.info('🔥 Warm-up: khởi tạo LLM, Embedding, ChromaDB...')
        get_embeddings()
        get_vectorstore(config.CHROMA_COLLECTION_MAIN)
        get_llm()
        logger.info('✅ Warm-up hoàn tất — bot sẵn sàng.')
    except Exception as e:
        logger.warning(f'⚠️ Warm-up thất bại (bot vẫn chạy): {e}')

    def _do_cache_warmup():
        from pathlib import Path
        from rag.cache_store import warmup as cache_warmup
        q_path = config.POPULAR_QUESTIONS_PATH
        if not q_path.exists():
            logger.info('Cache warm-up: không tìm thấy file câu hỏi phổ biến, bỏ qua.')
            return
        questions = [l.strip() for l in q_path.read_text(encoding='utf-8').splitlines() if l.strip() and (not l.lstrip().startswith('#'))]
        if not questions:
            return
        logger.info(f'🔥 Cache warm-up: bắt đầu pre-cache {len(questions)} câu hỏi...')
        try:
            result = cache_warmup(questions)
            logger.info(f"Cache warm-up hoàn tất: new={result['newly_cached']}, existing={result['already_cached']}, errors={result['errors']}")
        except Exception as exc:
            logger.error(f'Cache warm-up thất bại: {exc}')
    import threading
    warmup_thread = threading.Thread(target=_do_cache_warmup, daemon=True, name='cache-warmup')
    warmup_thread.start()

def main():
    config.validate_config(require_telegram=True)
    _warmup()
    app = ApplicationBuilder().token(config.TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler('start', start_cmd))
    app.add_handler(CommandHandler('help', help_cmd))
    app.add_handler(CommandHandler('health', health_cmd))
    app.add_handler(CommandHandler('pending', pending_cmd))
    app.add_handler(CommandHandler('stats', stats_cmd))
    app.add_handler(CommandHandler('clearmemory', clearmemory_cmd))
    app.add_handler(CallbackQueryHandler(handle_review_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    logger.info('🤖 Bot đang chạy...')
    app.run_polling(drop_pending_updates=True)
if __name__ == '__main__':
    main()
