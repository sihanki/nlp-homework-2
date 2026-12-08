# Эксперимент RSS-Радара

[Отчёт с результатами и примерами](report.md) · [Машиночитаемые метрики](metrics.json) · [Предсказания](predictions.csv)

## Повторить расчёт без сети

Из корня `rss-radar` с зависимостями проекта и уже скачанными `models/multilingual-e5-small/tokenizer.json` и `models/multilingual-e5-small/onnx/model_quantized.onnx`:

```sh
.venv/bin/python -B experiments/evaluate.py
```

Скрипт перечитывает [снимок](snapshot.json), [поштучные метки](labels.csv) и [запросы](topics.json). Записывает `metrics.json`, `predictions.csv` и `report.md` в `experiments/`. Не запускает сервер и не пишет в базу. Для отдельной копии результатов укажите `--out-dir experiments/recheck`. Для сравнения именно с этим отчётом оставьте размер батча 8: при замене файлов модели, версии ONNX Runtime, платформы или размера батча возможны небольшие различия оценок. Хеши входных файлов и модели, версии библиотек, ID статей в dev/test и все точки калибровки сохранены в `metrics.json`.

В `predictions.csv` одна строка — пара «статья, тема»: `gold` — разметка, `score` — косинусное сходство, `keyword_terms` — найденные точные ключи, остальные три колонки — бинарные решения режимов. `id` связывает эти строки с `snapshot.json`.

## Собрать новый снимок с живых RSS

```sh
.venv/bin/python -B experiments/collect.py --output experiments/snapshot-new.json
```

Загрузчик обращается к шести публичным лентам, нормализует их штатным RSS-парсером и не перезаписывает существующий снимок. Новый сбор не воспроизводит старые данные: ленты меняются во времени. Для него нужен новый CSV с той же шапкой `id,ai,rates,event,note`: размечайте каждый из двух столбцов `0` или `1` по RSS-тексту, не видя оценок фильтров. Ставьте одинаковый `event` обнаруженным пересказам одного сюжета, иначе оставьте его пустым. `note` — пояснение решения. Сам сценарий оценивания событий и меток не генерирует.

```sh
.venv/bin/python -B experiments/evaluate.py \
  --snapshot experiments/snapshot-new.json --labels experiments/labels-new.csv \
  --out-dir experiments/new-run
```
