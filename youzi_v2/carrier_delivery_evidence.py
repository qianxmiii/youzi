"""从承运商明确的送达原文识别目的地当地签收日期。"""

from __future__ import annotations

import re
from datetime import date, time, timedelta
from typing import Iterable, Mapping

from .db.datetime_util import normalize_tracking_time
from .tracking_time_parser import ParsedTimeCandidate

_DELIVERED = re.compile(r"已签收|已完成派送|派送已完成|派送完成|全部签收|全部完成派送|完成派送")
_UNCERTAIN = re.compile(
    r"预计|计划|预估|尚未|未签收|未完成|未派送|未能|未成功|没有|并非|待签收|未全部|"
    r"未有|未确认|待确认|疑似|如已|如果|是否|能否|请确认|显示错误|更正为未|撤销签收|签收失败|签收异常|"
    r"待完成|将(?:于|在|完成)|拟(?:于|在)|有望|争取|确保|需要|务必|(?:完成派送|派送完成)后"
)
_WITHDRAWN = re.compile(r"尚未全部|未全部|未全数|撤销签收|签收状态有误|误签|签收失败|签收异常")
_PARTIAL = re.compile(r"部分|单件|单箱|子单|包裹|第\s*\d+\s*[件箱]|(?:\d+)\s*[/／]\s*(?:\d+)\s*[件箱]")
_WHOLE_SHIPMENT = re.compile(r"整票|全票|全数|全部包裹|所有包裹|(?:已)?全部(?:已)?(?:签收|完成派送)")
_CLAUSE = re.compile(r"[，,；;。！!\n]+|(?<=[？?])")
_DATE = re.compile(
    r"(?<![A-Za-z0-9/\-])(?:(?P<year>\d{4})(?:[-/]|年))?"
    r"(?P<month>\d{1,2})(?:[-/]|月)(?P<day>\d{1,2})日?"
    r"(?:[ T]+(?P<hour>\d{1,2}):(?P<minute>\d{2})(?::(?P<second>\d{2}))?)?"
    r"(?![A-Za-z0-9/\-])"
)


def _local_date(match: re.Match[str], event_date: date | None) -> date | None:
    year, month, day = match.group("year", "month", "day")
    if not year and event_date is None:
        return None
    if year:
        years: Iterable[int] = (int(year),)
    elif event_date is not None:
        years = range(event_date.year - 1, event_date.year + 2)
    else:
        return None
    dates = []
    for value in years:
        try:
            dates.append(date(value, int(month), int(day)))
        except ValueError:
            continue
    if event_date is None:
        return dates[0] if dates else None
    plausible = [
        value for value in dates
        if value <= event_date + timedelta(days=1)
        and (year or (event_date - value).days <= 183)
    ]
    return min(plausible, key=lambda value: abs(value - event_date), default=None)


def _recorded_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(normalize_tracking_time(value)[:10])
    except ValueError:
        return None


def carrier_delivery_candidates(
    rows: Iterable[Mapping[str, str]],
    *,
    multiple_tracking_numbers: bool,
    expected_delivery_time: str | None = None,
) -> list[ParsedTimeCandidate]:
    """按轨迹时间倒序返回去重后的整票签收日期及原文。"""
    candidates: dict[date, ParsedTimeCandidate] = {}
    expected_date = _recorded_date(expected_delivery_time)
    latest_match = None
    for index, row in enumerate(rows):
        text = row["tracking_desc"]
        partial = _PARTIAL.search(text.replace("所有包裹", "").replace("全部包裹", ""))
        if partial or _WITHDRAWN.search(text):
            continue
        event_date = _recorded_date(row["tracking_time"])
        normalized_text = re.sub(r"-{2,}", " ", text)
        can_use_event_date = (
            index == 0 and event_date is not None and event_date == expected_date
            and not _DATE.search(normalized_text) and not _UNCERTAIN.search(normalized_text)
        )
        for clause in _CLAUSE.split(normalized_text):
            completion = _DELIVERED.search(clause)
            if not completion or clause.endswith(("？", "?")) or _UNCERTAIN.search(clause):
                continue
            if multiple_tracking_numbers and not _WHOLE_SHIPMENT.search(clause):
                continue
            dates = list(_DATE.finditer(clause))
            if can_use_event_date:
                latest_match = ParsedTimeCandidate(
                    "signed_time", event_date.isoformat(), row["id"], row["tracking_time"], text,
                )
            if len(dates) != 1:
                continue
            date_match = dates[0]
            gap_start = min(date_match.end(), completion.end())
            gap_end = max(date_match.start(), completion.start())
            between = clause[gap_start:gap_end]
            if len(between.strip()) > 18 or re.search(r"离港|到港|发货|入库|出库|创建|揽收|提货", between):
                continue
            signed_date = _local_date(date_match, event_date)
            if signed_date is None:
                continue
            value = signed_date.isoformat()
            hour, minute, second = date_match.group("hour", "minute", "second")
            if hour is not None:
                try:
                    clock = time(int(hour), int(minute), int(second or "0"))
                except ValueError:
                    continue
                value = f"{value} {clock.isoformat()}"
            candidates.setdefault(signed_date, ParsedTimeCandidate(
                "signed_time", value, row["id"], row["tracking_time"], text,
            ))
    if latest_match is not None and expected_date is not None:
        candidates.setdefault(expected_date, latest_match)
    return list(candidates.values())
