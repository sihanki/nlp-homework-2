const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (character) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        character
      ],
  );

const icons = {
  layers:
    '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 9h18m-12 0v11"/>',
  sliders: '<path d="M4 7h8m4 0h4M4 17h4m4 0h8M12 4v6M8 14v6"/>',
  rss: '<path d="M4 11a9 9 0 0 1 9 9M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1"/>',
  pen: '<path d="m14 6 4 4M4 20l4-.8L20 7a2.8 2.8 0 0 0-4-4L4.8 15 4 20Z"/>',
  external: '<path d="M13 5h6v6m0-6-9 9m7-1v5H6V7h5"/>',
  chevron: '<path d="m10 6 6 6-6 6"/>',
  "chevron-down": '<path d="m6 9 6 6 6-6"/>',
  arrow: '<path d="M4 12h15m-6-6 6 6-6 6"/>',
  refresh:
    '<path d="M19 11a7 7 0 0 0-12-5L4 9m0-5v5h5m-4 4a7 7 0 0 0 12 5l3-3m0 5v-5h-5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  signal: '<path d="M3 12h4l3-7 4 14 3-7h4"/>',
  target:
    '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/><path d="M12 12 19 5"/>',
  hash: '<path d="m10 4-4 16M18 4l-4 16M5 9h15M3 15h15"/>',
  spark:
    '<path d="M12 2c1 6 4 9 10 10-6 1-9 4-10 10-1-6-4-9-10-10 6-1 9-4 10-10Z"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/>',
  check: '<path d="m5 12 4 4L19 6"/>',
  pause: '<path d="M9 5v14m6-14v14"/>',
  play: '<path d="m8 5 11 7-11 7V5Z"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7m4 3v7m4-7v7"/>',
  globe:
    '<circle cx="12" cy="12" r="9"/><path d="M3 12h18m-9-9c4 4 4 14 0 18-4-4-4-14 0-18Z"/>',
  search: '<circle cx="10.5" cy="10.5" r="5.5"/><path d="m15 15 5 5"/>',
  close: '<path d="m6 6 12 12M6 18 18 6"/>',
  user: '<circle cx="12" cy="8" r="3.5"/><path d="M4.5 20c.8-3.3 3.1-5 7.5-5s6.7 1.7 7.5 5"/>',
};
function icon(name) {
  return `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name] || ""}</svg>`;
}
$$("[data-icon]").forEach((node) => {
  node.innerHTML = icon(node.dataset.icon);
});

const fields = {
  title: "Заголовок",
  description: "Описание",
  both: "Заголовок и описание",
};
const kinds = {
  keyword: "По ключевым словам",
  semantic: "По смыслу",
  hybrid: "Гибридный поиск",
};
const rssURL = `${location.origin}/test-feed.xml`;
const FALLBACK_SOURCES = [
  { id: 1, url: "internal:test", name: "Тестовый канал" },
  { url: "https://ria.ru/export/rss2/archive/index.xml", name: "РИА Новости" },
  { url: "https://tass.ru/rss/v2.xml", name: "ТАСС" },
  { url: "https://www.kommersant.ru/RSS/news.xml", name: "Коммерсантъ" },
  { url: "https://rssexport.rbc.ru/rbcnews/news/30/full.rss", name: "РБК" },
  { url: "https://www.interfax.ru/rss.asp", name: "Интерфакс" },
];
const dateFormatter = new Intl.DateTimeFormat("ru-RU", {
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
});

let state = null;
let userDirectory = [];
let directoryThresholds = {};
let activeUserId = Number(localStorage.getItem("radar.userId")) || null;
let selectedSource = "all";
let selectedFilter = "all";
let editId = null;
let limit = 30;
let revision = 0;
let pendingLoad = false;
let writing = false;
let toastTimer;
let signature = "";
let panelOpen = { filters: true, sources: false, publish: false };
let openArticleIds = new Set();
const drafts = { filter: null, source: null, post: null };
const confirmDialog = $("#confirm-dialog");
const userDialog = $("#user-dialog");

function date(value) {
  const parsed = new Date(value);
  return value && Number.isFinite(parsed.getTime())
    ? dateFormatter.format(parsed)
    : "Дата неизвестна";
}

function number(value, fallback = 0) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function thresholdFor(kind) {
  const configured = state?.thresholds?.[kind] ?? directoryThresholds[kind];
  const parsed = Number(configured);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 0.7;
}

function link(url) {
  try {
    const parsed = new URL(url);
    return ["http:", "https:"].includes(parsed.protocol)
      ? esc(parsed.href)
      : "";
  } catch {
    return "";
  }
}

function notice(message, error = false) {
  const toast = $("#toast");
  toast.innerHTML = `${icon(error ? "info" : "check")}<span>${esc(message)}</span>`;
  toast.dataset.error = String(error);
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(
    () => {
      toast.hidden = true;
    },
    error ? 7000 : 3800,
  );
}

async function api(path, data, requestedUserId = activeUserId) {
  const userless = path === "users";
  let url = `/api/${path}`;
  if (data === undefined && requestedUserId && !userless) {
    url += `?user_id=${encodeURIComponent(requestedUserId)}`;
  }
  const options =
    data === undefined
      ? undefined
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(
            userless ? data : { ...data, user_id: requestedUserId },
          ),
        };
  let response;
  try {
    response = await fetch(url, options);
  } catch (error) {
    throw Error("Нет связи с сервером. Проверьте, что Радар запущен.");
  }
  let payload;
  try {
    payload = await response.json();
  } catch {
    throw Error("Сервер вернул некорректный ответ.");
  }
  if (!response.ok) throw Error(payload.error || "Не удалось выполнить запрос");
  return payload;
}

function updateUsers() {
  const select = $("#user-select");
  const users = Array.isArray(state?.users) ? state.users : userDirectory;
  const optionKey = JSON.stringify(users.map((user) => [user.id, user.name]));
  if (select.dataset.options !== optionKey) {
    select.innerHTML = users.length
      ? users
          .map(
            (user) =>
              `<option value="${Number(user.id)}">${esc(user.name)}</option>`,
          )
          .join("")
      : '<option value="">Нет профилей</option>';
    select.dataset.options = optionKey;
  }
  select.disabled = !users.length;
  if (activeUserId && users.some((user) => Number(user.id) === activeUserId))
    select.value = String(activeUserId);
}

function updateHeader() {
  updateUsers();
  const hasUser = Boolean(state?.user);
  const refresh = $(".header-refresh");
  if (refresh) refresh.disabled = !hasUser || writing;
}

function connection(status) {
  const indicator = $("#live-state");
  if (indicator.dataset.status === status) return;
  indicator.dataset.status = status;
  $("#live-label").textContent =
    {
      ready: "Автообновление",
      busy: "Собираем новости",
      offline: "Нет связи",
      connecting: "Подключение",
    }[status] || status;
}

function normalizeState(next) {
  return {
    ...next,
    user: next.user || null,
    users: Array.isArray(next.users) ? next.users : userDirectory,
    filters: Array.isArray(next.filters) ? next.filters : [],
    sources: Array.isArray(next.sources) ? next.sources : [],
    articles: Array.isArray(next.articles) ? next.articles : [],
    available_sources: Array.isArray(next.available_sources)
      ? next.available_sources
      : next.available_sources,
    thresholds: { ...directoryThresholds, ...(next.thresholds || {}) },
  };
}

function feedSignature() {
  if (!state) return "";
  return JSON.stringify({
    user: state.user?.id || null,
    articles: state.articles.map((article) => [
      article.id,
      article.source_id,
      article.title,
      article.published,
      (article.reasons || []).map((reason) => [
        reason.filter_id,
        reason.kind,
        reason.score,
        reason.threshold,
      ]),
    ]),
    filters: state.filters.map((filter) => [
      filter.id,
      filter.name,
      filter.kind,
      filter.query,
      filter.keywords,
      filter.enabled,
      filter.threshold,
    ]),
    sources: state.sources.map((source) => [
      source.id,
      source.name,
      source.error,
      source.checked,
      source.article_count,
    ]),
    available: availableSources().map((source) => [
      source.id,
      source.url,
      source.name,
    ]),
    scanned: state.scanned,
    semantic_error: state.semantic_error || "",
  });
}

async function load({ force = false, poll = false } = {}) {
  if (poll && (pendingLoad || writing)) return;
  const requestedUserId = activeUserId;
  const seq = ++revision;
  pendingLoad = true;
  try {
    const nextPayload = await api("state", undefined, requestedUserId);
    if (seq !== revision || requestedUserId !== activeUserId) return;
    const nextUsers = Array.isArray(nextPayload.users)
      ? nextPayload.users
      : userDirectory;
    userDirectory = nextUsers;
    if (
      requestedUserId &&
      nextUsers.length &&
      !nextUsers.some((user) => Number(user.id) === requestedUserId)
    ) {
      activeUserId = Number(nextUsers[0].id) || null;
      if (activeUserId) localStorage.setItem("radar.userId", activeUserId);
      resetProfileView();
      state = null;
      signature = "";
      revision++;
      render();
      void load({ force: true });
      return;
    }
    const next = normalizeState(nextPayload);
    if (
      next.user &&
      requestedUserId &&
      Number(next.user.id) !== requestedUserId
    )
      return;
    const profileChanged = next.user?.id !== state?.user?.id;
    state = next;
    connection(state.refreshing ? "busy" : "ready");
    updateHeader();
    const nextSignature = feedSignature();
    if (
      force ||
      profileChanged ||
      nextSignature !== signature ||
      !$("#dashboard")
    )
      render();
    signature = nextSignature;
  } catch (error) {
    if (seq !== revision) return;
    connection("offline");
    if (!poll) notice(error.message, true);
  } finally {
    if (seq === revision) pendingLoad = false;
  }
}

function captureUi() {
  const saved = {
    panels: { ...panelOpen },
    focus: null,
    articleIds: new Set(openArticleIds),
  };
  if (!$("#content")) return saved;
  $$("details[data-panel]", $("#content")).forEach((details) => {
    saved.panels[details.dataset.panel] = details.open;
  });
  $$(".article-details[open]", $("#content")).forEach((details) => {
    const article = details.closest("[data-article]");
    if (article) saved.articleIds.add(article.dataset.article);
  });
  const focused = document.activeElement;
  if (focused && $("#content").contains(focused)) {
    const form = focused.closest("form[data-form]");
    if (form && focused.name) {
      saved.focus = {
        form: form.dataset.form,
        name: focused.name,
        start: focused.selectionStart,
        end: focused.selectionEnd,
      };
    } else if (focused.id) {
      saved.focus = { id: focused.id };
    }
  }
  return saved;
}

function restoreUi(saved) {
  panelOpen = saved.panels;
  openArticleIds = saved.articleIds;
  $$("details[data-panel]", $("#content")).forEach((details) => {
    details.open = Boolean(panelOpen[details.dataset.panel]);
  });
  if (!saved.focus) return;
  let target = null;
  if (saved.focus.form) {
    const form = $(`form[data-form="${saved.focus.form}"]`, $("#content"));
    target = form?.elements.namedItem(saved.focus.name) || null;
  } else if (saved.focus.id) {
    target = $(`#${saved.focus.id}`, $("#content"));
  }
  if (!target || target.disabled) return;
  target.focus({ preventScroll: true });
  if (
    typeof saved.focus.start === "number" &&
    typeof target.setSelectionRange === "function"
  ) {
    try {
      target.setSelectionRange(saved.focus.start, saved.focus.end);
    } catch {
      /* select elements have no selection range */
    }
  }
}

function render({ openPanel = null } = {}) {
  const saved = captureUi();
  if (openPanel) saved.panels[openPanel] = true;
  updateHeader();
  const content = $("#content");
  if (!state) {
    content.innerHTML =
      '<div class="loading"><span class="spinner"></span>Загружаем профиль…</div>';
    return;
  }
  content.innerHTML = state.user ? dashboard() : welcome();
  restoreUi(saved);
  const form = $("#filterform");
  if (form) applyType(form);
}

function resetProfileView() {
  selectedSource = "all";
  selectedFilter = "all";
  editId = null;
  limit = 30;
  signature = "";
  openArticleIds = new Set();
  drafts.filter = null;
  drafts.source = null;
  drafts.post = null;
  panelOpen = { filters: true, sources: false, publish: false };
}

function option(value, name, selected) {
  return `<option value="${esc(value)}"${String(value) === String(selected) ? " selected" : ""}>${esc(name)}</option>`;
}

function metric(glyph, color, label, value, sub) {
  return `<div class="metric"><span class="feature-icon ${color}">${icon(glyph)}</span><div><span class="metric-label">${esc(label)}</span><strong>${esc(value)}</strong><small>${esc(sub)}</small></div></div>`;
}

function empty(title, text, action = "", glyph = "search") {
  return `<div class="empty"><span class="feature-icon purple">${icon(glyph)}</span><h3>${esc(title)}</h3><p>${esc(text)}</p>${action}</div>`;
}

function fieldWhere(field) {
  return field === "title"
    ? "в заголовке"
    : field === "description"
      ? "в описании"
      : "в заголовке и описании";
}

function chip(kind, text) {
  const glyph =
    kind === "keyword" ? "hash" : kind === "hybrid" ? "target" : "spark";
  return `<span class="chip ${esc(kind)}">${icon(glyph)}${esc(text)}</span>`;
}

function evidenceRows(evidence) {
  if (!Array.isArray(evidence)) {
    if (
      evidence &&
      typeof evidence === "object" &&
      (evidence.fragment || evidence.term)
    )
      evidence = [evidence];
    else return "";
  }
  return evidence
    .map(
      (item) =>
        `<div class="match-fragment"><b>«${esc(item.term || "Совпадение")}»</b> ${fieldWhere(item.field)}${item.fragment ? `<blockquote>${esc(item.fragment)}</blockquote>` : ""}</div>`,
    )
    .join("");
}

function score(value) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed.toFixed(4) : "—";
}

function reason(value) {
  const kind = value.kind || "keyword";
  const evidence = evidenceRows(value.evidence);
  if (kind === "semantic") {
    return `<div class="evidence semantic"><div class="evidence-title">${icon("spark")}<strong>${esc(value.filter)}</strong><span>Смысловой фильтр</span></div><p>Запрос: «${esc(value.query)}» · сравнение: ${fieldWhere(value.field)}</p><div class="score">${score(value.score)} <small>≥ ${esc(value.threshold)} порог</small></div><small>Косинусное сходство · ${esc(value.model || "semantic model")} · ${esc(value.model_version || "")}</small></div>`;
  }
  if (kind === "hybrid") {
    const mode =
      value.mode === "all" ? "все ключевые слова" : "любое ключевое слово";
    return `<div class="evidence hybrid"><div class="evidence-title">${icon("target")}<strong>${esc(value.filter)}</strong><span>AND · слово + смысл</span></div><p>Тема: «${esc(value.query)}» · ${esc(mode)} · семантика сравнила ${fieldWhere(value.field)}.</p><div class="score">${score(value.score)} <small>≥ ${esc(value.threshold)} порог</small></div>${evidence}<small>Модель: ${esc(value.model || "semantic model")} · версия: ${esc(value.model_version || "—")}</small></div>`;
  }
  const mode = value.mode === "all" ? "Все слова" : "Любое слово";
  return `<div class="evidence"><div class="evidence-title">${icon("hash")}<strong>${esc(value.filter)}</strong><span>${mode}</span></div><p>Целое слово или фраза, без учёта регистра.</p>${evidence}</div>`;
}

function article(item) {
  const href = link(item.link);
  const reasons = Array.isArray(item.reasons) ? item.reasons : [];
  const isOpen = openArticleIds.has(String(item.id));
  return `<article class="article" data-article="${Number(item.id)}"><div class="article-meta"><span class="source-mark">${icon(item.source_id === 1 ? "rss" : "globe")}</span><b>${esc(item.source)}</b><span class="meta-dot"></span><time datetime="${esc(item.published)}">${date(item.published)}</time></div><h3>${href ? `<a href="${href}" target="_blank" rel="noopener noreferrer">${esc(item.title)} ${icon("external")}</a>` : esc(item.title)}</h3>${item.description ? `<p class="article-excerpt">${esc(String(item.description).slice(0, 360))}${String(item.description).length > 360 ? "…" : ""}</p>` : ""}<div class="tags">${reasons.map((itemReason) => chip(itemReason.kind, itemReason.filter)).join("")}</div><details class="article-details"${isOpen ? " open" : ""}><summary>${icon("info")} Почему в ленте <span>${reasons.length}</span>${icon("chevron-down")}</summary><div class="reasons">${reasons.map(reason).join("")}</div></details></article>`;
}

function welcome() {
  const users = state?.users || userDirectory;
  return `<section class="welcome panel"><span class="eyebrow">РАБОЧЕЕ ПРОСТРАНСТВО</span><h1>Новости по вашим правилам<span>.</span></h1><p>${users.length ? "Выберите профиль в шапке, чтобы открыть его личную ленту." : "Создайте первый профиль — без паролей и ключей. У каждого профиля свои фильтры и подписки."}</p>${users.length ? '<p class="welcome-hint">Профиль можно сменить в любой момент — незаконченные формы другого профиля не переносятся.</p>' : '<button class="button primary" data-action="open-user">' + icon("plus") + " Создать профиль</button>"}</section>`;
}

function dashboard() {
  const articles = state.articles || [];
  const filters = state.filters || [];
  const sources = state.sources || [];
  const activeFilters = filters.filter((filter) => Boolean(filter.enabled));
  if (!sources.some((source) => String(source.id) === String(selectedSource)))
    selectedSource = "all";
  if (
    !activeFilters.some(
      (filter) => String(filter.id) === String(selectedFilter),
    )
  )
    selectedFilter = "all";
  const view = articles.filter(
    (item) =>
      (selectedSource === "all" ||
        String(item.source_id) === String(selectedSource)) &&
      (selectedFilter === "all" ||
        (item.reasons || []).some(
          (itemReason) =>
            String(itemReason.filter_id) === String(selectedFilter),
        )),
  );
  const filterWordCount = activeFilters.filter(
    (filter) => filter.kind === "keyword",
  ).length;
  const semanticCount = activeFilters.filter(
    (filter) => filter.kind === "semantic",
  ).length;
  const hybridCount = activeFilters.filter(
    (filter) => filter.kind === "hybrid",
  ).length;
  let blank;
  if (!activeFilters.length)
    blank = empty(
      "Задайте первое правило",
      "Лента показывает только статьи, совпавшие с включённым фильтром.",
      '<button class="button primary" data-action="open-filters">Создать фильтр</button>',
      "sliders",
    );
  else if (!sources.length)
    blank = empty(
      "Подключите источник",
      "Лента пуста, пока вы не подпишетесь хотя бы на один канал.",
      '<button class="button primary" data-action="open-sources">Добавить источник</button>',
      "rss",
    );
  else if (!view.length)
    blank = empty(
      "Нет записей в этом срезе",
      selectedSource !== "all" || selectedFilter !== "all"
        ? "Измените источник или фильтр над списком."
        : "Измените правила или опубликуйте подходящую статью в тестовом RSS.",
      '<button class="button" data-action="reset-view">Сбросить выбор</button>',
      "search",
    );
  return `<div id="dashboard"><section class="page-intro"><div><span class="eyebrow">ПЕРСОНАЛЬНЫЙ RSS-МОНИТОРИНГ</span><h1>Моя лента<span>.</span></h1><p>Новости из ваших источников — только те, что совпали с активными правилами.</p></div><div class="intro-aside"><span class="profile-badge">${icon("user")} ${esc(state.user.name)}</span><small>${number(state.scanned)} проверенных статей</small></div></section>${state.semantic_error ? `<div class="state-warning" role="status">${icon("info")}<div><strong>Семантический поиск временно недоступен</strong><p>${esc(state.semantic_error)} Выдача по ключевым словам продолжает работать.</p></div></div>` : ""}<section class="metrics" aria-label="Сводка ленты">${metric("signal", "purple", "Совпадения", articles.length, `из ${number(state.scanned)} проверенных статей`)}${metric("sliders", "green", "Активные фильтры", activeFilters.length, `${filterWordCount} слов · ${semanticCount} смысл · ${hybridCount} гибрид`)}${metric("rss", "amber", "Мои источники", sources.length, sources.some((source) => source.error) ? "Есть ошибки загрузки" : "RSS и Atom")}</section><section class="feed-toolbar"><div><span class="eyebrow">ВЫДАЧА ПО ПРАВИЛАМ</span><h2>Последние новости</h2></div><div class="stream-controls"><label class="select-shell">${icon("rss")}<select id="source-choice" aria-label="Ограничить по источнику">${option("all", "Все источники", selectedSource)}${sources.map((source) => option(source.id, source.name, selectedSource)).join("")}</select>${icon("chevron-down")}</label><label class="select-shell">${icon("sliders")}<select id="filter-choice" aria-label="Ограничить по фильтру">${option("all", "Все фильтры", selectedFilter)}${activeFilters.map((filter) => option(filter.id, filter.name, selectedFilter)).join("")}</select>${icon("chevron-down")}</label><span class="result-count" aria-live="polite">${view.length} в подборке</span></div></section><div class="dashboard-grid"><section class="stream"><div class="article-list">${view.length ? view.slice(0, limit).map(article).join("") : blank}</div>${view.length > limit ? '<button class="button load-more" type="button" data-action="more">Показать ещё</button>' : ""}</section><aside class="control-stack" aria-label="Настройки ленты">${filtersPanel()}${sourcesPanel()}${publishPanel()}</aside></div></div>`;
}

function panelOpenAttribute(name) {
  return panelOpen[name] ? " open" : "";
}

function sectionSummary(glyph, title, count, note) {
  return `<summary><span class="summary-icon">${icon(glyph)}</span><span class="summary-copy"><strong>${title}</strong><small>${esc(note)}</small></span><span class="number-badge">${esc(count)}</span><span class="summary-chevron">${icon("chevron-down")}</span></summary>`;
}

function filterValues(editing) {
  const source = editing
    ? {
        ...editing,
        keywords:
          editing.keywords || (editing.kind === "hybrid" ? editing.query : ""),
      }
    : {
        name: "",
        kind: "keyword",
        query: "",
        keywords: "",
        field: "both",
        mode: "any",
        threshold: thresholdFor("semantic"),
      };
  return { ...source, ...(drafts.filter || {}) };
}

function filtersPanel() {
  const editing = state.filters.find(
    (filter) => Number(filter.id) === Number(editId),
  );
  const values = filterValues(editing);
  const threshold =
    values.threshold ??
    thresholdFor(values.kind === "hybrid" ? "hybrid" : "semantic");
  return `<details class="control-panel panel" data-panel="filters"${panelOpenAttribute("filters")}>${sectionSummary("sliders", "Фильтры", state.filters.length, editing ? "Редактирование правила" : "Ключевые слова · смысл · гибрид")}<div class="panel-body"><form id="filterform" class="editor-form" data-form="filter"><fieldset class="engine-select"><legend>Движок поиска</legend><label class="engine-option"><input type="radio" name="kind" value="keyword"${values.kind === "keyword" ? " checked" : ""}><span>${icon("hash")}<b>Ключевые слова</b><small>Слова и фразы</small></span></label><label class="engine-option"><input type="radio" name="kind" value="semantic"${values.kind === "semantic" ? " checked" : ""}><span>${icon("spark")}<b>Семантика</b><small>Giga-Embeddings</small></span></label><label class="engine-option"><input type="radio" name="kind" value="hybrid"${values.kind === "hybrid" ? " checked" : ""}><span>${icon("target")}<b>Гибрид</b><small>AND: слово + смысл</small></span></label></fieldset><label>Название<input name="name" required maxlength="80" value="${esc(values.name)}" placeholder="Например, Наука и ИИ"></label><label><span data-query-label>Слова и фразы через запятую</span><textarea name="query" required maxlength="500" rows="2" placeholder="Например, нейросеть, машинное обучение">${esc(values.query)}</textarea></label><label data-keywords-row hidden><span>Ключевые слова через запятую</span><textarea name="keywords" maxlength="500" rows="2" placeholder="Например, нейросеть, ИИ">${esc(values.keywords)}</textarea></label><div class="hybrid-policy" data-hybrid-policy hidden>${icon("check")} <span><b>Политика AND</b><small>Статья попадёт в выдачу только при совпадении ключевых слов и семантической близости.</small></span></div><div class="form-row"><label>Где искать<select name="field">${Object.entries(
    fields,
  )
    .map(([id, name]) => option(id, name, values.field))
    .join(
      "",
    )}</select></label><label data-mode-row>Слова<select name="mode">${option("any", "Любое слово (ИЛИ)", values.mode)}${option("all", "Все слова (И)", values.mode)}</select></label><label data-threshold-row>Порог сходства<input name="threshold" type="number" min="0.1" max="1" step="any" value="${esc(threshold)}" required></label></div><p class="form-note" data-engine-note></p><p class="inline-error" data-form-error hidden></p><div class="editor-actions"><button class="button primary">${icon(editing ? "check" : "plus")} ${editing ? "Сохранить изменения" : "Добавить фильтр"}</button>${editing ? '<button type="button" class="button" data-action="cancel-edit">Отменить</button>' : ""}</div></form><div class="subsection-heading"><h3>Мои правила</h3><span class="number-badge">${state.filters.length}</span></div><div class="item-list">${state.filters.map(filterCard).join("") || empty("Пока нет фильтров", "Создайте первое правило.", "", "sliders")}</div></div></details>`;
}

function filterCard(filter) {
  const keywordLine =
    filter.kind === "hybrid"
      ? `Тема: ${filter.query || "—"} · Слова: ${filter.keywords || "—"}`
      : filter.query;
  const mode =
    filter.kind === "keyword" || filter.kind === "hybrid"
      ? filter.mode === "all"
        ? "все слова"
        : "любое слово"
      : `порог ${esc(filter.threshold ?? thresholdFor(filter.kind))}`;
  const glyph =
    filter.kind === "keyword"
      ? "hash"
      : filter.kind === "hybrid"
        ? "target"
        : "spark";
  return `<article class="item-card filter-card${filter.enabled ? "" : " inactive"}"><div class="card-head"><span class="feature-icon ${filter.kind === "keyword" ? "green" : "purple"}">${icon(glyph)}</span><div><h3>${esc(filter.name)}</h3><small>${esc(kinds[filter.kind] || filter.kind)}</small></div><span class="item-status ${filter.enabled ? "on" : "off"}"><span></span>${filter.enabled ? "Включён" : "Пауза"}</span></div><p class="rule-query">${esc(keywordLine)}</p><p class="form-note">${esc(fields[filter.field] || fields.both)} · ${mode}</p><div class="card-actions"><button class="button compact" data-action="edit" data-id="${Number(filter.id)}">${icon("pen")} Изменить</button><button class="button compact" data-action="toggle" data-id="${Number(filter.id)}">${icon(filter.enabled ? "pause" : "play")} ${filter.enabled ? "Пауза" : "Включить"}</button><button class="button compact icon-only danger" aria-label="Удалить фильтр ${esc(filter.name)}" data-action="delete-filter" data-id="${Number(filter.id)}">${icon("trash")}</button></div></article>`;
}

function applyType(form) {
  if (!form) return;
  const kind = form.elements.kind.value;
  const isKeyword = kind === "keyword";
  const isHybrid = kind === "hybrid";
  const isSemantic = kind === "semantic";
  const queryLabel = $("[data-query-label]", form);
  const keywordsRow = $("[data-keywords-row]", form);
  const modeRow = $("[data-mode-row]", form);
  const thresholdRow = $("[data-threshold-row]", form);
  const hybridPolicy = $("[data-hybrid-policy]", form);
  const note = $("[data-engine-note]", form);
  queryLabel.textContent = isKeyword
    ? "Ключевые слова и фразы через запятую"
    : isHybrid
      ? "Смысловой запрос / тема"
      : "Смысловой запрос / тема";
  form.elements.query.placeholder = isKeyword
    ? "Например, нейросеть, машинное обучение"
    : isHybrid
      ? "Например, влияние ИИ на медицину"
      : "Например, космос и исследования";
  keywordsRow.hidden = !isHybrid;
  form.elements.keywords.disabled = !isHybrid;
  form.elements.keywords.required = isHybrid;
  modeRow.hidden = isSemantic;
  form.elements.mode.disabled = isSemantic;
  thresholdRow.hidden = isKeyword;
  form.elements.threshold.disabled = isKeyword;
  hybridPolicy.hidden = !isHybrid;
  note.textContent = isKeyword
    ? "Проверяются целые слова и фразы без учёта регистра и различия ё/е."
    : isHybrid
      ? "Тема сравнивается с текстом статьи, а keywords проверяются точно. Оба условия обязательны."
      : "Сравнение выполняет Giga-Embeddings-instruct-480M. Балл — сходство, а не вероятность.";
}

function sourceError(source) {
  const errors = state?.source_errors || {};
  return source.error || errors[source.id] || errors[source.url] || "";
}

function sourceAddress(source) {
  return source.url === "internal:test" ? rssURL : source.url;
}

function sourceCard(source) {
  const builtIn = source.url === "internal:test";
  const error = sourceError(source);
  const address = sourceAddress(source);
  const href = link(address);
  const status = error ? "problem" : source.checked ? "on" : "off";
  const statusText = error
    ? "Ошибка"
    : source.checked
      ? "Доступен"
      : "Ожидает проверки";
  return `<article class="item-card source-card"><div class="card-head"><span class="feature-icon ${builtIn ? "purple" : "amber"}">${icon("rss")}</span><div><h3>${esc(source.name)}</h3><small>${builtIn ? "Встроенный тестовый RSS" : source.is_default ? "Источник по умолчанию" : "Внешняя лента"}</small></div><span class="item-status ${status}"><span></span>${statusText}</span></div>${href ? `<a class="source-url" href="${href}" target="_blank" rel="noopener noreferrer">${esc(address)} ${icon("external")}</a>` : `<span class="source-url">${esc(address)}</span>`}<p class="form-note">${source.checked ? `${error ? "Последняя попытка" : "Проверен"}: ${date(source.checked)} · ` : ""}${number(source.article_count)} записей собрано</p>${error ? `<p class="source-error">${esc(error)}</p>` : ""}<div class="card-actions"><button class="button compact danger" data-action="unsubscribe" data-id="${Number(source.id)}">Отписаться</button></div></article>`;
}

function availableSources() {
  if (!state) return [];
  if (Array.isArray(state.available_sources)) return state.available_sources;
  const subscribed = new Set(state.sources.map((source) => source.url));
  return FALLBACK_SOURCES.filter((source) => !subscribed.has(source.url));
}

function availableSourceCard(source) {
  const address = sourceAddress(source);
  return `<article class="available-source"><div><strong>${esc(source.name)}</strong><small>${esc(address)}</small></div><button class="button compact" data-action="subscribe-source" data-url="${esc(source.url)}" data-name="${esc(source.name)}">${icon("plus")} Подписать</button></article>`;
}

function sourcesPanel() {
  const available = availableSources();
  return `<details class="control-panel panel" data-panel="sources"${panelOpenAttribute("sources")}>${sectionSummary("rss", "Источники", state.sources.length, available.length ? `${available.length} доступно для подписки` : "Ваши RSS-подписки")}<div class="panel-body"><form class="editor-form compact-form" data-form="source"><label>Адрес RSS или Atom<input name="url" type="url" placeholder="https://example.ru/feed.xml" maxlength="2000" required value="${esc(drafts.source?.url || "")}"></label><label>Название <small>необязательно</small><input name="name" placeholder="Например, Канал преподавателя" maxlength="100" value="${esc(drafts.source?.name || "")}"></label><p class="form-note">После сохранения источник проверяется сразу. Ошибка одной ленты не блокирует остальные.</p><p class="inline-error" data-form-error hidden></p><div class="editor-actions"><button class="button primary">${icon("plus")} Подписаться</button></div></form><div class="subsection-heading"><h3>Мои подписки</h3><span class="number-badge">${state.sources.length}</span></div><div class="item-list">${state.sources.map(sourceCard).join("") || empty("Нет подписок", "Добавьте RSS-адрес.", "", "rss")}</div>${available.length ? `<div class="subsection-heading available-heading"><h3>Можно подключить снова</h3><span class="number-badge">${available.length}</span></div><div class="available-list">${available.map(availableSourceCard).join("")}</div>` : ""}</div></details>`;
}

function publishPanel() {
  const subscribed = state.sources.some(
    (source) => source.url === "internal:test",
  );
  return `<details class="control-panel panel" data-panel="publish"${panelOpenAttribute("publish")}>${sectionSummary("pen", "Публикация", state.posts_count ?? "RSS", subscribed ? "Тестовый канал подключён" : "Подключите тестовый канал ниже")}<div class="panel-body"><form class="editor-form compact-form" data-form="post"><label>Заголовок<input name="title" placeholder="Например, Нейросеть ускорила анализ данных" maxlength="250" required value="${esc(drafts.post?.title || "")}"></label><label>Текст статьи<textarea name="description" placeholder="Что произошло и почему это важно?" rows="5" maxlength="20000" required>${esc(drafts.post?.description || "")}</textarea></label><p class="form-note">Публикация проходит через XML, тот же парсер и общий сборщик, что и внешние источники.</p><p class="inline-error" data-form-error hidden></p><div class="editor-actions"><button class="button primary">${icon("rss")} Опубликовать в RSS</button><a class="button compact" href="/test-feed.xml" target="_blank" rel="noopener">Открыть XML</a></div></form>${!subscribed ? `<div class="callout">${icon("info")}<span>Сначала подключите <button class="text-button" data-action="open-sources">тестовый канал</button> в панели источников.</span></div>` : ""}<a class="source-url" href="${esc(rssURL)}" target="_blank" rel="noopener">${esc(rssURL)} ${icon("external")}</a></div></details>`;
}

function recordDraft(form) {
  if (!form?.dataset.form) return;
  const values = Object.fromEntries(new FormData(form));
  drafts[form.dataset.form] = values;
}

function showConfirm({ title, description, glyph, action, callback }) {
  $("#confirm-icon").innerHTML = icon(glyph);
  $("#confirm-title").textContent = title;
  $("#confirm-description").textContent = description;
  $("#confirm-error").hidden = true;
  const button = $("#confirm-action");
  button.textContent = action;
  button.onclick = async () => {
    button.disabled = true;
    $("#confirm-cancel").disabled = true;
    try {
      await callback();
      confirmDialog.close();
    } catch (error) {
      $("#confirm-error").textContent = error.message;
      $("#confirm-error").hidden = false;
    } finally {
      button.disabled = false;
      $("#confirm-cancel").disabled = false;
    }
  };
  confirmDialog.showModal();
}

async function mutate(path, data, message, done) {
  if (writing) return null;
  const requestUserId = activeUserId;
  if (!requestUserId) throw Error("Сначала выберите профиль");
  writing = true;
  updateHeader();
  try {
    const result = await api(path, data, requestUserId);
    if (result && result.ok === false)
      throw Error(result.error || "Операция не выполнена");
    if (requestUserId !== activeUserId) return result;
    if (done) done(result);
    const finalMessage =
      typeof message === "function" ? message(result) : message;
    if (finalMessage) notice(finalMessage);
    await load({ force: true });
    return result;
  } finally {
    writing = false;
    updateHeader();
  }
}

function openUser() {
  $("#user-form").reset();
  $("[data-form-error]", $("#user-form")).hidden = true;
  userDialog.showModal();
  $('#user-form [name="name"]').focus();
}

function selectProfile(value) {
  const nextId = Number(value) || null;
  if (!nextId || nextId === activeUserId) return;
  activeUserId = nextId;
  localStorage.setItem("radar.userId", activeUserId);
  revision++;
  resetProfileView();
  state = null;
  connection("connecting");
  render();
  void load({ force: true });
}

function copyText(text) {
  if (navigator.clipboard?.writeText)
    return navigator.clipboard.writeText(text);
  const input = document.createElement("textarea");
  input.value = text;
  input.style.position = "fixed";
  input.style.opacity = "0";
  document.body.append(input);
  input.select();
  document.execCommand("copy");
  input.remove();
  return Promise.resolve();
}

async function handleAction(button) {
  const action = button.dataset.action;
  if (action === "close-user") {
    userDialog.close();
    return;
  }
  if (action === "open-user") {
    openUser();
    return;
  }
  if (action === "open-filters") {
    render({ openPanel: "filters" });
    return;
  }
  if (action === "open-sources") {
    render({ openPanel: "sources" });
    return;
  }
  if (action === "reset-view") {
    selectedSource = "all";
    selectedFilter = "all";
    limit = 30;
    render();
    return;
  }
  if (action === "more") {
    limit += 30;
    render();
    return;
  }
  if (action === "copy-rss") {
    await copyText(rssURL);
    notice("Адрес скопирован");
    return;
  }
  if (action === "preset-ai" || action === "preset-space") {
    const form = $("#filterform");
    if (!form) return;
    const space = action === "preset-space";
    form.elements.kind.value = space ? "semantic" : "keyword";
    if (!form.elements.name.value.trim())
      form.elements.name.value = space ? "Космос" : "Нейросети";
    form.elements.query.value = space ? "космос" : "нейросеть";
    applyType(form);
    recordDraft(form);
    form.elements.query.focus();
    return;
  }
  if (writing) return;
  const id = Number(button.dataset.id);
  if (action === "refresh") {
    button.disabled = true;
    try {
      await mutate("refresh", {}, "Сбор источников запущен");
    } catch (error) {
      notice(error.message, true);
    } finally {
      if (button.isConnected) button.disabled = false;
    }
    return;
  }
  if (action === "edit" || action === "cancel-edit") {
    editId = action === "edit" ? id : null;
    drafts.filter = null;
    render({ openPanel: "filters" });
    if (action === "edit")
      requestAnimationFrame(() => $('#filterform [name="name"]')?.focus());
    return;
  }
  if (action === "toggle") {
    button.disabled = true;
    try {
      await mutate("filter/toggle", { id }, "Состояние фильтра изменено");
    } catch (error) {
      notice(error.message, true);
    } finally {
      if (button.isConnected) button.disabled = false;
    }
    return;
  }
  if (action === "subscribe-source") {
    button.disabled = true;
    try {
      await mutate(
        "sources",
        { url: button.dataset.url, name: button.dataset.name },
        (result) =>
          result?.loaded === false
            ? "Подписка сохранена, но источник пока не загрузился"
            : "Источник подключён",
      );
    } catch (error) {
      notice(error.message, true);
    } finally {
      if (button.isConnected) button.disabled = false;
    }
    return;
  }
  if (action === "delete-filter" || action === "unsubscribe") {
    const isFilter = action === "delete-filter";
    const item = (isFilter ? state.filters : state.sources).find(
      (row) => Number(row.id) === id,
    );
    if (!item) return;
    showConfirm({
      title: isFilter ? "Удалить фильтр?" : "Отписаться от источника?",
      description: isFilter
        ? `Фильтр «${item.name}» больше не будет применяться.`
        : `Новости из «${item.name}» исчезнут из этого профиля.`,
      glyph: isFilter ? "trash" : "rss",
      action: isFilter ? "Удалить" : "Отписаться",
      callback: () =>
        mutate(
          isFilter ? "filter/delete" : "source/delete",
          { id },
          isFilter ? "Фильтр удалён" : "Подписка удалена",
          () => {
            if (isFilter && editId === id) {
              editId = null;
              drafts.filter = null;
            }
          },
        ),
    });
  }
}

async function submitForm(form, handler) {
  if (writing) return;
  const button = $('button:not([type="button"])', form);
  const errorBox = $("[data-form-error]", form);
  if (button) button.disabled = true;
  if (errorBox) errorBox.hidden = true;
  try {
    await handler(Object.fromEntries(new FormData(form)));
  } catch (error) {
    if (errorBox) {
      errorBox.textContent = error.message;
      errorBox.hidden = false;
    } else notice(error.message, true);
  } finally {
    if (button) button.disabled = false;
  }
}

$("#add-user").onclick = openUser;
$("#user-select").onchange = (event) =>
  selectProfile(event.currentTarget.value);
$("#confirm-cancel").onclick = () => confirmDialog.close();

$("#content").addEventListener("input", (event) => {
  const form = event.target.closest("form[data-form]");
  if (form) {
    if (event.target.name === "kind") {
      const kind = form.elements.kind.value;
      if (kind !== "keyword")
        form.elements.threshold.value = thresholdFor(kind);
      applyType(form);
    }
    recordDraft(form);
  }
});

$("#content").addEventListener("change", (event) => {
  if (event.target.id === "source-choice") {
    selectedSource = event.target.value;
    limit = 30;
    render();
    return;
  }
  if (event.target.id === "filter-choice") {
    selectedFilter = event.target.value;
    limit = 30;
    render();
    return;
  }
  const form = event.target.closest("form[data-form]");
  if (form) recordDraft(form);
});

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-action]");
  if (!button) return;
  event.preventDefault();
  void handleAction(button);
});

document.addEventListener("submit", (event) => {
  const form = event.target;
  if (form.id === "user-form") {
    event.preventDefault();
    void submitForm(form, async (data) => {
      const result = await api("users", data, null);
      if (!result.user?.id) throw Error("Сервер не вернул созданный профиль");
      activeUserId = Number(result.user.id);
      localStorage.setItem("radar.userId", activeUserId);
      userDirectory = [
        ...userDirectory.filter((user) => Number(user.id) !== activeUserId),
        result.user,
      ];
      directoryThresholds = result.thresholds || directoryThresholds;
      userDialog.close();
      resetProfileView();
      state = null;
      revision++;
      render();
      await load({ force: true });
      notice("Профиль создан");
    });
    return;
  }
  if (!form.matches("form[data-form]")) return;
  event.preventDefault();
  void submitForm(form, async (data) => {
    if (form.dataset.form === "filter") {
      const kind = data.kind;
      const values = {
        ...data,
        threshold: Number(
          data.threshold ||
            thresholdFor(kind === "hybrid" ? "hybrid" : "semantic"),
        ),
        ...(editId ? { id: editId } : {}),
      };
      if (kind !== "hybrid") delete values.keywords;
      await mutate(
        editId ? "filter/edit" : "filters",
        values,
        editId ? "Фильтр обновлён" : "Фильтр добавлен",
        () => {
          editId = null;
          drafts.filter = null;
        },
      );
      return;
    }
    if (form.dataset.form === "source") {
      await mutate(
        "sources",
        data,
        (result) =>
          result?.loaded === false
            ? "Подписка сохранена, но источник пока не загрузился"
            : "Источник подключён",
        () => {
          drafts.source = null;
          form.reset();
        },
      );
      return;
    }
    await mutate("posts", data, "Статья опубликована в тестовом RSS", () => {
      drafts.post = null;
      form.reset();
    });
  });
});

async function boot() {
  try {
    const directory = await api("users", undefined, null);
    userDirectory = Array.isArray(directory)
      ? directory
      : directory.users || [];
    directoryThresholds = directory.thresholds || {};
    if (
      activeUserId &&
      !userDirectory.some((user) => Number(user.id) === activeUserId)
    )
      activeUserId = null;
    if (!activeUserId && userDirectory.length) {
      activeUserId = Number(userDirectory[0].id);
      localStorage.setItem("radar.userId", activeUserId);
    }
    updateHeader();
    await load({ force: true });
  } catch (error) {
    connection("offline");
    notice(error.message, true);
    $("#content").innerHTML =
      `<section class="welcome panel"><span class="feature-icon purple">${icon("info")}</span><h1>Не удалось подключиться</h1><p>${esc(error.message)}</p><button class="button primary" data-action="retry">Повторить</button></section>`;
  }
}

document.addEventListener("click", (event) => {
  if (event.target.closest('[data-action="retry"]')) {
    event.preventDefault();
    void boot();
  }
});

setInterval(() => {
  if (!document.hidden) void load({ poll: true });
}, 5000);

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) void load({ poll: true });
});

void boot();
