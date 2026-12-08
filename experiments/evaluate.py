#!/usr/bin/env python3
"""Evaluate three RSS filters on a fixed, manually labeled snapshot."""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import sys
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import numpy as np

from engine import MODEL_NAME, MODEL_VERSION, article_text, encoder, keyword_evidence

SPLITS = ("dev", "test")
MODES = ("keyword", "semantic", "hybrid")
GRID = tuple(i / 100 for i in range(10, 101))
SPLIT_SEED = "rss-radar-v1"


def digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as file:
        while block := file.read(1024 * 1024):
            sha.update(block)
    return sha.hexdigest()


def read_inputs(snapshot_path: Path, labels_path: Path, topics_path: Path):
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    topics = json.loads(topics_path.read_text(encoding="utf-8"))
    if snapshot["schema"] != 1 or not topics:
        raise ValueError("Неподдерживаемая схема snapshot или нет тем")
    for key, topic in topics.items():
        if key == "micro" or not topic["semantic_query"].strip() or not topic["keywords"] or any(
            not term.strip() or "," in term for term in topic["keywords"]
        ):
            raise ValueError(f"Некорректный запрос темы {key!r}")
    articles = snapshot["articles"]
    ids = {a["id"] for a in articles}
    if not ids or len(ids) != len(articles):
        raise ValueError("Пустой snapshot или повторяющиеся id")
    labels = {}
    with labels_path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if set(reader.fieldnames or []) != {"id", "event", "note", *topics}:
            raise ValueError("Столбцы labels должны содержать id, event, note и все темы")
        for row in reader:
            if row["id"] in labels or row["id"] not in ids or None in row or None in row.values():
                raise ValueError(f"Дубликат или некорректная строка разметки: {row}")
            if any(row[t] not in ("0", "1") for t in topics):
                raise ValueError(f"Разметка для каждой темы должна быть 0 или 1: {row}")
            labels[row["id"]] = row
    if ids != labels.keys():
        raise ValueError(f"Нет размеченных статей: {sorted(ids - labels.keys())}")
    return snapshot, topics, labels


def make_splits(articles: list[dict], labels: dict) -> dict:
    by_source = defaultdict(list)
    for article in articles:
        by_source[article["source"]].append(article["id"])
    provisional = {}
    for ids in by_source.values():
        order = sorted(ids, key=lambda id_: hashlib.sha256(f"{SPLIT_SEED}:{id_}".encode()).digest())
        provisional.update((id_, SPLITS[i % 2]) for i, id_ in enumerate(order))
    splits = {split: [] for split in SPLITS}
    events = {}
    for article in articles:
        id_ = article["id"]
        event = labels[id_]["event"].strip()
        split = events.setdefault(event, provisional[id_]) if event else provisional[id_]
        splits[split].append(article)
    return splits


def score(articles: list[dict], topics: dict, labels: dict, batch_size: int, model, queries) -> list[dict]:
    rows = []
    for start in range(0, len(articles), batch_size):
        batch = articles[start : start + batch_size]
        vectors = model.embed_passages([article_text(a) for a in batch])
        for article, vector in zip(batch, vectors, strict=True):
            id_ = article["id"]
            for i, (topic_id, topic) in enumerate(topics.items()):
                rule = {"query": ", ".join(topic["keywords"]), "field": "both", "mode": "any"}
                keyword_ok, evidence = keyword_evidence(article, rule)
                similarity = float(np.dot(queries[i], vector))
                if not math.isfinite(similarity):
                    raise ValueError(f"Некорректная оценка для {id_}/{topic_id}")
                rows.append({
                    "id": id_, "topic": topic_id, "gold": int(labels[id_][topic_id]),
                    "score": similarity, "keyword": int(keyword_ok),
                    "keyword_terms": ", ".join(e["term"] for e in evidence),
                })
    return rows


def metrics(rows: list[dict], prediction) -> dict:
    tp = fp = fn = tn = 0
    for row in rows:
        positive = prediction(row)
        if row["gold"]:
            tp += int(positive)
            fn += int(not positive)
        else:
            fp += int(positive)
            tn += int(not positive)
    return {
        "n": len(rows), "positive": tp + fn, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": tp / (tp + fp) if tp + fp else 0.0,
        "recall": tp / (tp + fn) if tp + fn else 0.0,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0,
    }


def predict(row: dict, mode: str, threshold: float | None = None) -> bool:
    if mode == "keyword":
        return bool(row["keyword"])
    semantic_ok = row["score"] >= threshold
    return semantic_ok and (mode == "semantic" or bool(row["keyword"]))


def calibrate(dev: list[dict]) -> tuple[dict, dict]:
    thresholds, sweeps = {}, {}
    for mode in ("semantic", "hybrid"):
        eligible = dev if mode == "semantic" else [row for row in dev if row["keyword"]]
        if {row["gold"] for row in eligible} != {0, 1}:
            raise ValueError(f"{mode}: на dev недостаточно примеров двух классов для подбора порога")
        sweeps[mode] = [
            {"threshold": threshold, **metrics(dev, lambda row: predict(row, mode, threshold))}
            for threshold in GRID
        ]
        best = max(sweeps[mode], key=lambda m: (m["f1"], m["precision"], m["threshold"]))
        thresholds[mode] = best["threshold"]
    return thresholds, sweeps


def summarize(rows: list[dict], topics: dict) -> dict:
    return {
        key: {mode: metrics(group, lambda row: row[mode]) for mode in MODES}
        for key, group in [("micro", rows), *[(t, [r for r in rows if r["topic"] == t]) for t in topics]]
    }


def markdown(result: dict, snapshot: dict, topics: dict, predictions: list[dict], args) -> str:
    def link(path: Path) -> str:
        return quote(os.path.relpath(path, args.out_dir))

    def display(value: float) -> str:
        return f"{value:.3f}".replace(".", ",")

    cut = result["thresholds"]
    semantic, hybrid = (f"{cut[mode]:.2f}" for mode in ("semantic", "hybrid"))
    lines = [
        "# RSS-Радар: точные ключи, семантика и гибрид",
        "",
        f"**Старт сбора RSS:** {snapshot['started_at_utc']}. **Модель:** {MODEL_NAME} (`{MODEL_VERSION}`).",
        "",
        f"**Пороги, подобранные на dev:** semantic `{semantic}`, hybrid AND `{hybrid}`. Это стартовые значения для данных правил, а не универсальные пороги и не изменение настроек приложения.",
        "",
        "## Данные и метод",
        "",
        f"- Фиксированный [снимок RSS]({link(args.snapshot)}) хранит нормализованные заголовки и описания, даты, URL статей и SHA-256 исходных XML. Взяты первые уникальные записи каждой ленты в её порядке (дедупликация по каноническому URL и нормализованному заголовку).",
        f"- Каждая статья поштучно размечена одним разметчиком по двум темам до расчёта сходства, по заголовку и описанию из RSS. Метки, пояснения к пограничным случаям и группы замеченных пересказов находятся в [разметке]({link(args.labels)}). Полные тексты по ссылкам не использовались.",
        f"- Внутри ленты статьи отсортированы по SHA-256 от `{SPLIT_SEED}:id` и распределены поочерёдно в dev/test. Замеченные пересказы одного сюжета отправлены в часть первой статьи группы. Разбиение по статьям, не по парам статья–тема.",
        f"- Поле `both`. Keywords: точные ключи через запятую, режим `any`. Semantic: косинус между запросом темы и заголовком + описанием, по `engine.article_text`; батчи по {result['batch_size']}. Hybrid AND: те же точные ключи **и** тот же семантический запрос; у гибрида свой порог.",
        "- Для semantic и hybrid независимо перебраны пороги от `0.10` до `1.00` с шагом `0.01`. Критерий на dev: максимум микро-F1 по всем парам статья–тема; при равенстве — точность, затем наибольший порог. Test оценён уже с зафиксированными порогами. Нулевой знаменатель даёт 0.",
        "",
        "| RSS-лента | Всего статей | Dev | Test |",
        "| :--- | ---: | ---: | ---: |",
    ]
    counts = result["split_source_counts"]
    for source in snapshot["sources"]:
        sid, name = source["id"], source["name"]
        lines.append(f"| [{name}]({source['url']}) | {source['entries_selected']} | {counts['dev'].get(sid, 0)} | {counts['test'].get(sid, 0)} |")
    lines.append(f"| **Всего** | **{len(snapshot['articles'])}** | **{sum(counts['dev'].values())}** | **{sum(counts['test'].values())}** |")
    lines += ["", "### Правила и критерии разметки", ""]
    for topic in topics.values():
        keys = ", ".join(topic["keywords"])
        lines += [f"**{topic['name']}**", "", f"- Семантический запрос: `{topic['semantic_query']}`.",
                  f"- Ключи: `{keys}`.", f"- {topic['label_guide']}", ""]
    header = "| Правило | Пар | Релевантных | TP | FP | FN | TN | Precision | Recall | F1 |"
    separator = "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    lines += ["## Измеренные метрики", "", "### Dev — микро по обеим темам", "", header, separator]

    def metric_rows(group: dict):
        for mode, m in group.items():
            counts = " | ".join(str(m[k]) for k in ("n", "positive", "tp", "fp", "fn", "tn"))
            quality = " | ".join(display(m[k]) for k in ("precision", "recall", "f1"))
            yield f"| `{mode}` | {counts} | {quality} |"

    lines.extend(metric_rows(result["metrics"]["dev"]["micro"]))
    for group, metrics_group in result["metrics"]["test"].items():
        name = "микро по обеим темам" if group == "micro" else topics[group]["name"]
        lines += ["", f"### Test — {name}", "", header, separator, *metric_rows(metrics_group)]
    test = result["metrics"]["test"]["micro"]
    top_score = max(m["f1"] for m in test.values())
    top = ", ".join(f"`{mode}`" for mode, m in test.items() if m["f1"] == top_score)
    missed_topics = [topics[t]["name"] for t in topics if result["metrics"]["test"][t]["semantic"]["tp"] == 0]
    lines += [
        "",
        f"На этом test максимальный микро-F1: {display(top_score)} ({top}). Если сравнить hybrid с keyword, то TP/FP: {test['hybrid']['tp']}/{test['hybrid']['fp']} против {test['keyword']['tp']}/{test['keyword']['fp']}. Hybrid AND не может вернуть статьи без совпавшего ключа: его полнота не выше, чем у keyword с тем же списком.",
    ]
    if missed_topics:
        names = ", ".join(f"«{name}»" for name in missed_topics)
        lines += ["", f"Семантический фильтр с общим порогом `{semantic}` не нашёл ни одной релевантной статьи на test по темам: {names}. Общий порог, подобранный на dev, не гарантирует одинаковое качество по темам."]
    lines += [
        "",
        "## Примеры для демо из test",
        "",
    ]
    articles = {a["id"]: a for a in snapshot["articles"]}
    examples = (
        ("Семантика находит релевантную статью без точных ключей", lambda r: r["gold"] and r["semantic"] and not r["keyword"]),
        ("Семантика и гибрид находят релевантную статью", lambda r: r["gold"] and r["semantic"] and r["hybrid"]),
        ("Гибрид находит релевантную статью, которую пропускает отдельная семантика", lambda r: r["gold"] and r["hybrid"] and not r["semantic"]),
        ("Гибрид отсекает ложное совпадение по ключу", lambda r: not r["gold"] and r["keyword"] and not r["hybrid"]),
    )
    for caption, predicate in examples:
        candidates = [r for r in predictions if r["split"] == "test" and predicate(r)]
        if not candidates:
            continue
        row = max(candidates, key=lambda r: min(abs(r["score"] - cut["semantic"]), abs(r["score"] - cut["hybrid"])))
        a, topic = articles[row["id"]], topics[row["topic"]]
        lines.append(f"- **{caption}** ({topic['name']}): [{a['title']}]({a['link']}) — сходство `{row['score']:.4f}`, точные ключи: {row['keyword_terms'] or 'нет'}. Статья `{a['id']}` в снимке.")
    lines += [
        "",
        "## Ограничения и воспроизведение",
        "",
        "Это пилот на двух темах и коротком интервале. Тематические RSS обогащают выборку релевантными статьями; реальная доля таких статей в общей ленте будет иной. Один набор ручных меток не даёт оценки согласия разметчиков; близкие сюжеты могут оставаться. Разбиение не проверяет переносимость на другие даты и источники. Порог стоит перекалибровать на новом dev при смене темы, модели или поля.",
        "",
        "Из корня `rss-radar`, с уже скачанной моделью, без сети:",
        "",
        "```sh",
        ".venv/bin/python -B experiments/evaluate.py",
        "```",
        "",
        f"[Метрики, полный перебор на dev и версии](metrics.json) · [Предсказания по каждой паре](predictions.csv) · [Инструкции]({link(HERE / 'README.md')})",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=HERE / "snapshot.json")
    parser.add_argument("--labels", type=Path, default=HERE / "labels.csv")
    parser.add_argument("--topics", type=Path, default=HERE / "topics.json")
    parser.add_argument("--out-dir", type=Path, default=HERE)
    parser.add_argument("--batch-size", type=int, choices=range(1, 17), default=8, metavar="1–16")
    args = parser.parse_args()

    snapshot, topics, labels = read_inputs(args.snapshot, args.labels, args.topics)
    splits = make_splits(snapshot["articles"], labels)
    for split, articles in splits.items():
        for topic in topics:
            if {labels[a["id"]][topic] for a in articles} != {"0", "1"}:
                raise ValueError(f"{split}/{topic}: нужны примеры обоих классов")

    model = encoder()
    model_paths = ["tokenizer.json", "onnx/model_quantized.onnx"]
    for relative in model_paths:
        path = model.model_dir / relative
        if not path.is_file() or path.stat().st_size == 0:
            parser.error(f"Для офлайн-оценки скачайте модель заранее: отсутствует {path}")
    queries_text = [t["semantic_query"] for t in topics.values()]
    queries = np.concatenate([
        model.encode(queries_text[i : i + args.batch_size], "query")
        for i in range(0, len(queries_text), args.batch_size)
    ])
    dev = score(splits["dev"], topics, labels, args.batch_size, model, queries)
    thresholds, sweeps = calibrate(dev)
    test = score(splits["test"], topics, labels, args.batch_size, model, queries)

    predictions = []
    scores = {}
    for split, rows in zip(SPLITS, (dev, test), strict=True):
        for row in rows:
            row["split"] = split
            for mode in ("semantic", "hybrid"):
                row[mode] = int(predict(row, mode, thresholds[mode]))
        predictions.extend(rows)
        scores[split] = summarize(rows, topics)
    result = {
        "thresholds": thresholds, "batch_size": args.batch_size, "split_seed": SPLIT_SEED,
        "input_sha256": {name: digest(getattr(args, name)) for name in ("snapshot", "labels", "topics")},
        "model": {"name": MODEL_NAME, "version": MODEL_VERSION,
                  "sha256": {p: digest(model.model_dir / p) for p in model_paths}},
        "runtime": {"python": platform.python_version(), "platform": platform.system(), "arch": platform.machine(),
                    **{p: importlib.metadata.version(p) for p in ("numpy", "onnxruntime", "tokenizers")}},
        "split_article_ids": {split: [a["id"] for a in articles] for split, articles in splits.items()},
        "split_source_counts": {split: dict(Counter(a["source"] for a in articles)) for split, articles in splits.items()},
        "metrics": scores, "dev_threshold_sweep": sweeps,
    }
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (args.out_dir / "predictions.csv").open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=("split", "id", "topic", "gold", "score", "keyword", "keyword_terms", "semantic", "hybrid"), lineterminator="\n")
        writer.writeheader()
        writer.writerows(predictions)
    (args.out_dir / "report.md").write_text(markdown(result, snapshot, topics, predictions, args), encoding="utf-8")
    print(f"Dev: {len(splits['dev'])} статей; test: {len(splits['test'])}; пороги: {thresholds}")
    for mode, m in scores["test"]["micro"].items():
        print(f"Test {mode}: precision={m['precision']:.3f}, recall={m['recall']:.3f}, F1={m['f1']:.3f}")
    print(f"Отчёт: {args.out_dir / 'report.md'}")


if __name__ == "__main__":
    main()
