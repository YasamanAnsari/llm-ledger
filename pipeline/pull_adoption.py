"""Two outside measures of AI use that are published by country or by
vendor, never by model: data/observations/adoption_observations.csv.

Microsoft's AI Diffusion data (github.com/microsoft/ai-diffusion-report,
MIT) states, for each economy and report period, the share of working-age
people who used a generative AI product. Every `AI_Diffusion_*.csv` under
the repository's `data/` folder is read.

Ramp's AI Index (ramp.com/data/ai-index) states, for US businesses on
Ramp, the share paying for AI each month (overall, by vendor, sector and
firm size) and each vendor's share of token spending and token volume in
one week. Ramp lets anyone use its public data when it is represented
accurately and Ramp is cited. The page prints only the latest period and
the one before it, so each run adds what it sees to the rows already on
file; a period Ramp restates is overwritten. A row whose figures did not
change keeps its `observed_on`, so a daily run changes the file only when
a publisher adds or restates a period.

Values, labels and period names are copied as published. Nothing is
estimated: a label or a value in a form this script does not know stops
the run.

Usage:
    python pipeline/pull_adoption.py
"""

from __future__ import annotations

import calendar
import csv
import io
import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import requests

import fetch
import schema

MICROSOFT = "microsoft_ai_diffusion"
MICROSOFT_REPO = "microsoft/ai-diffusion-report"
MICROSOFT_LISTING = f"https://api.github.com/repos/{MICROSOFT_REPO}/contents/data"
MICROSOFT_FILE = re.compile(r"AI_Diffusion_.*\.csv")
MICROSOFT_COLUMN = re.compile(r"(H[12]|Q[1-4]) (\d{4}) (AI Diffusion)")
# First and last month of each half or quarter.
SPANS = {"H1": (1, 6), "H2": (7, 12), "Q1": (1, 3), "Q2": (4, 6), "Q3": (7, 9), "Q4": (10, 12)}

RAMP = "ramp_ai_index"
RAMP_URL = "https://ramp.com/data/ai-index"
# Ramp's vendor names -> ledger org ids. Any other subject (a sector, a firm
# size, a vendor the ledger does not hold) keeps a blank developer_org_id.
RAMP_VENDORS = {"Anthropic": "anthropic", "OpenAI": "openai", "xAI": "xai", "Google": "google",
                "DeepSeek": "deepseek", "Mistral AI": "mistral"}


def _month_span(year: int, first_month: int, last_month: int) -> tuple:
    return (date(year, first_month, 1),
            date(year, last_month, calendar.monthrange(year, last_month)[1]))


def microsoft_rows(raw: bytes, url: str, observed_on: str) -> list:
    """One row per economy and period of an AI Diffusion file. Microsoft
    saves the file in Mac Roman (the byte 0x9F in "Türkiye")."""
    rows = []
    for record in csv.DictReader(io.StringIO(raw.decode("mac_roman"), newline="")):
        economy = record.pop("Economy")
        for column, stated in record.items():
            match = MICROSOFT_COLUMN.fullmatch(column)
            if not match:
                raise ValueError(f"{MICROSOFT}: unexpected column {column!r} in {url}")
            half_or_quarter, year, metric = match.groups()
            start, end = _month_span(int(year), *SPANS[half_or_quarter])
            value, unit = _value(stated)
            rows.append({"source": MICROSOFT, "metric": metric, "subject": economy,
                         "period": f"{half_or_quarter} {year}", "period_start": str(start),
                         "period_end": str(end), "value": value, "unit": unit,
                         "observed_on": observed_on, "source_url": url})
    return rows


class _Tables(HTMLParser):
    """Every <table> of a page as a list of rows of cell texts."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list = []
        self._cell: list | None = None

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self.tables[-1].append([])
        elif tag in ("td", "th") and self.tables and self.tables[-1]:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None:
            self.tables[-1][-1].append("".join(self._cell).strip())
            self._cell = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _value(stated: str) -> tuple:
    """('56.8', 'percent') for '56.8%', ('10130.35', 'usd') for '$10,130.35'."""
    text = stated.strip()
    number = text.strip("$%").replace(",", "")
    if not re.fullmatch(r"\d+(\.\d+)?", number) or text.startswith("$") == text.endswith("%"):
        raise ValueError(f"value {stated!r} is neither a percentage nor a dollar amount")
    return number, "percent" if text.endswith("%") else "usd"


def _ramp_period(header: str) -> tuple:
    """(start, end) of a column header: 'Oct 2026' is that month, 'Week
    ending Nov 27, 2026' the seven days up to that day."""
    if header.startswith("Week ending "):
        end = datetime.strptime(header.removeprefix("Week ending "), "%b %d, %Y").date()
        return end - timedelta(days=6), end
    month = datetime.strptime(header, "%b %Y")
    return _month_span(month.year, month.month, month.month)


def ramp_rows(html: str, observed_on: str) -> list:
    """One row per metric line and period of the page's summary tables
    ('Metric', two periods, 'Change'). A line reads 'metric: subject'."""
    parser = _Tables()
    parser.feed(html)
    tables = [t for t in parser.tables if t and t[0] and t[0][0] == "Metric" and t[0][-1] == "Change"]
    if not tables:
        raise ValueError(f"{RAMP}: no 'Metric ... Change' table on {RAMP_URL}")
    rows = []
    for header, *lines in tables:
        periods = [(label, *_ramp_period(label)) for label in header[1:-1]]
        for label, *cells in lines:
            metric, _, subject = label.partition(": ")
            for (period, start, end), stated in zip(periods, cells):
                value, unit = _value(stated)
                rows.append({"source": RAMP, "metric": metric, "subject": subject,
                             "developer_org_id": RAMP_VENDORS.get(subject, ""), "period": period,
                             "period_start": str(start), "period_end": str(end), "value": value,
                             "unit": unit, "observed_on": observed_on, "source_url": RAMP_URL})
    return rows


def merged(existing: list, pulled: list) -> list:
    """Rows on file with this run's rows laid over them, by primary key;
    of two pulled rows with one key the later wins. A pulled row that
    states what the row on file states leaves that row as it is, with the
    day it was first read."""
    def stated(row: dict) -> tuple:
        return tuple(row.get(c, "") for c in schema.ADOPTION_OBSERVATIONS.columns if c != "observed_on")

    by_key = {tuple(r.get(c, "") for c in schema.ADOPTION_OBSERVATIONS.pk): r for r in existing}
    for row in pulled:
        key = tuple(row.get(c, "") for c in schema.ADOPTION_OBSERVATIONS.pk)
        if key not in by_key or stated(by_key[key]) != stated(row):
            by_key[key] = row
    return list(by_key.values())


def pull_microsoft(today: str) -> list:
    """Rows of every AI Diffusion file in Microsoft's repository."""
    token = os.environ.get("GITHUB_TOKEN", "")
    listing = json.loads(fetch.get_bytes(
        MICROSOFT_LISTING, headers={"Authorization": f"Bearer {token}"} if token else None))
    files = sorted(f["name"] for f in listing if MICROSOFT_FILE.fullmatch(f["name"]))
    if not files:
        raise ValueError(f"no AI_Diffusion_*.csv under {MICROSOFT_LISTING}")
    per_file = []
    for name in files:
        url = f"https://raw.githubusercontent.com/{MICROSOFT_REPO}/main/data/{name}"
        raw = fetch.get_bytes(url)
        schema.write_snapshot(MICROSOFT, name, raw, url)
        per_file.append(microsoft_rows(raw, url, today))
    # The file that reaches the latest period goes last, so its restated
    # figures for earlier periods replace an older file's.
    per_file.sort(key=lambda rows: max(r["period_end"] for r in rows))
    print(f"{MICROSOFT}: read {', '.join(files)}")
    return [r for rows in per_file for r in rows]


def pull_ramp(today: str) -> list:
    """Rows of the summary tables on Ramp's AI Index page."""
    page = fetch.get_bytes(RAMP_URL)
    schema.write_snapshot(RAMP, "ai-index.html", page, RAMP_URL)
    rows = ramp_rows(page.decode("utf-8"), today)
    print(f"{RAMP}: periods {sorted({r['period'] for r in rows})}")
    return rows


def main() -> int:
    today = schema.today_utc()
    path = schema.OBSERVATIONS_DIR / schema.ADOPTION_OBSERVATIONS.filename
    existing = schema.read_table(schema.ADOPTION_OBSERVATIONS, schema.OBSERVATIONS_DIR) if path.exists() else []
    rows, failed = existing, []
    # Each source is pulled and kept on its own: one that is down or has
    # changed its layout must not cost the other its rows.
    for source, pull in ((MICROSOFT, pull_microsoft), (RAMP, pull_ramp)):
        try:
            pulled = pull(today)
        except (requests.RequestException, ValueError) as exc:
            print(f"{source}: pull failed: {exc}")
            failed.append(source)
            continue
        rows = merged(rows, pulled)
        print(f"{source}: {len(pulled)} rows")
    schema.write_table(schema.ADOPTION_OBSERVATIONS, rows, schema.OBSERVATIONS_DIR)
    print(f"adoption_observations: {len(rows)} rows ({len(rows) - len(existing)} new)")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
