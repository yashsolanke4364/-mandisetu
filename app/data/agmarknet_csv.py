"""Load the bundled, dated AGMARKNET CSV without inventing market locations."""

from __future__ import annotations

import csv
import math
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from app.domain.models import AgmarknetSnapshotPrice, Commodity
from app.logging_setup import get_logger

logger = get_logger(__name__)

SNAPSHOT_FILENAME = "agmarknet_2026-12-09.csv"

_REQUIRED_COLUMNS = {
    "State",
    "District",
    "Market",
    "Commodity",
    "Variety",
    "Grade",
    "Arrival_Date",
    "Min_x0020_Price",
    "Max_x0020_Price",
    "Modal_x0020_Price",
}

_COMMODITY_ALIASES = {
    "bengalgramgramwhole": "chana",
    "redgramarharturwhole": "tur",
    "soyabean": "soybean",
    "paddybasmati": "paddy",
    "paddycommon": "paddy",
    "paddyfinesuperfinegradea": "paddy",
}


def _normalise(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def load_agmarknet_snapshot(
    path: Path, commodities: tuple[Commodity, ...]
) -> tuple[AgmarknetSnapshotPrice, ...]:
    """Parse supported crop records and retain only the latest report date."""
    commodity_ids = {commodity.id for commodity in commodities}
    by_name = {_normalise(commodity.name_en): commodity.id for commodity in commodities}
    by_name.update(
        {
            alias: commodity_id
            for alias, commodity_id in _COMMODITY_ALIASES.items()
            if commodity_id in commodity_ids
        }
    )

    parsed: list[AgmarknetSnapshotPrice] = []
    skipped: Counter[str] = Counter()
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = _REQUIRED_COLUMNS.difference(reader.fieldnames or ())
        if missing:
            raise ValueError(f"AGMARKNET CSV is missing required columns: {', '.join(sorted(missing))}")

        for line_number, row in enumerate(reader, start=2):
            commodity_id = by_name.get(_normalise(row.get("Commodity", "")))
            if commodity_id is None:
                skipped["unsupported_commodity"] += 1
                continue
            try:
                min_price = _parse_price(row["Min_x0020_Price"])
                max_price = _parse_price(row["Max_x0020_Price"])
                modal_price = _parse_price(row["Modal_x0020_Price"])
                reported_on = datetime.strptime(row["Arrival_Date"].strip(), "%d/%m/%Y").date()
                record = AgmarknetSnapshotPrice(
                    state=row["State"].strip(),
                    district=row["District"].strip(),
                    market=row["Market"].strip(),
                    commodity_id=commodity_id,
                    variety=row["Variety"].strip() or "Not specified",
                    grade=row["Grade"].strip(),
                    min_price=min_price,
                    modal_price=modal_price,
                    max_price=max_price,
                    reported_on=reported_on,
                )
            except (KeyError, ValueError) as exc:
                skipped["invalid_record"] += 1
                logger.warning(
                    "agmarknet_csv_row_skipped",
                    extra={"event": {"line": line_number, "reason": type(exc).__name__}},
                )
                continue
            parsed.append(record)

    if not parsed:
        raise ValueError("AGMARKNET CSV contains no valid rows for supported commodities.")

    latest_date = max(record.reported_on for record in parsed)
    latest_rows = tuple(record for record in parsed if record.reported_on == latest_date)
    logger.info(
        "agmarknet_csv_loaded",
        extra={
            "event": {
                "rows": len(latest_rows),
                "commodities": len({record.commodity_id for record in latest_rows}),
                "data_as_of": latest_date.isoformat(),
                "skipped": dict(skipped),
            }
        },
    )
    return latest_rows


def _parse_price(value: str) -> float:
    price = float(value.strip().replace(",", ""))
    if not math.isfinite(price) or price < 0:
        raise ValueError("price must be a finite non-negative number")
    return price
