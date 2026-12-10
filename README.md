# Дайджест Butcher Hero

Инструмент для команды **Multicast Games**: раз в сутки собирает сторонние публикации, ролики и обсуждения про **Butcher Hero**, отфильтровывает официальные каналы студии, делает краткую выжимку на русском языке и выводит ленту на мобильную веб-страницу с архивом.

## Быстрый старт (деморежим без API-ключей)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

python -m src.cli run --demo
python -m src.cli serve
```

Веб-интерфейс откроется на `http://127.0.0.1:8000`.

## Боевой режим (Live + ИИ)

1. Скопируйте `.env.example` в `.env`.
2. Выставьте `DIGEST_MODE=live` и подключите один из бесплатных провайдеров:
   - **OpenRouter (`:free`):** `AI_PROVIDER=openrouter`, `OPENROUTER_API_KEY=...`, `OPENROUTER_MODEL=google/gemma-4-31b-it:free` (при лимите автоматически пробует `openrouter/free`)
   - **Gemini API:** `AI_PROVIDER=gemini`, `GEMINI_API_KEY=...`
   - **Qwen / локальная модель (OpenAI-compatible):** `AI_PROVIDER=openai_compatible`, `LLM_BASE_URL=...`, `LLM_API_KEY=...`, `LLM_MODEL=qwen-turbo`
3. Запустите сбор вручную:
   ```powershell
   python -m src.cli run --live
   ```

## Источники данных

| Источник | По умолчанию | Примечание |
| --- | --- | --- |
| Reddit | Live | Публичный JSON API (`search.json`, `/r/{sub}/new.json`, загрузка комментариев для отслеживания новых аргументов) с фоллбэком на `.rss` при 403. |
| YouTube | Live | RSS каналов и поиск видео. Если доступен только заголовок, ставится пометка «Только заголовок». |
| Веб / Steam | Live | Steam News API (`4744010`), прямые RSS из `config/sources.yaml`, встроенный поиск `ddgs` (и опциональный локальный SearXNG). |
| X (Twitter) | Saved | Работает на сохранённых данных (`data/demo_fixtures.json`) из-за ограничений API X; при наличии RSS-моста можно указать `rss_bridge_url` в `config/sources.yaml`. |

## Фильтрация студии и поиск

- `config/studio_channels.yaml` — официальные домены (`multicastgames.com`, `butcherhero.ru`, `butcher-hero.com`), аккаунты Reddit, YouTube, X и издатель Steam. Официальные посты, зеркала и пустые перепосты отсеиваются. Сторонние разборы патчей и споры с анонсами сохраняются с блоком «Что добавил автор».
- `config/sources.yaml` — запросы по названию игры и механикам (*Hook'n'Chew*, *Soul Graph*, *Adaptive Gluttony*) + стоп-слова для отсева одноимённых игр (*Dota 2 / Pudge*, *Diablo*, *Hero Wars*).

## Пример выпуска (`run --demo`)

В `data/demo_fixtures.json` объединены как контрольные сценарии для проверки фильтров, так и **часть реальных публикаций, сохранённых после живого прогона** (с обложками и рабочими ссылками) — чтобы проверяющий мог увидеть реальный результат работы сервиса без API-ключа.

После `python -m src.cli run --demo` формируются **6 карточек** (2 официальных/зеркальных поста и 1 статья про Dota 2 отсеиваются, а 2 обсуждения одной темы с Reddit и X объединяются):

1. **Разбор патча 0.8.4: тесты Vampire's Sanctum и баг Soul Graph** (`Видео`, `youtube`, *HookMaster Plays*) — с пометкой «Разбор патча студии» и блоком «Что добавил автор».
2. **Спор о сложности Shroomvale 40+ и потолке Adaptive Gluttony** (`Обсуждение`, `reddit` + `x`) — ветки с двух площадок объединены в одну карточку, факты отделены от мнений и багрепортов.
3. **Butcher Hero: All Hidden Chest Locations in Meadowlands & Candyland** (`Гайд`, `web`) — помечен как «Только заголовок».
4–6. **Реальные находки из живого прогона:** прохождение зоны 8 Shroomvale (`YouTube`), туториал по фарму и прокачке (`YouTube`) и карточка релиза на `AppMagic`.

## Автотесты

```powershell
pytest -v
```

Все **8 тестов** в `tests/test_digest.py`:
- `test_studio_official_post_and_mirror_excluded` — исключение официального поста студии (`multicastgames.com`) и его пустого репоста/зеркала;
- `test_independent_review_of_studio_patch_kept` — сохранение стороннего разбора этого же патча с выделением вклада автора;
- `test_idempotent_rerun_no_duplicates` — повторный запуск без дублей и статус `no_new_items`;
- `test_ai_quota_exhausted_preserves_data` — сохранение существующих карточек и фиксация ошибки при исчерпании квоты ИИ (`429`);
- `test_old_thread_with_new_comment_detected` — повторное попадание старой ветки в обработку при появлении нового комментария;
- `test_unrelated_same_name_game_excluded` — отсев одноимённой игры (*Dota 2 Pudge*);
- `test_web_ui_renders_demo_digest` — рендер мобильной страницы, бейджей происхождения, обложек и форм настроек;
- `test_ai_settings_endpoint_updates_without_leaking_key` — смена ИИ-провайдера и модели через UI без утечки API-ключа в HTML.

## Использование ИИ и ручная проверка

- **Где использовался ИИ:** генерация первоначального каркаса сборщиков (`reddit.py`, `youtube.py`, `web.py`), HTML/CSS-вёрстки, стартовых фикстур и системного промпта для `Summarizer`. В рантайме ИИ (по умолчанию `google/gemma-4-31b-it:free` через OpenRouter) используется только для пересказа публикаций, разделения фактов/мнений и выбора подходящей картинки из кандидатов.
- **Что перепроверено вручную:**
  - работа `StudioFilter`: официальные домены/аккаунты и репосты отсеиваются (0 утечек по проверке БД), но сторонние разборы патчей остаются с блоком «Что добавил автор»;
  - устойчивость к сбоям: сохранение прошлых карточек при `429` и сетевых обрывах, фоллбэк веб-поиска на `ddgs` при отсутствии SearXNG;
  - прохождение всех 8 автотестов (`pytest -v`), живой прогон с OpenRouter и отображение ленты в браузере (включая настройку исключений и провайдера прямо со страницы).
