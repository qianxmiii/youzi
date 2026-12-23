"""按转运日比较同渠道、同计费重区间的人民币运费单价。"""
import json
from bisect import bisect_right
from collections import defaultdict, deque
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from itertools import groupby
from statistics import median

from pydantic import BaseModel, Field, field_validator

from ..db.app_settings_table import get_setting
from ..db.tracking_freshness import fcl_only_filter_sql

KEY = "shipment_profit.freight_comparison"


class FreightConfig(BaseModel):
    enabled: bool = True
    days: int = Field(30, ge=1, le=365)
    minimum: int = Field(5, ge=1, le=10000)
    rise: float = Field(15, gt=0, le=1000, allow_inf_nan=False)
    breaks: list[int] = Field(default_factory=lambda: [100, 300, 500, 1000], min_length=1, max_length=30)

    @field_validator("breaks")
    @classmethod
    def validate_breaks(cls, values):
        if min(values) <= 0 or len(set(values)) != len(values):
            raise ValueError("计费重分界点须为不重复的正整数")
        return sorted(values)


def read_freight_config(conn):
    raw = get_setting(conn, KEY)
    return FreightConfig.model_validate_json(raw) if raw else FreightConfig()


def unit_price(items, weight):
    freight = [item for item in items if item.get("expenseNameCh") == "运费"]
    if len(freight) != 1 or freight[0].get("currency") not in ("1", "CNY"):
        return None
    try:
        price, quantity, amount = (Decimal(str(freight[0].get(k))) for k in ("price", "quantity", "totalPrice"))
        if not all(v.is_finite() and 0 < v < Decimal("1e20") for v in (price, quantity, amount)):
            return None
        if quantity == weight and abs(price * quantity - amount) <= Decimal("0.01"):
            return price
    except InvalidOperation:
        pass
    return None


def previous_rows(conn, start, days):
    lcl, params = fcl_only_filter_sql(include_fcl=False)
    first = date.fromordinal(max(1, start.toordinal() - days))
    return conn.execute(f"""
        SELECT s.transit_time AS transitTime, s.charged_weight AS weight, s.channel_code AS channelCode,
               s.country_code AS country, e.items AS expenseItems, e.state AS expenseState
        FROM shipments s JOIN shipment_expense_details e ON e.waybill_id=s.waybill_id
        LEFT JOIN channel_codes c ON c.code=s.channel_code
        WHERE s.transit_time >= ? AND s.transit_time < ? AND e.state='ok' AND e.error IS NULL
          AND UPPER(TRIM(COALESCE(s.status_code,''))) NOT IN ('4','CANCELLED','CANCELED','已取消')
          AND COALESCE(c.name_zh,'') <> '整柜' AND {lcl}
        ORDER BY s.transit_time
    """, (first.isoformat(), start.isoformat(), *params)).fetchall()


def comparisons(history, records, config):
    """同日先比较再入样，结果与查询起始日期及前端筛选无关。"""
    samples = defaultdict(deque)
    result = {}
    breaks = config.breaks
    limit = Decimal(str(config.rise))
    window = timedelta(days=config.days)
    for current, source in ((False, history), (True, reversed(records))):
        for text, group in groupby(source, key=lambda row: row["transitTime"][:10]):
            day = date.fromisoformat(text)
            pending = []
            stats = {}
            for row in group:
                channel = (row["channelCode"] or "").strip()
                country = (row["country"] or "").strip().upper()
                if not country or not channel or row["expenseState"] != "ok" or not (row["weight"] or 0) > 0:
                    continue
                weight = Decimal(str(row["weight"]))
                price = unit_price(json.loads(row["expenseItems"] or "[]"), weight)
                if price is None:
                    continue
                index = bisect_right(breaks, weight)
                key = (channel, country, index)
                bucket = samples[key]
                pending.append((bucket, price))
                if not current:
                    continue
                if key not in stats:
                    while bucket and day - bucket[0][0] > window:
                        bucket.popleft()
                    stats[key] = median([v for _, v in bucket]) if len(bucket) >= config.minimum else None
                base = stats[key]
                change = (price - base) * 100 / base if base else None
                low = breaks[index - 1] if index else 0
                band = f"{low}–<{breaks[index]} kg" if index < len(breaks) else f"≥{low} kg"
                result[row["id"]] = dict(price=price, band=band, samples=len(bucket), median=base,
                    change=change.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if base else None,
                    alert=change is not None and change >= limit)
            for bucket, price in pending:
                bucket.append((day, price))
    return result
