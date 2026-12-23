"""在途运单转单号补录。只提交预览过且远端仍缺少的号码。"""
import re
from collections import Counter

from ..db.shipment_tracking_numbers_repository import ShipmentTrackingNumbersRepository
from ..db.tracking_logs_repository import TrackingLogsRepository
from ..last_mile_tracking import (
    carrier_hint_to_express_code, expand_conwest_tracking_numbers,
    express_code_to_carrier_hint, normalize_last_mile_tracking_number,
)
from .dps_waybill_route_info import query_waybill_route_info
from .shipment_route_add import add_routes
from .shipment_dps_route_status_sync import sync_route_status_by_waybill_ids

LABELS = {"ups": "UPS", "fedex": "FedEx", "usps": "USPS", "dpd": "DPD UK", "dhl": "DHL", "conwest": "Conwest"}
OTHER = re.compile(r"\b(?:UPS|USPS|FEDEX|DHL|DPD(?: UK)?|CONWEST|CWE|TRACKING(?: NUMBER| NO)?)\s*[:#：-]?\s*([A-Z0-9-]{8,40})\b")


def clean(value):
    return "".join((value or "").upper().split())


def split_route_numbers(raw):
    # 先拆分整票中的多个号码，再处理单个号码内的空格。
    result = {}
    for part in re.split(r"[\r\n\t,，;；]+| {2,}", (raw or "").strip()):
        number, hint = normalize_last_mile_tracking_number(part)
        chunks = number.split()
        if len(chunks) > 1 and all(re.fullmatch(r"[A-Za-z0-9-]{8,50}", c) for c in chunks):
            for chunk in chunks:
                value, carrier = normalize_last_mile_tracking_number(chunk)
                result.setdefault(clean(value), carrier or hint)
        elif number:
            result.setdefault(clean(number), hint)
    return result


def classify(row, children, descriptions):
    mains = split_route_numbers(row.get("trackingNumber"))
    if row.get("statusCode") not in ("2", "IN_TRANSIT") or row.get("routeStatus") == "TRACK_SIGNED":
        return "skip", "非在途或已签收"
    if not mains or not row.get("waybillId"):
        return "skip", "缺少转单号或 DPS 运单 ID"
    numbers = mains.copy()
    for child in children:
        main = clean(child["mainTrackingNumber"])
        if main in mains:
            numbers.setdefault(clean(child["trackingNumber"]), mains[main])
    if any(not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{4,49}", n) for n in numbers):
        return "skip", "转单号格式需核对"
    missing = set(numbers)
    conflicts = set()
    for desc in descriptions:
        text = (desc or "").upper().strip()
        text = re.sub(r"\b(UPS|USPS|DHL|FEDEX|CWE|DPD)(?=1Z|\d)", r"\1 ", text)
        for n in numbers:
            if re.search(r"(?<![A-Z0-9])" + r"\s*".join(map(re.escape, n)) + r"(?![A-Z0-9])", text):
                missing.discard(n)
        candidates = OTHER.findall(text)
        if re.fullmatch(r"[A-Z0-9]{8,40}", text):
            candidates.append(text)
        for candidate in candidates:
            if any(c.isdigit() for c in candidate) and candidate not in numbers and not any(
                    n.startswith(candidate) and n in clean(text) for n in numbers):
                conflicts.add(candidate)
    if not missing:
        return "skip", "路由已包含转单号"
    if conflicts:
        return "conflict", "路由已有其他号码 " + "、".join(sorted(conflicts))
    carrier = express_code_to_carrier_hint(row.get("expressCode"))
    lines = []
    previous = None
    for n, hint in numbers.items():
        if n in missing:
            label = LABELS.get(carrier or hint, "")
            lines.append(n if label == previous else f"{label} {n}".strip())
            previous = label
    desc = "\n".join(lines)
    if len(desc) > 2000:
        return "skip", "号码过多，请分批手动处理"
    return "ready", desc


def preview(db, row):
    sn = row["shipmentNo"]
    children = ShipmentTrackingNumbersRepository(db).list_by_shipment_no(sn)
    descriptions = [d for _, d in TrackingLogsRepository(db).list_tracking_pairs(sn)]
    status, text = classify(row, children, descriptions)
    return {"id": row["id"], "shipmentNo": sn, "number": "\n".join(split_route_numbers(row.get("trackingNumber"))),
            "status": status, "text": text}


def parse_express_number(raw):
    number, hint = normalize_last_mile_tracking_number(raw)
    number = number.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{4,49}", number):
        raise ValueError("请填写一个有效转单号")
    return number, carrier_hint_to_express_code(hint)


def preview_fills(repo, text):
    lines = [line.strip().rstrip("\\").strip() for line in text.splitlines() if line.strip()]
    if not 1 <= len(lines) <= 50:
        raise ValueError("每次请填写 1 至 50 行")
    entries = []
    for line in lines:
        fields = re.split(r"\s*[=＝]\s*|\s+", line, maxsplit=1)
        sn = fields[0].upper()
        raw = fields[1].strip() if len(fields) == 2 else ""
        entry = dict(shipmentNo=sn, raw=raw, id="", number=raw, status="invalid", text="")
        entries.append(entry)
        if not sn or not raw or len(raw) > 80:
            entry["text"] = "请按 运单号 = 转单号 填写"
            continue
        try:
            number, express = parse_express_number(raw)
        except ValueError as exc:
            entry["text"] = str(exc)
            continue
        entry.update(number=number, express=express)
    shipments = Counter(e["shipmentNo"] for e in entries)
    numbers = Counter(e["number"] for e in entries if "express" in e)
    for entry in entries:
        sn = entry["shipmentNo"]
        if "express" not in entry:
            continue
        if shipments[sn] > 1 or numbers[entry["number"]] > 1:
            entry.update(status="conflict", text="输入中运单号或转单号重复")
            continue
        row = repo.get_by_shipment_no(sn)
        if not row:
            entry.update(text="运单不存在")
            continue
        entry.update(id=row["id"], original=row.get("trackingNumber"))
        if row.get("trackingNumber"):
            same = clean(row["trackingNumber"]) == entry["number"]
            entry.update(status="skip" if same else "conflict", text="已填写" if same else "已有不同号码")
            continue
        if not row.get("missingExpressNumber"):
            entry.update(status="skip", text="不属于在途快递派缺号运单")
            continue
        if row.get("expressCode") and entry["express"] and express_code_to_carrier_hint(row["expressCode"]) != express_code_to_carrier_hint(entry["express"]):
            entry.update(status="conflict", text="与已有尾程快递不一致")
            continue
        candidate = dict(row, trackingNumber=entry["number"], expressCode=row.get("expressCode") or entry["express"])
        children = [
            {"mainTrackingNumber": entry["number"], "trackingNumber": n}
            for n in expand_conwest_tracking_numbers(entry["number"], row.get("ctns"))
        ]
        descriptions = [d for _, d in TrackingLogsRepository(repo._database).list_tracking_pairs(sn)]
        state, detail = classify(candidate, children, descriptions)
        if state == "conflict":
            entry.update(status="conflict", text=detail)
        else:
            entry.update(status="ready", localOnly=state == "skip", text=detail)
    return entries


def pending_ids(db):
    with db.lock:
        rows = db.conn.execute("""SELECT id, shipment_no AS shipmentNo, status_code AS statusCode,
            route_status AS routeStatus, tracking_number AS trackingNumber, waybill_id AS waybillId,
            express_code AS expressCode FROM shipments WHERE status_code IN ('2','IN_TRANSIT')
            AND TRIM(COALESCE(tracking_number,'')) <> ''""").fetchall()
        return [r["id"] for r in rows if preview(db, dict(r))["status"] in ("ready", "conflict")]


def validate_customer_text(text, preview_text):
    if not text.strip() or len(text) > 2000:
        raise ValueError("客户可见内容须为 1 至 2000 个字符")
    if text == preview_text:
        return
    numbers = {line.split()[-1] for line in preview_text.splitlines() if line.strip()}
    upper = text.upper()
    for number in numbers:
        if not re.search(r"(?<![A-Z0-9-])" + re.escape(number) + r"(?![A-Z0-9-])", upper):
            raise ValueError("请保留本票待补录的完整转单号")
    if any(n not in numbers and not re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", n) and any(c.isdigit() for c in n)
           for n in re.findall(r"(?<![A-Z0-9-])[A-Z0-9-]{8,50}(?![A-Z0-9-])", upper)):
        raise ValueError("客户可见内容中存在其他疑似转单号，请核对")


def publish(repo, path, item_id, expected, text, node_time, preview_text=None):
    preview_text = text if preview_text is None else preview_text
    validate_customer_text(text, preview_text)
    row = repo.get_by_id(item_id)
    if not row or row["shipmentNo"] != expected:
        raise ValueError("运单已变化，请重新预览")
    def verify(current):
        if current["waybillId"] != row["waybillId"]:
            raise ValueError("运单 ID 已变化，请重新预览")
        local = preview(repo._database, current)
        if local["status"] != "ready" or local["text"] != preview_text:
            raise ValueError("本地号码或路由已变化，请重新预览")
        try:
            nodes = query_waybill_route_info(path, current["waybillId"])
        except Exception as exc:
            raise ValueError("DPS 路由核对失败，未提交") from exc
        if any(not str(n.get("nodeDesc") or "").strip() for n in nodes):
            raise ValueError("DPS 路由内容不完整，未提交")
        if any(str(n.get("status")) == "601" for n in nodes):
            raise ValueError("DPS 已签收，已跳过")
        children = ShipmentTrackingNumbersRepository(repo._database).list_by_shipment_no(expected)
        state, detail = classify(current, children, [n.get("nodeDesc") for n in nodes])
        if state != "ready" or detail != preview_text:
            return detail if state != "ready" else "远端号码已变化，请重新预览"
        return None

    result = add_routes(repo, path, [item_id], node_time, None, text, "100",
                        verify_tracking=verify)["items"][0]
    if result["status"] in ("success", "skipped", "unknown"):
        try:
            sync = sync_route_status_by_waybill_ids(repo, path, [expected])
            if sync["failed"] or sync["empty"] or sync["missingWaybillId"]:
                raise ValueError()
            if result["status"] == "success":
                logs = TrackingLogsRepository(repo._database).list_tracking_pairs(expected)
                if not any(clean(d) == clean(text) for _, d in logs):
                    result.update(status="unknown", message="DPS 已受理，尚未读到新增节点，请勿重复提交")
        except Exception:
            if result["status"] == "success":
                result["status"] = "unknown"
            result["message"] += "，回读失败，请更新内部路由核对"
    return result
