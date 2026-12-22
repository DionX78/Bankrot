# PROJECT MAP — bankrot_bot

*Сгенерировано: 2026-12-22 11:35*
*Скрипт: `tools/gen_map.py`. Файл автогенерируемый — не редактировать вручную.*

## Дерево
```
.gitignore
PLAN.md
PRODUCT.md
README.md
bot.py
callback_adapter.py
config.py
core.py
doc_chunker.py
doc_reader.py
egrul.py
export_csv.py
funnel.py
leads.db
leads.py
llm.py
nurturing.py
ocr.py
project_dump14.12.2026_112906.txt
project_dump14.12.2026_151253.txt
requirements.txt
scan_project.py
stt.py
vk_adapter.py
web_adapter.py
web_adapter.py.bak_1797391715
deploy/
  bankruptcy-bot-callback.service
  bankruptcy-bot-longpoll.service
  vk-nginx-snippet.conf
extractors/
  __init__.py
  base.py
  common.py
  doc_classifier.py
  fns_accounts.py
  fns_export.py
  fns_income.py
  gateway.py
  ki_okb.py
  rosreestr_csv.py
storage/
  egrul_cache.db
  lawyer_1/
    leads/
      lead_1/
        1796801702_Копия кредитного отчета от 20.08.2026 года.pdf
        1796801702_Копия кредитного отчета от 20.08.2026 года.pdf.text.json
        1797424052_1797420052_Выгрузка по ИНН 503614688324 от 30.11.2026 13.33.23.xlsx
        1797424512_Выгрузка по ИНН 503614688324 от 30.11.2026 13.33.23.xlsx
        1797426453_aabf5d0d71b844f1befa2c66a13a5bf7_261117T100837.193_gpi.pdf
        1797437296_2025-2256441273.pdf.pdf
        1797489206_2022-1766169779.pdf.pdf
        1797517863_my_objects (1).txt
tools/
  gen_map.py
```

## Файлы

### `.gitignore` (10 стр.)

### `PLAN.md` (40 стр.)

### `PRODUCT.md` (127 стр.)

### `README.md` (110 стр.)

### `bot.py` (11 стр.)
импорты: `nurturing`, `vk_adapter`
_пусто / без явных объявлений_

### `callback_adapter.py` (82 стр.)
импорты: `config`, `fastapi`, `vk_adapter`
- ƒ def get_vk() — Лениво создаём сессию ВК, чтобы не падать при старте без токена.
- ƒ def check_secret(request: Request)
- ƒ async def callback(request: Request)
- ƒ async def root()

### `config.py` (50 стр.)
_пусто / без явных объявлений_

### `core.py` (183 стр.)
импорты: `config`, `funnel`, `leads`, `llm`
- ƒ def get_session(user_id)
- ƒ def _save(user_id, session)
- ƒ def respond(session, text, user_id) — Возвращает (messages, lead): сообщения для отправки и лид, если собран.

### `doc_chunker.py` (235 стр.)
- 🏛 **Chunk**
- ƒ def split_by_pages(pages: List[Tuple[int, str]], max_chars: int) -> List[Chunk] — Режет документ на чанки строго по границам страниц — записи не рвутся посередине.
- ƒ def build_doc_header(pages: List[Tuple[int, str]], max_chars: int) -> str — Шапка документа: начало первой непустой страницы. Даёт модели понимание,
- ƒ def build_user_message(header: str, chunk: Chunk, block_prompt: str) -> str — Собирает сообщение для LLM: шапка документа + правила чанка + блочный промпт + текст.
- ƒ def run_map_reduce(pages: List[Tuple[int, str]], block_prompts: Dict[str, str], extract_fn: Callable[[str, str], dict], max_chars: int) -> Dict[str, dict] — Универсальный проход по документу.
- ƒ def _norm(value) -> str — Нормализация для сравнения: регистр, ё/е, пунктуация, форма организации.
- ƒ def _first_field(rec: dict, hints) -> str
- ƒ def _ids_of(rec: dict) -> List[str]
- ƒ def _record_key(rec: dict) -> str — Ключ дедупликации: имя + все найденные номера/счета.
- ƒ def _has_conflicts(a: dict, b: dict) -> List[str]
- ƒ def _absorb(target: dict, extra: dict) -> bool — Дополняет target полями из extra. Возвращает True, если записи объединились.
- ƒ def _merge_records(records: List[dict]) -> List[dict] — Дедупликация и слияние записей одного списка.
- ƒ def merge_chunk_results(chunk_outputs: List[dict]) -> Dict[str, List[dict]] — Объединяет ответы LLM по всем чанкам. Форма результата повторяет форму

### `doc_reader.py` (290 стр.)
импорты: `config`, `fitz`, `requests`
- 🏛 **DocReaderError** — Базовая ошибка извлечения. message готов для показа пользователю.
- 🏛 **OcrTimeoutError**
-   · def __init__(self, message: Optional[str])
- 🏛 **OcrApiError**
-   · def __init__(self, status_code, message: str, raw: str)
- 🏛 **EmptyDocumentError**
-   · def __init__(self)
- 🏛 **ParsedDocument**
-   · def full_text(self) -> str
- ƒ def read_document(file_bytes: bytes, mime: str) -> ParsedDocument — Единая точка входа для любых поддерживаемых документов.
- ƒ def _looks_like_image(data: bytes) -> bool
- ƒ def _read_pdf(file_bytes: bytes) -> ParsedDocument
- ƒ def _ocr_pdf_async(file_bytes: bytes) -> List[Tuple[int, str]] — Асинхронный OCR многостраничного PDF: submit -> поллинг getRecognition (JSONL).
- ƒ def _parse_jsonl_pages(raw: str) -> List[Tuple[int, str]] — Ответ getRecognition — JSONL: одна строка = одна страница.
- ƒ def _recognize_image_sync(content: bytes, mtype: str) -> str
- ƒ def _annotation_text(ann: dict) -> str
- ƒ def _headers() -> dict
- ƒ def _post(url: str, body: dict) -> dict

### `egrul.py` (215 стр.)
импорты: `config`, `fitz`, `pymupdf`, `requests`
- ƒ def _db()
- ƒ def _extract_address(pdf_bytes) — Адрес юрлица из текста выписки ЕГРЮЛ.
- ƒ def _find_addr_full(node) — Рекурсивно ищет в вложенном JSON открытых данных поле «АдресПолн».
- ƒ def _from_checko_api(inn) — API checko.ru: юрлицо (ЕГРЮЛ) или ИП (ЕГРИП) одним запросом.
- ƒ def _from_fns(inn) — Официальная выписка ФНС: поиск -> выдача -> PDF выписки -> адрес.
- ƒ def _request(inn)
- ƒ def _fetch_and_cache(inn)
- ƒ def get_by_inn(inn) — Неблокирующий вызов: из кэша — мгновенно; нет в кэше — запуск фоновой

### `export_csv.py` (23 стр.)
импорты: `config`
- ƒ def export()

### `funnel.py` (671 стр.)
импорты: `config`
- ƒ def kb(rows, one_time)
- ƒ def _msg(text, keyboard)
- ƒ def _fmt(n) — 15000 -> '15 000'
- ƒ def decide_route(session)
- ƒ def build_smeta(session, route)
- ƒ def progress_text(session) — Возвращает строку прогресс-бара для текущего шага или пустую строку.
- ƒ def handle_step(session, state, value) — Принимает уже распознанное нейросетью значение (ключ) и двигает воронку.

### `leads.db` (104 стр.)

### `leads.py` (329 стр.)
импорты: `config`
- ƒ def init_db(path)
- ƒ def save_session(user_id, session)
- ƒ def load_session(user_id)
- ƒ def save_lead(vk_id, lead, lawyer_id, integration_id, path) — Сохраняет заявку в новую структуру. Возвращает id записи.
- ƒ def get_leads_by_lawyer(lawyer_id, path) — Возвращает все заявки конкретного юриста (свежие сверху).
- ƒ def format_lead(lead, vk_id) — Человекочитаемый текст уведомления для юриста.
- ƒ def get_settings(lawyer_id)
- ƒ def get_lawyer_by_email(email)
- ƒ def get_leads_by_lawyer(lawyer_id, status_filter)
- ƒ def update_lead_status(lead_id, new_status)
- ƒ def get_lawyer_by_email(email)
- ƒ def get_leads_by_lawyer(lawyer_id, status_filter)
- ƒ def update_lead_status(lead_id, new_status)
- ƒ def save_document(lead_id, doc_type, file_path, block_type, doc_title)
- ƒ def get_lead_by_id(lead_id)
- ƒ def get_documents_by_lead(lead_id, block_type)
- ƒ def update_lead_data(lead_id, new_data_json)
- ƒ def get_document_by_id(doc_id)
- ƒ def delete_document_by_id(doc_id)

### `llm.py` (374 стр.)
импорты: `config`, `funnel`, `requests`
- ƒ def available()
- ƒ def analyze(session, user_text, question, choices, history) — Универсальный вызов LLM для обработки шага опроса.
- ƒ def analyze_topic(session, text) — Анализирует текст, когда бот ждет вопрос от клиента.
- ƒ def extract_legal_data(text) — Извлекает структурированные данные (кредиторы, имущество) из сырого текста.
- 🏛 **LlmError** — Ошибка вызова LLM. Сообщение готово для показа пользователю.
- ƒ def extract_chunk(block_type, user_message) — Вызов LLM для одного чанка документа.

### `nurturing.py` (63 стр.)
импорты: `config`, `leads`, `vk_adapter`
- ƒ def check_inactive_sessions() — Проходит по базе и находит тех, кто не закончил опрос.
- ƒ def run_nurturing_loop() — Фоновая задача, которая проверяет базу раз в час.
- ƒ def start_nurturing() — Запускает фоновый поток.

### `ocr.py` (129 стр.)
импорты: `config`, `requests`
- ƒ def _headers()
- ƒ def recognize_image_sync(file_bytes, mime_type, model) — Синхронное распознавание для изображений (JPEG/PNG) и одностраничных PDF.
- ƒ def recognize_pdf_async(file_bytes, model, timeout_sec) — Асинхронное распознавание для PDF (любое количество страниц).

### `project_dump14.12.2026_112906.txt` (4575 стр.)

### `project_dump14.12.2026_151253.txt` (5230 стр.)

### `requirements.txt` (10 стр.)

### `scan_project.py` (273 стр.)
- ƒ def _is_project_excluded_path(rel_path) — Проверяет, попадает ли относительный путь под проектные исключения.
- ƒ def _is_project_excluded_file(filename) — Проверяет имя файла по проектным исключениям.
- ƒ def make_output_filename(root_dir: str) -> str
- ƒ def safe_read_bytes(file_path)
- ƒ def decode_bytes(content_bytes)
- ƒ def _filter_dirnames(dirnames, rel_dir) — Универсальная + проектная фильтрация папок.
- ƒ def scan_project()

### `stt.py` (42 стр.)
импорты: `config`, `requests`
- ƒ def transcribe(audio_bytes, audio_format) — Универсальная функция распознавания речи.

### `vk_adapter.py` (160 стр.)
импорты: `config`, `core`, `leads`, `requests`, `stt`, `vk_api`
- ƒ def log(message)
- ƒ def make_vk()
- ƒ def send(vk, peer_id, text, keyboard)
- ƒ def notify_admin(vk, vk_id, lead) — Отправляет лид в личку юристу. Не критично, если не получилось: лид уже в базе.
- ƒ def process_message(vk, obj)
- ƒ def extract_message(raw)
- ƒ def run()

### `web_adapter.py` (659 стр.)
импорты: `config`, `core`, `doc_chunker`, `doc_reader`, `docx`, `extractors`, `fastapi`, `leads`, `llm`, `ocr`, `openpyxl`, `pydantic`, `stt`, `uvicorn`, `vk_adapter`
- ƒ async def chat_endpoint(request: Request) — Принимает текст от виджета, возвращает ответ бота.
- ƒ async def get_history(user_id: str) — Возвращает историю диалога для восстановления на странице.
- 🏛 **LoginData**
- ƒ async def admin_login(data: LoginData)
- ƒ async def get_admin_leads(lawyer_id: int, status: str)
- ƒ async def set_lead_status(lead_id: int, request: Request)
- ƒ async def upload_document(lead_id: int, request: Request) — Загружает файл в папку лида. Файл классифицируется по содержимому:
- ƒ def _read_office_file(path) — Читает текст из Word (.docx) и Excel (.xlsx) бесплатно, без OCR.
- ƒ async def extract_data(lead_id: int, request: Request) — Читает документ (doc_reader), нарезает на чанки (doc_chunker),
- ƒ async def personal_from_ki(lead_id: int) — Личные данные из кредитной истории: раздел «ПЕРСОНАЛЬНЫЕ ДАННЫЕ».
- ƒ async def save_lead_custom_data(lead_id: int, request: Request) — Сохраняет проверенные юристом данные в БД.
- ƒ async def get_lead_documents(lead_id: int, block_type: str) — Возвращает список всех документов, прикрепленных к лиду.
- ƒ async def download_document(doc_id: int) — Скачивает файл документа по его ID.
- ƒ async def delete_document(doc_id: int) — Удаляет документ с сервера и из базы.
- ƒ async def stt_endpoint(request: Request) — Принимает аудиофайл от виджета, конвертирует в oggopus и возвращает распознанный текст.
- ƒ def read_index()
- ƒ def read_admin()
- ƒ def read_robots()

### `web_adapter.py.bak_1797391715` (868 стр.)

### `deploy/bankruptcy-bot-callback.service` (13 стр.)

### `deploy/bankruptcy-bot-longpoll.service` (13 стр.)

### `deploy/vk-nginx-snippet.conf` (11 стр.)

### `extractors/__init__.py` (4 стр.)
импорты: `.`, `base`
_пусто / без явных объявлений_

### `extractors/base.py` (47 стр.)
- 🏛 **Extractor** — Базовый класс движка. Каждый формат документа — свой наследник.
-   · def detect(self, pages) — Уверенность, что документ этого формата: число 0..1.
-   · def prefilter(self, pages, block_type) — Префильтр страниц перед LLM. По умолчанию — без изменений.
-   · def enrich_creditors(self, extracted_data, all_pages) — Бесплатное дообогащение блока «Кредиторы» (ИНН, основание, адреса).
-   · def personal_from_pages(self, pages) — Персональные данные из КИ. По умолчанию — пусто.
- ƒ def register(engine) — Регистрация движка. Принимает класс или экземпляр, годится и как декоратор.
- ƒ def detect_best(pages) — Возвращает (лучший движок или None, лучшую уверенность 0..1).

### `extractors/common.py` (48 стр.)
- ƒ def norm_name(s) — Нормализация наименования для сопоставления: регистр, кавычки, пунктуация.
- ƒ def extract_is_empty(data) — True, если во всех списках результата нет ни одной записи.
- ƒ def date_words_to_iso(day, month_word, year) — «29 апреля 1992» -> «29.04.1992»; None, если месяц не распознан.
- ƒ def val_after(line, keyword, nxt) — Значение после ключевого слова: в той же строке или на следующей.

### `extractors/doc_classifier.py` (155 стр.)
импорты: `extractors`, `fitz`, `openpyxl`, `pymupdf`
- ƒ def pdf_text(path, max_pages)
- ƒ def det_accounts(path)
- ƒ def det_income(path)
- ƒ def det_taxes(path)
- ƒ def det_credit(path)
- ƒ def _plural_obj(n)
- ƒ def det_rosreestr_csv(path) — Выгрузка «Мои объекты» из ЛК Росреестра. Опознаём исключительно по
- ƒ def classify(path)

### `extractors/fns_accounts.py` (104 стр.)
импорты: `fitz`, `pymupdf`
- ƒ def read_text(path)
- ƒ def detect(path) — Наша ли это справка. КИ и другие PDF маркеры не содержат —
- ƒ def norm_type(t)
- ƒ def process(path) — Возвращает {"accounts": [...], "meta": {...}}.

### `extractors/fns_export.py` (145 стр.)
импорты: `openpyxl`
- ƒ def _classify(view) — Вид обязательства → (раздел, наименование для списка кредиторов).
- ƒ def _parse_amount(raw) — '841.00 ₽' → Decimal('841.00'); числа openpyxl — как есть.
- ƒ def _read_sheet(wb, sheet_name, period_header) — Возвращает [(вид, сумма, период)], шапку ищет сам.
- ƒ def process_xlsx(path) — Главная точка входа. Возвращает:

### `extractors/fns_income.py` (184 стр.)
импорты: `fitz`, `pymupdf`
- ƒ def read_lines(path)
- ƒ def detect(path)
- ƒ def fnum(s)
- ƒ def process(path) — Возвращает {"income": [...], "meta": {...}}.

### `extractors/gateway.py` (76 стр.)
импорты: `.`, `doc_chunker`, `llm`
- ƒ def _detect(pages)
- ƒ def engine_name(pages)
- ƒ def prefilter(pages, block_type)
- ƒ def extract_block(pages, block_type) — LLM-извлечение блока: выбор движка, защита бюджета, run_map_reduce.
- ƒ def enrich_creditors(extracted_data, all_pages)
- ƒ def personal_from_pages(pages)

### `extractors/ki_okb.py` (390 стр.)
импорты: `base`, `egrul`
- ƒ def _norm_name(s) — Нормализация наименования для сопоставления: регистр, кавычки, пунктуация.
- ƒ def _active_credit_pages(pages, block_type) — Префильтр для кредитных отчётов: если блок «creditors» и документ —
- ƒ def _extract_inn_map(all_pages) — Сканирует страницы документа и собирает «наименование источника → ИНН/ОГРН».
- ƒ def _val_after(line, keyword, nxt) — Значение после ключевого слова: в той же строке или на следующей.
- ƒ def _extract_basis_map(all_pages) — Собирает по разделам кредиторов реквизиты сделки: тип, номер, дату.
- ƒ def _clean_personal(s)
- ƒ def _personal_val_after(text, keyword) — Значение после ключевого слова до ближайшего другого ключевого слова
- ƒ def _personal_from_text(pages) — Персональные данные из раздела «ПЕРСОНАЛЬНЫЕ ДАННЫЕ» кредитного отчёта.
- ƒ def _personal_fields(section) — Разбор полей из одного фрагмента персональных данных.
- ƒ def _enrich_creditors(extracted_data, all_pages) — Обогащение кредиторов без нейросети: ИНН/ОГРН — регулярными выражениями
- 🏛 **KiOkbExtractor** — Движок для кредитных отчётов формата ОКБ (сервис credistory.ru).
-   · def detect(self, pages)
-   · def prefilter(self, pages, block_type)
-   · def enrich_creditors(self, extracted_data, all_pages)
-   · def personal_from_pages(self, pages)

### `extractors/rosreestr_csv.py` (78 стр.)
- ƒ def _read_rows(path)
- ƒ def process_csv(path)

### `storage/egrul_cache.db` (13 стр.)

### `storage/lawyer_1/leads/lead_1/1796801702_Копия кредитного отчета от 20.08.2026 года.pdf` (10896 стр.)

### `storage/lawyer_1/leads/lead_1/1796801702_Копия кредитного отчета от 20.08.2026 года.pdf.text.json` (1 стр.)

### `storage/lawyer_1/leads/lead_1/1797424052_1797420052_Выгрузка по ИНН 503614688324 от 30.11.2026 13.33.23.xlsx` (633 стр.)

### `storage/lawyer_1/leads/lead_1/1797424512_Выгрузка по ИНН 503614688324 от 30.11.2026 13.33.23.xlsx` (633 стр.)

### `storage/lawyer_1/leads/lead_1/1797426453_aabf5d0d71b844f1befa2c66a13a5bf7_261117T100837.193_gpi.pdf` (887 стр.)

### `storage/lawyer_1/leads/lead_1/1797437296_2025-2256441273.pdf.pdf` (1040 стр.)

### `storage/lawyer_1/leads/lead_1/1797489206_2022-1766169779.pdf.pdf` (1104 стр.)

### `storage/lawyer_1/leads/lead_1/1797517863_my_objects (1).txt` (2 стр.)

### `tools/gen_map.py` (293 стр.)
- ƒ def should_skip_file(name: str) -> bool
- ƒ def walk_dirs(root: Path) — os.walk с фильтрацией мусора и сортировкой.
- ƒ def _func_sig(node)
- ƒ def parse_py(path: Path) — Возвращает (items, error). items = [(kind, name, sig, doc, line)]
- ƒ def extract_imports(path: Path) — Внутренние и сторонние импорты (без stdlib).
- ƒ def parse_js_ts(path: Path)
- ƒ def analyze_file(path: Path)
- ƒ def file_lines(p: Path) -> int
- ƒ def build_map(root: Path) -> str
- ƒ def build_summary(root: Path) -> str
- ƒ def main()

---
*Конец карты.*