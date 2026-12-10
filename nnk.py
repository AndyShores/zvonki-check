"""Офлайн-база НДТ (номерной план РФ, Минцифры/ГКРЧ CSV).

Источник CSV (проверено):
  https://opendata.digital.gov.ru/downloads/ABC-3xx.csv
  https://opendata.digital.gov.ru/downloads/ABC-4xx.csv
  https://opendata.digital.gov.ru/downloads/ABC-8xx.csv
  https://opendata.digital.gov.ru/downloads/DEF-9xx.csv
(зеркало rossvyaz.ru/data/... сейчас недоступно).

CSV: разделитель `;`, BOM UTF-8, колонки: АВС/DEF;От;До;Емкость;Оператор;Регион;ТерриторияГАР;ИНН.
«От/До» — 7 цифр; с префиксом кода это 10-значный номер без кода страны 7.

Индекс: pickle отсортированных (start, end) + параллельных массивов, поиск через bisect.
При первом старте CSV копируются из TEMP_NNK_SRC (Temp чистят), затем строится nnk.idx.
"""
from __future__ import annotations

import bisect
import csv
import logging
import os
import pickle
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

LOGGER = logging.getLogger(__name__)

CSV_FILES = ["ABC-3xx.csv", "ABC-4xx.csv", "ABC-8xx.csv", "DEF-9xx.csv"]


@dataclass(slots=True)
class NnkMatch:
    operator: str
    region: str          # из колонки Регион (часто '-')
    territory: str       # Территория ГАР — человекочитаемое описание
    inn: str
    code: str
    range_from: str
    range_to: str

    @property
    def found(self) -> bool:
        return bool(self.operator) and self.operator != "-"


class NnkIndex:
    def __init__(self, starts: list[int], ends: list[int], meta: list[tuple], built_ts: float):
        self.starts = starts
        self.ends = ends
        self.meta = meta
        self.built_ts = built_ts

    def lookup10(self, digits10: str) -> NnkMatch | None:
        """digits10 — 10 цифр номера без кода страны (например 9775357577)."""
        try:
            n = int(digits10)
        except ValueError:
            return None
        i = bisect.bisect_right(self.starts, n) - 1
        if i < 0:
            return None
        if n <= self.ends[i]:
            code, operator, region, territory, inn = self.meta[i]
            rfrom = f"{self.starts[i] % 10**7:07d}"
            rto = f"{self.ends[i] % 10**7:07d}"
            return NnkMatch(operator, region, territory, inn, code, rfrom, rto)
        return None


def _copy_csvs(nnk_dir: Path) -> None:
    """Копирует CSV из Temp-источника, если их ещё нет в data/nnk."""
    nnk_dir.mkdir(parents=True, exist_ok=True)
    missing = [f for f in CSV_FILES if not (nnk_dir / f).exists()]
    if not missing:
        return
    src = os.environ.get("TEMP_NNK_SRC", r"C:\Users\Andy\AppData\Local\Temp\opencode\nnk")
    for f in missing:
        srcp = Path(src) / f
        if srcp.exists():
            shutil.copy2(srcp, nnk_dir / f)
            LOGGER.info("Скопирован %s (%d байт)", f, (nnk_dir / f).stat().st_size)
        else:
            raise FileNotFoundError(
                f"Нет файла {f}: ни в {nnk_dir}, ни в источнике {src}. "
                "Скачайте CSV НДТ (URL в README) в data/nnk/."
            )


def _parse_all(nnk_dir: Path) -> NnkIndex:
    starts: list[int] = []
    ends: list[int] = []
    meta: list[tuple] = []
    for fname in CSV_FILES:
        path = nnk_dir / fname
        n_rows = 0
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh, delimiter=";")
            header = next(reader, None)
            for row in reader:
                if len(row) < 8:
                    continue
                code = row[0].strip()
                rfrom, rto = row[1].strip(), row[2].strip()
                if not (code.isdigit() and len(rfrom) == 7 and len(rto) == 7):
                    continue
                try:
                    a = int(code + rfrom)
                    b = int(code + rto)
                except ValueError:
                    continue
                starts.append(a)
                ends.append(b)
                # интернинг строк: уникальных значений тысячи, а строк — сотни тысяч;
                # границы диапазона не дублируем — они уже в starts/ends
                meta.append((
                    sys.intern(code),
                    sys.intern(row[4].strip()), sys.intern(row[5].strip()),
                    sys.intern(row[6].strip()), sys.intern(row[7].strip()),
                ))
                n_rows += 1
        LOGGER.info("Разобрано %s: %d диапазонов", fname, n_rows)
    order = sorted(range(len(starts)), key=lambda i: (starts[i], ends[i]))
    starts = [starts[i] for i in order]
    ends = [ends[i] for i in order]
    meta = [meta[i] for i in order]
    return NnkIndex(starts, ends, meta, time.time())


def load_or_build(nnk_dir: Path, idx_path: Path) -> NnkIndex:
    """Загрузка индекса из pickle; при отсутствии/проблеме — парсинг CSV и построение."""
    if idx_path.exists() and all((nnk_dir / f).exists() for f in CSV_FILES):
        if idx_path.stat().st_mtime >= max((nnk_dir / f).stat().st_mtime for f in CSV_FILES):
            try:
                with idx_path.open("rb") as fh:
                    idx = pickle.load(fh)
                if isinstance(idx, NnkIndex):
                    LOGGER.info("Индекс НДТ загружен из %s (%d диапазонов)", idx_path.name, len(idx.starts))
                    return idx
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("Не удалось прочитать %s: %s — перестраиваю", idx_path, exc)
    t0 = time.monotonic()
    _copy_csvs(nnk_dir)
    idx = _parse_all(nnk_dir)
    tmp = idx_path.with_suffix(".tmp")
    with tmp.open("wb") as fh:
        pickle.dump(idx, fh, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(idx_path)
    LOGGER.info("Индекс НДТ построен за %.1f с (%d диапазонов)", time.monotonic() - t0, len(idx.starts))
    return idx


def lookup(index: NnkIndex, phone11: str) -> NnkMatch | None:
    """phone11 — нормализованный 11-значный номер 7XXXXXXXXXX."""
    if not phone11.startswith("7") or len(phone11) != 11:
        return None
    return index.lookup10(phone11[1:])
