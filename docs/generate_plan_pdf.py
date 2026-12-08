from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    HRFlowable,
    KeepTogether,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "План защиты.pdf"
FONT_DIR = Path("/System/Library/Fonts/Supplemental")
pdfmetrics.registerFont(TTFont("Arial", str(FONT_DIR / "Arial.ttf")))
pdfmetrics.registerFont(TTFont("Arial-Bold", str(FONT_DIR / "Arial Bold.ttf")))
pdfmetrics.registerFont(TTFont("Arial-Italic", str(FONT_DIR / "Arial Italic.ttf")))
pdfmetrics.registerFontFamily("Arial", normal="Arial", bold="Arial-Bold", italic="Arial-Italic")

NAVY = colors.HexColor("#17233C")
INK = colors.HexColor("#223047")
MUTED = colors.HexColor("#667085")
TEAL = colors.HexColor("#00A6A6")
TEAL_DARK = colors.HexColor("#007D7D")
PALE = colors.HexColor("#EEF8F7")
BLUE_PALE = colors.HexColor("#EFF4FB")
GOLD = colors.HexColor("#E3A72F")
RED = colors.HexColor("#B54747")
LINE = colors.HexColor("#D8E0EA")
WHITE = colors.white

styles = getSampleStyleSheet()
styles.add(ParagraphStyle(
    name="CoverKicker", fontName="Arial-Bold", fontSize=9, leading=12,
    textColor=TEAL, tracking=1.1, spaceAfter=12,
))
styles.add(ParagraphStyle(
    name="CoverTitle", fontName="Arial-Bold", fontSize=31, leading=35,
    textColor=NAVY, spaceAfter=12,
))
styles.add(ParagraphStyle(
    name="CoverSub", fontName="Arial", fontSize=14, leading=19,
    textColor=INK, spaceAfter=18,
))
styles.add(ParagraphStyle(
    name="H1x", fontName="Arial-Bold", fontSize=21, leading=25,
    textColor=NAVY, spaceBefore=0, spaceAfter=9,
))
styles.add(ParagraphStyle(
    name="H2x", fontName="Arial-Bold", fontSize=13.2, leading=16,
    textColor=TEAL_DARK, spaceBefore=8, spaceAfter=5,
))
styles.add(ParagraphStyle(
    name="Bodyx", fontName="Arial", fontSize=9.35, leading=13.1,
    textColor=INK, spaceAfter=5,
))
styles.add(ParagraphStyle(
    name="Smallx", fontName="Arial", fontSize=8.1, leading=10.5,
    textColor=MUTED, spaceAfter=3,
))
styles.add(ParagraphStyle(
    name="Tinyx", fontName="Arial", fontSize=7.1, leading=8.8,
    textColor=MUTED,
))
styles.add(ParagraphStyle(
    name="TableHead", fontName="Arial-Bold", fontSize=8.1, leading=10,
    textColor=WHITE,
))
styles.add(ParagraphStyle(
    name="TableCell", fontName="Arial", fontSize=8.15, leading=10.6,
    textColor=INK,
))
styles.add(ParagraphStyle(
    name="TableCellBold", fontName="Arial-Bold", fontSize=8.15, leading=10.6,
    textColor=NAVY,
))
styles.add(ParagraphStyle(
    name="Quote", fontName="Arial-Italic", fontSize=10.2, leading=14.2,
    textColor=NAVY, leftIndent=9, rightIndent=7, spaceAfter=4,
))
styles.add(ParagraphStyle(
    name="CalloutTitle", fontName="Arial-Bold", fontSize=9.1, leading=11,
    textColor=TEAL_DARK, spaceAfter=3,
))
styles.add(ParagraphStyle(
    name="Codex", fontName="Courier", fontSize=7.6, leading=10,
    textColor=NAVY, backColor=BLUE_PALE, leftIndent=6, rightIndent=6,
    borderPadding=5,
))


def P(text, style="Bodyx"):
    return Paragraph(text, styles[style])


def bullets(items, style="Bodyx", bullet_color=TEAL_DARK):
    out = []
    for item in items:
        out.append(P(f'<font color="{bullet_color.hexval()}">•</font>&nbsp;&nbsp;{item}', style))
    return out


def numbered(items, style="Bodyx"):
    out = []
    for i, item in enumerate(items, 1):
        out.append(P(f'<font color="{TEAL_DARK.hexval()}"><b>{i:02d}</b></font>&nbsp;&nbsp;{item}', style))
    return out


def callout(title, body, bg=PALE, accent=TEAL):
    content = [P(title, "CalloutTitle"), P(body, "Bodyx")]
    t = Table([[content]], colWidths=[174 * mm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), bg),
        ("BOX", (0, 0), (-1, -1), 0.6, LINE),
        ("LINEBEFORE", (0, 0), (0, -1), 3.2, accent),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return t


def table(data, widths, header=True, row_bgs=None, font_size=None):
    cooked = []
    for r, row in enumerate(data):
        cooked.append([x if hasattr(x, "wrap") else P(str(x), "TableHead" if header and r == 0 else "TableCell") for x in row])
    t = Table(cooked, colWidths=widths, repeatRows=1 if header else 0, hAlign="LEFT")
    commands = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.35, LINE),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]
    if header:
        commands += [("BACKGROUND", (0, 0), (-1, 0), NAVY), ("TEXTCOLOR", (0, 0), (-1, 0), WHITE)]
        start = 1
    else:
        start = 0
    for r in range(start, len(cooked)):
        bg = row_bgs[r - start] if row_bgs and r - start < len(row_bgs) else (WHITE if (r - start) % 2 == 0 else colors.HexColor("#F7F9FC"))
        commands.append(("BACKGROUND", (0, r), (-1, r), bg))
    t.setStyle(TableStyle(commands))
    return t


def section_title(kicker, title, lead=None):
    flow = [P(kicker.upper(), "CoverKicker"), P(title, "H1x")]
    if lead:
        flow.append(P(lead, "Bodyx"))
    flow.append(Spacer(1, 2))
    return flow


def page_decor(canvas, doc):
    canvas.saveState()
    w, h = A4
    canvas.setFillColor(NAVY)
    canvas.rect(0, h - 9 * mm, w, 9 * mm, fill=1, stroke=0)
    canvas.setFillColor(TEAL)
    canvas.rect(0, h - 9 * mm, 43 * mm, 9 * mm, fill=1, stroke=0)
    canvas.setFont("Arial-Bold", 7.3)
    canvas.setFillColor(WHITE)
    canvas.drawString(18 * mm, h - 5.9 * mm, "RSS RADAR")
    canvas.setFont("Arial", 7.3)
    canvas.setFillColor(colors.HexColor("#AFC0D8"))
    canvas.drawRightString(w - 18 * mm, h - 5.9 * mm, "ПЛАН ЗАЩИТЫ · 7–9 МИНУТ")
    canvas.setStrokeColor(LINE)
    canvas.setLineWidth(0.5)
    canvas.line(18 * mm, 14 * mm, w - 18 * mm, 14 * mm)
    canvas.setFont("Arial", 7.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(18 * mm, 8.5 * mm, "Локальная учебная демонстрация · перед показом проверьте фактический статус сборки")
    canvas.drawRightString(w - 18 * mm, 8.5 * mm, f"{doc.page}")
    canvas.restoreState()


class PlanDocTemplate(BaseDocTemplate):
    def __init__(self, filename, **kwargs):
        super().__init__(filename, **kwargs)
        frame = Frame(18 * mm, 20 * mm, 174 * mm, 250 * mm, id="normal", leftPadding=0, rightPadding=0, topPadding=5 * mm, bottomPadding=0)
        self.addPageTemplates([PageTemplate(id="main", frames=[frame], onPage=page_decor)])


story = []

# 1. Cover
story += [Spacer(1, 18 * mm), P("ЗАЩИТА ПРОЕКТА", "CoverKicker"), P("RSS Radar", "CoverTitle"), P("План демонстрации и речи", "CoverSub")]
story.append(HRFlowable(width="100%", thickness=2.2, color=TEAL, spaceBefore=2, spaceAfter=14))
story.append(P("Цель защиты", "H2x"))
story.append(P("За 8 минут показать полный путь: профиль → подписка на встроенный RSS → точный фильтр → семантический фильтр → раздел «Почему в ленте» → сохранение после перезапуска.", "Bodyx"))
story.append(Spacer(1, 4))
story.append(callout("Главный тезис", "RSS Radar не просто собирает новости: он оставляет пользователю личные правила, показывает причину в разделе «Почему в ленте» и прогоняет публикацию через тот же RSS-путь, что и внешний источник."))
story.append(Spacer(1, 12))
story.append(P("Перед стартом", "H2x"))
story += bullets([
    "Открыта одностраничная лента; в sticky-header видны профиль, переключение и кнопка добавления.",
    "Паролей и ключей нет. Новый профиль получает собственные фильтры и подписки.",
    "Подготовлены две публикации: слово «нейросеть» и заголовок «Ракета вывела спутник на орбиту».",
    "Внешний RSS/Atom не выдается за гарантию: показываем его только после проверки доступности; иначе используем встроенный канал как резерв.",
    "Любая репетиция — только с отдельной SQLite-базой через переменную RADAR_DB; рабочую базу не создаём и не перезаписываем.",
], "Bodyx")
story.append(Spacer(1, 10))
story.append(callout("Формат", "Основная демонстрация — 8:00. Допуск по времени — 7–9 минут. Вопросы — отдельный блок после финальной реплики; если вопросы включают в лимит, оставьте на них 0:45, сократив резерв.", bg=BLUE_PALE, accent=GOLD))
story.append(PageBreak())

# 2. Timing and roles
story += section_title("01 · Ритм защиты", "Тайминг на 8 минут", "Не ускоряем ключевые доказательства: результат фильтра, прохождение публикации через RSS, проверку внешней ссылки и сохранение после Ctrl+C.")
story.append(table([
    ["Время", "Что показываем", "Контрольная реплика"],
    ["0:00–0:35", "Название, задача и маршрут данных", "«Покажу не экран, а сквозной путь новости до личной ленты»."],
    ["0:35–1:15", "Профиль и одностраничный UI", "«В шапке можно быстро сменить профиль или создать новый; аутентификации нет»."],
    ["1:15–2:10", "Точный фильтр `нейросеть`", "«В разделе “Почему в ленте” видны слово, поле и фрагмент текста — совпадение проверяемо»."],
    ["2:10–3:00", "Публикация через «Тестовый канал»", "«Пост не подкладывается в ленту напрямую: он попадает в общий RSS и снова парсится»."],
    ["3:00–4:20", "Semantic: тема `космос`, порог 0.21", "GigaChat API сравнивает embedding статьи и query."],
    ["4:20–5:10", "«Источники»: чужая ссылка или резерв", "«Сначала проверяем доступность; недоступную внешнюю ленту не называем рабочей»."],
    ["5:10–6:10", "Ctrl+C и повторный запуск", "«SQLite сохранила ключевые настройки; после старта сборщик продолжает работу»."],
    ["6:10–7:10", "Независимость профиля / короткий итог", "«Общий сбор не означает общие правила: фильтры и подписки привязаны к профилю»."],
    ["7:10–8:00", "Пороги, качество и резерв", "«Порог измерен на 96 RSS-статьях; score — cosine similarity, не вероятность»."],
], [27 * mm, 66 * mm, 81 * mm]))
story.append(Spacer(1, 10))
story.append(P("Роли без привязки к числу", "H2x"))
story.append(P("Роли — это зоны ответственности, а не «участник №…». Один человек может совмещать несколько зон; при любом составе команда сохраняет один и тот же порядок действий.", "Bodyx"))
story.append(table([
    ["Роль", "Что держит в руках"],
    ["Ведущий защиты", "Речь, переходы и финальный тезис; не спорит с фактическим статусом внешнего источника."],
    ["Оператор интерфейса", "Клики в одностраничной ленте, панели фильтров, источников, публикации и селекторе профиля."],
    ["Ответственный за данные", "Профиль в UI, SQLite, перезапуск, сохранность подписок и фильтров."],
    ["Ответственный за поиск", "Разница keyword/semantic/hybrid, пороги 0.21/0.21, кэш GigaChat и раздел «Почему в ленте»."],
    ["Ответственный за интеграции", "RSS/Atom, статус источника, ошибки загрузки и безопасный резерв."],
    ["Наблюдатель качества", "Таймер, контрольные точки, скриншот результата и готовность к Q&A."],
], [42 * mm, 132 * mm]))
story.append(PageBreak())

# 3. Intro and speech
story += section_title("02 · Открытие", "Первые 75 секунд: речь и UI", "Говорим коротко, затем сразу даём проверяемый результат.")
story.append(P("Текст ведущего", "H2x"))
story.append(callout("0:00–0:35 · можно читать почти дословно", "«RSS Radar — локальный многопользовательский агрегатор RSS/Atom. Пользователь создаёт профиль, подключает источники и задаёт личные фильтры. Сейчас я покажу сквозной путь новости: от встроенного RSS до результата и раздела «Почему в ленте», а затем проверю, что настройки переживают перезапуск»."))
story.append(P("Показываем в интерфейсе", "H2x"))
story += numbered([
    "Открыть «Моя лента»: назвать её персональной выдачей, а не общей лентой всех пользователей.",
    "Перейти в «Фильтры»: здесь добавляются и редактируются правила; показать кнопки «Изменить», «Сохранить изменения» и «Пауза».",
    "Открыть `/presentation` в отдельной вкладке: на странице стрелками показан маршрут «источник → сборщик → SQLite → фильтры → UI».",
    "Открыть «Источники»: показать встроенный «Тестовый канал» и место для публичного HTTP(S) RSS/Atom.",
    "Показать «Тестовый канал»: именно отсюда идёт безопасная демонстрация публикации; публикация будет сразу прогоняться через RSS-парсер.",
    "Показать селектор профиля: смена не стирает данные и не требует аутентификации.",
], "Bodyx")
story.append(Spacer(1, 5))
story.append(callout("Связка с архитектурой", "На странице `/presentation` этот маршрут можно проговорить по стрелкам: Источники → сборщик → XML-нормализация → SQLite → подписки текущего профиля → активные фильтры → «Почему в ленте» → UI. Внешние источники обновляются периодически; встроенная публикация появляется сразу после ответа сервера.", bg=BLUE_PALE, accent=GOLD))
story.append(P("Фраза-переход", "H2x"))
story.append(P("«Теперь проверю сначала точное слово, где доказательство видно сразу, а затем семантическую тему, где точного слова в заголовке нет».", "Quote"))
story.append(PageBreak())

# 4. Core demo scenario
story += section_title("03 · Основной сценарий", "Точные слова и семантика", "Две публикации дают контраст: буквальное совпадение и близкий смысл без ключевого слова.")
story.append(P("А. Точный фильтр — `нейросеть`", "H2x"))
story += numbered([
    "В «Фильтры» нажать добавление. Имя правила: «ИИ». Тип — ключевые слова; запрос — `нейросеть`; поле — заголовок и описание; режим — «любое».",
    "Вернуться в «Моя лента». Найти стартовую статью про медицинские снимки и открыть карточку статьи.",
    "Открыть карточку статьи и раздел «Почему в ленте». Показать три доказательства: имя фильтра, найденный термин и поле/фрагмент текста. Отдельно отметить, что точный поиск не является лемматизацией.",
], "Bodyx")
story.append(callout("Речь", "«Правило работает по целому слову или фразе, без учёта регистра. В разделе “Почему в ленте” причина не скрыта: видно, какое слово сработало и в каком поле оно найдено»."))
story.append(P("Б. Публикация через общий RSS", "H2x"))
story += numbered([
    "Открыть «Тестовый канал», заполнить заголовок `Нейросеть создала новую модель` и короткое описание, затем нажать «Опубликовать в RSS».",
    "После ответа сервера сразу перейти в «Моя лента»: публикация уже доступна. Не ждать отдельного фонового окна и не называть ручное обновление обязательным.",
    "Показать новый пост и раздел «Почему в ленте». Сказать: запись пришла через `/test-feed.xml`, то есть повторно прошла общий RSS-парсер.",
], "Bodyx")
story.append(P("В. Семантический фильтр — `космос`, 0.21", "H2x"))
story += numbered([
    "В панели «Фильтры» добавить semantic-правило: тема `космос`, поле — заголовок и описание, порог `0.21`.",
    "Опубликовать через тестовый RSS заголовок `Ракета вывела спутник на орбите` без слова «космос».",
    "Открыть «Почему в ленте»: показать score, порог, модель `Giga-Embeddings-instruct-480M` и версию модели.",
], "Bodyx")
story.append(callout("Речь", "«Semantic-режим использует Giga-Embeddings-instruct-480M: GigaChat API строит нормированные embeddings запроса и статьи, а dot product даёт cosine similarity. Балл — мера сходства, не вероятность»." , bg=BLUE_PALE, accent=GOLD))
story.append(PageBreak())

# 5. Random participant + restart
story += section_title("04 · Передача управления", "Сценарий случайного участника", "Участник самостоятельно создаёт второй профиль и сравнивает его личную выдачу с первой — без привязки к заранее назначенному номеру.")
story.append(P("Карточка на 90 секунд", "H2x"))
story.append(table([
    ["Шаг", "Действие", "Что сказать"],
    ["1", "В той же вкладке нажать «Добавить профиль» в шапке.", "«Первый профиль и его настройки останутся в списке»."],
    ["2", "Ввести имя и нажать «Создать».", "«Это независимый профиль со своими правилами»."],
    ["3", "В новой «Моей ленте» открыть «Фильтры» и добавить собственный ключевой фильтр «турнир».", "«Правило “турнир” принадлежит только второму профилю»."],
    ["4", "В «Источники» выбрать одно: отписаться от «Тестового канала» и снова подписаться либо добавить заранее проверенный внешний источник.", "«Проверяю изменение собственной подписки; неподтверждённый внешний URL не выдаю за рабочий»."],
    ["5", "Нажать «Моя лента» и найти статью «Городской футбольный турнир завершился»; при подписке на тестовый канал открыть «Почему в ленте».", "«Новый фильтр дал собственный результат и видимую причину»."],
    ["6", "Переключиться между профилями в шапке и сравнить выдачу.", "«Источник может быть общим, но выдачи различаются по фильтрам и подпискам»."],
], [15 * mm, 74 * mm, 83 * mm]))
story.append(Spacer(1, 10))
story.append(P("Проверка сохранности: Ctrl+C → рестарт", "H2x"))
story += numbered([
    "До остановки показать выбранный профиль, активные фильтры, подписки и добавленный источник.",
    "Оставить вкладку открытой и остановить сервер сочетанием Ctrl+C. Проговорить: «Останавливаю процесс, а не удаляю данные». Вкладку не закрывать.",
    "Из каталога `rss-radar` запустить сервер точной командой `.venv/bin/python server.py`.",
    "Вернуться в ту же вкладку: профиль выбирается в шапке, а правила и подписки уже сохранены в SQLite.",
    "Открыть «Фильтры» и «Источники»: правила и подписки должны остаться. Затем нажать «Моя лента»; сборщик при старте снова читает источники.",
], "Bodyx")
story.append(callout("Безопасная репетиция", "Если требуется dry run, используйте отдельную временную БД: `RADAR_DB=/путь/к/dry-run.sqlite3 .venv/bin/python server.py --port 8876`. После репетиции удалите временный файл. Не запускайте репетицию без RADAR_DB в каталоге проекта: это создаст или изменит рабочую `radar.sqlite3`.", bg=colors.HexColor("#FFF8E8"), accent=GOLD))
story.append(PageBreak())

# 6. External source and fallback
story += section_title("05 · Интеграции", "Чужая ссылка: проверяем, не обещаем", "В плане нет неподтверждённого URL. Внешний пример появляется только после фактической проверки в том же окружении.")
story.append(P("Порядок проверки внешнего RSS/Atom", "H2x"))
story += numbered([
    "Взять ссылку преподавателя или другую публичную HTTP(S) RSS/Atom-ссылку, которую разрешено использовать на защите. Не вставлять в слайды «примерный» адрес и не называть его рабочим заранее.",
    "В «Источники» ввести название и ссылку. Дождаться статуса проверки: успешная загрузка, время проверки и отсутствие ошибки.",
    "Убедиться, что источник действительно RSS/Atom, а не HTML-страница; проверить, что статьи попали в общий список и проходят фильтр.",
    "Если ссылка чужая, просрочена, закрыта, требует авторизации или недоступна из аудитории, показать сообщение об ошибке без попытки спорить с системой.",
], "Bodyx")
story.append(callout("Как произнести", "«Это ссылка, предоставленная для проверки; мы не закладываем её доступность как гарантию. Сейчас статус успешен — поэтому показываю её. Если статус неуспешен, перехожу на встроенный “Тестовый канал”, который является резервом и проходит тот же парсер»." , bg=PALE, accent=TEAL))
story.append(P("Что считать хорошим резервом", "H2x"))
story += bullets([
    "Встроенный источник `Тестовый канал` подписывается автоматически при создании профиля.",
    "Публикация из интерфейса становится записью тестового RSS и снова обрабатывается парсером; нет отдельной «магии» добавления статьи в ленту.",
    "Если внешний источник не отвечает, его ошибка видна в «Источники»; сбой одного источника не должен останавливать остальные.",
    "Не менять рабочую базу ради повторной попытки. Для диагностики — отдельная БД и другой порт.",
], "Bodyx")
story.append(P("Технические ограничения загрузки", "H2x"))
story.append(P("Только публичные HTTP(S); локальные и служебные адреса блокируются, есть тайм-аут и лимит размера, DTD/XML entities запрещены. Проверка снижает риск, но не делает локальную учебную демонстрацию полноценным публичным хостингом.", "Bodyx"))
story.append(PageBreak())

# 7. Rubric
story += section_title("06 · Критерии", "Что должно быть видно на 6 / 8 / 10", "Рубрика помогает не просто «кликнуть по экрану», а доказать ценность и границы решения.")
story.append(table([
    ["Уровень", "Минимум, который должен быть показан", "Формулировка результата"],
    ["6", "Приложение запускается; создан профиль; пять российских RSS и тестовый канал подключены; есть keyword-фильтр `нейросеть`, публикация и раздел «Почему в ленте»; остановка и повторный запуск не стирают настройки.", "Рабочий пользовательский путь и базовая воспроизводимость."],
    ["8", "Всё из уровня 6 плюс semantic-фильтр `космос` с порогом 0.21; показаны score и Giga-Embeddings-instruct-480M; проверена чужая ссылка или честно показан резерв; рассказано, что публикация проходит через RSS.", "Есть два движка поиска, интеграция и результат с разделом «Почему в ленте»."],
    ["10", "Всё из уровня 8 плюс независимость профилей; сохранение подписок/фильтров после Ctrl+C и рестарта; hybrid AND; пороги из эксперимента на 96 RSS-статьях; решение SQLite вместо vector DB; ответы на Q&A; демонстрация не зависит от гарантии внешнего источника.", "Сквозная защита: продукт, архитектура, качество, границы и честный fallback."],
], [17 * mm, 102 * mm, 49 * mm]))
story.append(Spacer(1, 11))
story.append(P("Если время резко сокращают", "H2x"))
story += bullets([
    "Не жертвовать двумя доказательствами: раздел «Почему в ленте» для точного совпадения и семантическое совпадение без слова «космос».", 
    "Сжать обзор архитектуры до одной фразы и не открывать внешний источник, если его статус не подтверждён.",
    "Сохранить реплику про Ctrl+C и рестарт: это самый короткий способ доказать персистентность.",
], "Bodyx")
story.append(P("Если дают дополнительные 60 секунд", "H2x"))
story += bullets([
    "Показать второй профиль: его фильтры пусты или иные, хотя тестовый канал общий.",
    "Открыть страницу архитектуры `/presentation` и связать UI с кодом `server.py` / `engine.py`.",
    "Показать статус ошибки внешнего источника, не ломая встроенный сценарий.",
], "Bodyx")
story.append(PageBreak())

# 8. Q&A
story += section_title("07 · После показа", "Q&A: короткие ответы", "Отвечаем прямо: что сделано, как проверено и где заканчивается обещание системы.")
qa = [
    ("Почему RSS, а не прямая запись в ленту?", "RSS/Atom — единый контракт входа. Встроенный тестовый канал формирует RSS, а затем запись проходит тот же парсер и нормализацию, что и внешний источник."),
    ("Как вы доказываете публикацию через RSS?", "После нажатия «Опубликовать в RSS» сервер отвечает, запись становится доступна в тестовом RSS endpoint, а в «Моей ленте» её можно увидеть сразу. Фильтры применяются уже к сохранённой статье."),
    ("Чем точный поиск отличается от semantic?", "Ключевой фильтр ищет целое слово/фразу и показывает фрагмент. Semantic сравнивает 1024-мерные GigaChat embeddings текста и запроса, а hybrid требует оба условия."),
    ("Почему порог 0.21? Это 21 процент уверенности?", "Нет. 0.21 — порог, выбранный перебором на dev части 96 размеченных статей. Score — cosine similarity, не вероятность; подробный отчёт лежит в experiments/report.md."),
    ("Почему заголовок про ракету проходит тему “космос”?", "Модель Giga-Embeddings видит близость смыслов «ракета — спутник — орбита — космос», даже если точного слова в заголовке нет."),
    ("Что произойдёт при новом профиле?", "Новый профиль получает отдельные настройки и встроенную подписку по умолчанию, но не чужие фильтры. Подписки и правила привязаны к user_id."),
    ("Что переживает рестарт?", "SQLite сохраняет профили, подписки, источники, фильтры, статьи и кэш embeddings. После старта сборщик снова обновляет доступные источники."),
    ("Что если чужая RSS-ссылка не работает?", "Это не скрываем и не выдаём за успех: показываем статус/ошибку и переключаемся на встроенный канал. Внешняя ссылка — проверяемый сценарий, а не гарантия аудитории."),
    ("Насколько надёжен semantic на новых темах?", "Пилот ограничен двумя темами и одним набором RSS. Поэтому пороги нужно перекалибровывать на новых dev-данных; текущие test-метрики приведены в experiments/report.md."),
    ("Безопасно ли открывать любые URL?", "Нет, поэтому загрузчик ограничивает HTTP(S), блокирует локальные/служебные адреса, проверяет редиректы, размер, тайм-аут и запрещает DTD. Это защита учебного локального сервиса, не публичный security perimeter."),
]
for q, a in qa:
    story.append(KeepTogether([
        P(f"<b>Вопрос.</b> {q}", "Bodyx"),
        P(f"<font color=\"{TEAL_DARK.hexval()}\"><b>Ответ.</b></font> {a}", "Smallx"),
        HRFlowable(width="100%", thickness=0.35, color=LINE, spaceBefore=2, spaceAfter=5),
    ]))
story.append(PageBreak())

# 9. Limitations and close
story += section_title("08 · Финал", "Ограничения semantic и последняя реплика", "Сильная защита не маскирует границы пилотной оценки.")
story.append(P("Giga-Embeddings: что именно происходит", "H2x"))
story += bullets([
    "Запрос получает инструкцию `Instruct: …\nQuery: …`, статья кодируется без префикса; GigaChat API возвращает 1024-мерный вектор.",
    "L2-нормализация даёт единичные 1024-мерные embeddings. Dot product нормированных векторов равен cosine similarity.",
    "Векторы статей и фильтров кэшируются в SQLite BLOB. При текущих лимитах до 1000 статей отдельная vector DB не нужна.",
    "Пороги 0.21 для semantic и 0.21 для hybrid подобраны на dev из 96 статей реальных RSS; test F1 hybrid равен 0.957.",
    "Это пилот на двух темах и одном наборе RSS: при смене темы, модели, поля или источников эксперимент нужно повторить.",
], "Bodyx")
story.append(Spacer(1, 7))
story.append(callout("Финальная речь · 20–25 секунд", "«Мы показали полный путь новости: российские RSS и тестовый канал, keyword, semantic и hybrid-фильтры, техническое объяснение, независимые профили и восстановление после рестарта. Пороги 0.21 и 0.21 измерены на реальных RSS, но это пилот, а score — cosine similarity, не вероятность. SQLite-кэш embeddings выбран осознанно: vector DB пока избыточна»."))
story.append(Spacer(1, 12))
story.append(P("Финальный чек-лист ведущего", "H2x"))
story += bullets([
    "Время: 7–9 минут; таймер виден оператору.",
    "Выбран профиль; рабочая БД не тронута dry run-ом.",
    "Встроенный канал подписан по умолчанию; фильтры активны.",
    "Показаны `нейросеть`, semantic `космос` / 0.21 и hybrid / 0.21; раскрыты score, модель и доказательства.",
    "Чужая ссылка либо фактически проверена, либо объявлена резервным вариантом; неподтверждённого адреса в речи нет.",
    "Выполнены Ctrl+C и рестарт или проговорена честная готовность сделать это в отведённом времени.",
], "Bodyx")
story.append(Spacer(1, 10))
story.append(P("Документ подготовлен как рабочий сценарий защиты; перед началом сверяйте названия кнопок и фактический статус сборки с запущенным UI.", "Smallx"))


doc = PlanDocTemplate(
    str(OUT),
    pagesize=A4,
    leftMargin=18 * mm,
    rightMargin=18 * mm,
    topMargin=15 * mm,
    bottomMargin=20 * mm,
    title="RSS Radar — План защиты",
    author="RSS Radar",
    subject="План защиты проекта на 7–9 минут",
)
doc.build(story)
print(OUT)
