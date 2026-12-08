#!/usr/bin/env python3
"""Capture date-stamped, normalized items from the public RSS feeds."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from server import MAX_FEED_BYTES, parse_feed

SOURCES = (
    ("habr-ai", "Хабр · Искусственный интеллект", "https://habr.com/ru/rss/hubs/artificial_intelligence/articles/?fl=ru", 12),
    ("habr-all", "Хабр · Все публикации", "https://habr.com/ru/rss/all/all/?fl=ru", 12),
    ("kommersant-econ", "Коммерсантъ · Экономика", "https://www.kommersant.ru/RSS/section-economics.xml", 22),
    ("kommersant-fin", "Коммерсантъ · Финансы", "https://www.kommersant.ru/RSS/section-finance.xml", 18),
    ("vedomosti-econ", "Ведомости · Экономика", "https://www.vedomosti.ru/rss/rubric/economics", 22),
    ("interfax", "Интерфакс · Новости", "https://www.interfax.ru/rss.asp", 10),
)


def canonical(link: str) -> str:
    parts = urlsplit(link)
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def id_for(link: str) -> str:
    return hashlib.sha256(canonical(link).encode()).hexdigest()[:16]


def title_key(title: str) -> str:
    return " ".join(title.casefold().replace("ё", "е").split())


def collect() -> dict:
    articles, sources = [], []
    seen_ids, seen_titles = set(), set()
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for key, name, url, quota in SOURCES:
        req = urllib.request.Request(url, headers={
            "User-Agent": "RSS-Radar-Experiment/1.0",
            "Accept": "*/*",
        })
        with urllib.request.urlopen(req, timeout=30) as response:
            raw = response.read(MAX_FEED_BYTES + 1)
            final_url = response.geturl()
        fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        rows = parse_feed(raw, final_url)
        accepted = 0
        for rank, row in enumerate(rows, start=1):
            if not row["link"] or row["title"] == "Без заголовка":
                continue
            article_id, normalized_title = id_for(row["link"]), title_key(row["title"])
            if article_id in seen_ids or normalized_title in seen_titles:
                continue
            seen_ids.add(article_id)
            seen_titles.add(normalized_title)
            articles.append({"id": article_id, "source": key, "rss_rank": rank, **row})
            accepted += 1
            if accepted == quota:
                break
        if accepted != quota:
            raise ValueError(f"{url}: отобрано только {accepted} из {quota} нужных записей")
        sources.append({
            "id": key, "name": name, "url": url, "final_url": final_url,
            "fetched_at_utc": fetched_at, "xml_sha256": hashlib.sha256(raw).hexdigest(),
            "entries_parsed": len(rows), "entries_selected": accepted,
        })
    return {"schema": 1, "started_at_utc": started_at, "sources": sources, "articles": articles}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Новый JSON (существующий файл не перезаписывается)")
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"уже существует: {args.output}")
    snapshot = collect()
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(snapshot, out, ensure_ascii=False, indent=2)
        out.write("\n")
    print(f"Сохранено {len(snapshot['articles'])} статей из {len(snapshot['sources'])} лент: {args.output}")


if __name__ == "__main__":
    main()
