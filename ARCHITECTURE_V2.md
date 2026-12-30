# Архітектура платформи LU4 Black Companion v2

Документ фіксує узгоджену на архітектурній нараді цільову модель переходу від локального однокористувацького застосунку (`app/lu4_db*.json` + Flask + `index.html` + Tkinter HUD) до багатокористувацької real-time платформи.

---

## 1. Цільовий стек (Open-Source, 0\$ ліцензій)

- **Інфраструктура (Self-hosted VPS, Docker Compose):**
  - **PostgreSQL 17** — основне транзакційне сховище (`pg_trgm`, `unaccent`, `citext`, нативне помісячне партиціювання для `price_history`, Row-Level Security).
  - **Valkey / Redis 7** — внутрішня шина подій (Streams + Pub/Sub), кеш активних сигналів, кворуми, cooldown Telegram-сповіщень та розподілені блокування (`tavern:claim`).
  - **FastAPI (Python 3.12+ / Uvicorn)** — асинхронний API, приймач батчів HUD/Таверни, інкрементальний рушій сигналів із перевикористанням перевірених модулів (`app/market_filters.py`, `app/tavern_engine.py`, `app/armor_sets.py`, `app/app_settings.py`).
  - **Centrifugo** — виділений Go-брокер реального часу (WebSocket + автоматичний fallback на SSE) для доставки дельт <100 мс із відновленням пропущених подій (`epoch + offset`).
  - **Caddy v2 + Cloudflare** — автоматичний TLS 1.3, HTTP/2 & HTTP/3, Brotli/zstd стиснення, WAF, rate limiting та **Cloudflare R2** для кешування 5 623 іконок і статичних JSON-довідників.
- **Фронтенд:** **Vite + React 19 + TypeScript + Tailwind CSS v4 + TanStack Table v8 + TanStack Virtual + TanStack Query v5 + Zustand**.
  - Повна віртуалізація великих таблиць і комбобоксів (у DOM ~30 видимих рядків, жодних 15 000 `<option>` і жодних глобальних `MutationObserver`).
  - Code-splitting по вкладках, серверна пагінація й пошук, відмова від небезпечного `innerHTML` на користь автоматичного екранування React + суворий CSP.
- **Десктопний оверлей (HUD):**
  - **Фаза 3A (швидкий перехід):** заміна `PIL.ImageGrab` + дискових 22 МБ BMP + підпроцесу `win_ocr.ps1` на in-memory WinRT OCR у Python, локальну SQLite WAL чергу `hud_outbox.db` і роботу виключно через HTTP/SSE API (0 прямого доступу до файлів сервера).
  - **Фаза 3B (цільовий клієнт):** легкий десктопний бінарник на **Tauri v2 (Rust + WebView2)** із захопленням через Windows Graphics Capture / DXGI (`2–5 мс`, 0 байт на диск), нативним `windows::Media::Ocr` (`35–90 мс`), справжнім Win32 click-through (`WS_EX_TRANSPARENT | WS_EX_LAYERED`) та `RegisterHotKey`.

---

## 2. Нормалізована схема бази даних (PostgreSQL 17)

### A. Спільні глобальні дані (Shared Global Data)
- **Довідники:** `catalog_items` (з `GIN gin_trgm_ops` для миттєвого пошуку), `catalog_craft_ingredients`, `ref_price_bands` (суто OCR sanity-check), `mc_shop_catalog`, `npc_shop_prices`, `mobs`, `mob_drops` (drop + spoil), `mob_spawns`, `quests`, `promos`, `sync_metadata`.
- **Живий ринок:**
  - `market_lots`: зберігає всі валідні лоти з атрибуцією `submitted_by_user_id` і `is_direct_scan` **без автовидалення по віку**.
    - Унікальний індекс `(base_item_norm, variant_key, side, seller_norm) WHERE deleted_at IS NULL` для `UPSERT` продавця.
    - Атомарний `AFTER INSERT` тригер `trg_enforce_20_lot_cap` із `pg_advisory_xact_lock` забезпечує суворий ліміт **20 лотів на `(товар, варіант, сторона)`** (із захистом від спам-витіснення одним користувачем).
    - Частковий композитний індекс `idx_market_lots_active_signals` на `(observed_at DESC, base_item_norm, variant_key, side) INCLUDE (price, qty, seller, crystals, crystal_grade, city) WHERE deleted_at IS NULL AND backend_price_flag = 'ok' AND is_broken = FALSE` обслуговує **вікно ≤72 год (3 дні)** за <3 мс.
    - Частковий індекс `idx_market_lots_live_crystal_buys` (`WHERE side = 'buy' AND variant_key = 'base' AND is_crystal_item = TRUE ...`) гарантує розрахунок кристалізації **лише за живими скупниками (Buy)**.
  - `price_history`: помісячне партиціювання `PARTITION BY RANGE (observed_at)` без обрізання у 500 записів.
  - `trade_signals`: матеріалізований зріз активних 72г-сигналів, синхронізований із Redis.
- **Таверна:** `tavern_lots` (PK `shop_id`), винесені з JSON `tavern_lot_items` (частковий індекс для базових `+0` торгових речей) та `global_research_tasks`.

### B. Приватні дані користувача (Per-User Private Data + RLS)
Усі таблиці захищені політиками PostgreSQL Row-Level Security (`user_id = current_setting('app.current_user_id')::uuid`):
- `users`, `user_settings` (усі 42 налаштування HUD/сайту, без зберігання чужих BotFather-токенів), `user_watchlists`, `user_price_corridors`, `user_quest_progress`, `user_clan_basket`, `user_farm_sessions`, `user_signal_history`, `user_tavern_task_prefs` (`ignored`/`deferred`).

---

## 3. Протоколи реального часу та мережі

- **Топіки підписок (Centrifugo / SSE):**
  - `market:live:<server>` — інкрементальні події `lot.upsert`, `lot.delete`, `lot.evict`, `npc_price.upsert` (~300 Б, micro-batching 50–150 мс).
  - `signals:live:<server>` — події `signal.upsert`, `signal.remove` після інкрементального перерахунку по зміненому предмету (<10 мс).
  - `tavern:live:<server>` — легкі картки лотів `tavern.upsert` / `tavern.sold` (без масивів інвентарю; повний склад завантажується на вимогу через `GET /api/v2/tavern/lot/{shopId}`).
  - `user:<user_id>:personal` — приватні сповіщення, налаштування, історія угод і watchlist-алерти.
- **HUD → Сервер:** `POST /api/v2/ingest/market-batch` (HTTPS/2 + `gzip`, ідемпотентний `event_id`, локальна черга повторів `hud_outbox.db` при офлайні).
- **Chrome-розширення Таверни → Сервер:** `POST /api/v2/tavern/claim` із координацією у Redis (`SET NX EX 30`), щоб різні користувачі не дублювали скани одних і тих самих `shopId` і не ловили HTTP 429 від `lu4.org`.

---

## 4. Безпека, Анти-отруєння ринку та Anti-Cheat сумісність

1. **Автентифікація й авторизація:** вхід через **Discord OAuth2 / Telegram Login Widget** (`HttpOnly; Secure; SameSite=Lax` cookie-сесії), рольова модель (`viewer`, `member`, `trusted_scanner`, `moderator`, `admin`), та **Scoped Device API Keys** (`lu4_hud_...`, `lu4_ext_...`) із збереженням лише SHA-256/Argon2id хешів.
2. **Централізований Telegram-бот:** єдиний серверний бот у Secret Manager; гравець підключає алерти одноразовим deep-link `/start <nonce>` без передачі секретних токенів через браузер або БД.
3. **Захист від отруєння ринкових цін:**
   - Append-only журнал спостережень `market_observations`, обов'язкова серверна Pydantic v2 валідація без клієнтських обходів `is_sane_market_price`.
   - `trust_score` сканера + квота шарів від одного користувача в 20-слотовому вікні + зважений кворум для високодохідних сигналів і переведення лотів Таверни в `sold`.
   - `purchaseUrl` генерується виключно сервером; видалення чужого лоту працює через систему голосів `lot_gone_vote`.
4. **100% Anti-Cheat безпека (UE5 / Active AntiCheat):** виключно пасивне захоплення зображення через стандартний Windows Graphics Capture / DXGI, **заборона** `OpenProcess`, читання пам'яті, інжекту DLL, перехоплення пакетів і симуляції вводу (`SendInput` / `PostMessage`).

---

## 5. План поетапного переходу (4 фази без зупинки сервісу)

- **Фаза 0 (виконано):** екстрене зняття критичних фризів у `app/index.html` і `app/lu4_hud_overlay.py`, закриття `static_folder=None` і жорсткого CORS у `app/server.py`.
- **Фаза 1 (БД + FastAPI ядро):** підняття Docker Compose (`PostgreSQL 17 + Valkey + FastAPI + Alembic`), ідемпотентна міграція `lu4_db*.json` у PostgreSQL із перевіркою паритету всіх 97+ тестів та інваріантів ринку.
- **Фаза 2 (Real-Time + Новий React-сайт):** підключення Centrifugo, винесення іконок/довідників у CDN/R2, поступове перенесення всіх 8 вкладок у Vite + React 19 + TanStack Virtual без втрати жодної функції.
- **Фаза 3 (Десктопний HUD без PowerShell/BMP):** переведення OCR на in-memory WinRT API + `hud_outbox.db` + HTTP/SSE API (3A) із подальшою збіркою нативного клієнта Tauri v2 + DXGI + click-through (3B).
- **Фаза 4 (Онлайн-режим для спільноти):** запуск OAuth-входу, RLS ізоляції, `trust_score` кворуму, координації Таверни `tavern/claim` та єдиного Telegram-бота.
