# Архитектура RSS Radar

## Цель и границы

RSS Radar — локальное приложение для учебной демонстрации. Оно не является публичным multi-tenant сервисом и не реализует аутентификацию. Профиль — переключаемый набор настроек внутри одной локальной базы: пользователь выбирает его в UI, а API получает `user_id`. Поэтому приложение удобно на одном ноутбуке, но не должно выставляться в интернет без отдельного слоя авторизации.

## Поток данных

```text
HTTP RSS/Atom + /test-feed.xml
        │
        ▼
  parse_feed() ── XML limits, DTD deny, normalisation, dedup key
        │
        ▼
 SQLite sources ─ subscriptions ─ articles
                              │
              cached E5 passage vectors (BLOB)
                              │
        active filters ─ keyword / semantic / hybrid
                              │
                              ▼
                explainable JSON state → single-page UI
```

Сборщик запускается в daemon-потоке при старте и повторяет цикл примерно раз в 30 секунд. Внешние источники обрабатываются параллельно, один сбой записывается в `sources.error` и не отменяет остальные. Кнопка «Обновить» запускает цикл асинхронно. Браузер опрашивает `/api/state?user_id=N` раз в пять секунд.

## SQLite-модель

- `users(id, name)` — локальные профили, имя уникально без учёта регистра.
- `sources(id, url, name, error, checked, is_default)` — глобальный каталог RSS/Atom.
- `subscriptions(user_id, source_id)` — подписки профиля.
- `filters(id, user_id, name, kind, query, keywords, field, mode, threshold, enabled)` — правила профиля. `keywords` используется только для hybrid.
- `articles(source_id, guid, title, description, link, published, embedding_*)` — нормализованные записи. Дедупликация по `(source_id, guid)`.
- `posts` — исходные записи собственного тестового RSS.
- `filter_embeddings(filter_id, vector, model, dimension)` — вектор semantic query.

SQLite работает в WAL-режиме. Векторные BLOB — little-endian `float32`; их размер проверяется по `1024 * 4`, а версия модели хранится рядом. Изменение статьи обнуляет три passage-кэша; изменение фильтра удаляет его query-кэш.

## Движки фильтрации

### Keyword

`engine.keyword_evidence()` нормализует Unicode NFKC, приводит к casefold и заменяет `ё` на `е`. Регулярное выражение с границами `(?<!\w)` и `(?!\w)` ищет целую фразу. Для списка через запятую доступны `any` и `all`. Результат содержит каждый найденный термин, поле и фрагмент исходного текста.

### Semantic

Используется `Xenova/multilingual-e5-large` (ONNX-конверсия весов `intfloat/multilingual-e5-large`), квантованный ONNX-файл и `tokenizer.json`. `engine.E5Encoder`:

1. добавляет `query:` или `passage:`;
2. токенизирует с ограничением 512 токенов;
3. запускает ONNX Runtime на CPU батчами максимум по 8;
4. делает mean pooling с attention mask;
5. L2-нормирует 1024-мерный вектор;
6. считает dot product, равный cosine similarity для нормированных векторов.

Для `field=both` passage — `title + ". " + description`; для отдельных полей кэшируется отдельный текст. Причина содержит запрос, поле, score, threshold, model и model version.

Модель и tokenizer скачиваются лениво. Ревизия и SHA-256 зафиксированы в `engine.py`; повреждённый или подменённый файл отклоняется. Если модель временно недоступна, `semantic_error` возвращается в state, keyword-выдача продолжает работать.

### Hybrid

Форма задаёт две независимые части: `query` — смысловая тема, `keywords` — точные ключи. Результат проходит только при `keyword_evidence AND semantic_score >= threshold`. Поэтому гибрид уменьшает ложные совпадения, но не может повысить recall выше keyword-фильтра с теми же ключами.

## Пороговые параметры

В UI и сервере используются стартовые пороги, полученные экспериментом:

- semantic: `0.78`;
- hybrid: `0.77`.

Эксперимент не маскирует ограничения: 96 статей из шести RSS, две размеченные темы и один разметчик — это пилот. Полная методика, snapshot, метки, перебор и метрики лежат в `experiments/report.md`. Порог следует заново подобрать при изменении модели, источников, поля или тематики.

## Почему не vector DB

При текущем учебном лимите не нужен отдельный сервис. Мы храним векторы в SQLite и сравниваем максимум порядка тысячи последних статей. Это сохраняет атомарность статьи, текста и кэша, упрощает запуск, резервное копирование и тесты. ANN/vector DB оправдана при миллионах документов, top-k поиске, частой индексации и нескольких экземплярах сервиса.

## API-контракт

- `GET /api/users` → `{users: [{id,name}]}`.
- `POST /api/users` с `{name}` создаёт профиль и подписывает его на пять default RSS + `internal:test`.
- `GET /api/state?user_id=N` возвращает профиль, пользователей, фильтры, подписки, доступные источники, статьи, причины, thresholds и сведения о модели.
- `POST /api/filters` / `POST /api/filter/edit` — keyword, semantic или hybrid.
- `POST /api/filter/toggle`, `/api/filter/delete`.
- `POST /api/sources` — подписка и немедленная проверка; `/api/source/delete` — отписка.
- `POST /api/posts` — публикация в тестовый RSS.
- `POST /api/refresh` — запуск фонового refresh.
- `GET /test-feed.xml` — RSS 2.0 без auth.

Все изменяющие запросы принимают `user_id`. Это намеренное отсутствие auth: API доверяет локальному интерфейсу.

## Ограничения загрузчика

Прямой публичный HTTP(S) URL, запрет локальных DNS-адресов и credentials в URL, проверка redirect, лимит 2 МБ, timeout 12 секунд, до 500 записей с источника. XML DTD и entities запрещены. Полный текст веб-страницы по `link` не загружается — используются только RSS title/description.

## Ручная приёмка

1. Создать профиль в шапке.
2. Проверить default sources.
3. Создать keyword и раскрыть причины.
4. Опубликовать подходящую статью в тестовый RSS.
5. Создать semantic/hybrid и показать score/порог/модель.
6. Создать второй профиль и переключиться.
7. Добавить RSS преподавателя, перезапустить процесс, показать сохранённую подписку и новые статьи.
