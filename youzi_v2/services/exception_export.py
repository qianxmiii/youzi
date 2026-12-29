"""异常跟踪导出，仅包含适合在列表共享的字段。"""
from io import BytesIO

from fastapi import Response
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter


LEVELS = {"severe_overdue": "主要关注", "overdue": "次要关注", "warning_soon": "观察中"}
STATUSES = {"open": "待处理", "acknowledged": "已跟进", "converted": "已转异常",
            "resolved": "已解决", "ignored": "已忽略", "processing": "处理中",
            "needs_action": "待我处理", "waiting_customer": "待客户回复"}


def exception_country_names(dict_repo, code_tables_repo) -> dict[str, str]:
    names = {row["code"].strip().upper(): row["value"].strip()
             for row in dict_repo.list_by_type("country_code") if row["value"].strip()}
    active = code_tables_repo.list_rows("country_codes", active_only=True, limit=500)["items"]
    names.update({row["code"].strip().upper(): row["nameZh"].strip()
                  for row in active if (row.get("nameZh") or "").strip()})
    return names


def exception_workbook(items, *, country_names: dict[str, str], manual=False):
    book = Workbook()
    sheet = book.active
    sheet.title = "人工异常" if manual else "运输关注"
    common = ["运单号", "国家", "客户", "渠道"]
    if manual:
        sheet.append(common + ["异常类型", "异常开始时间", "持续天数", "运输天数", "内部轨迹未更新天数",
                               "跟进状态", "等待事项", "下次跟进", "今日需跟进"])
    else:
        sheet.append(common + ["关注级别", "关注原因", "明细状态", "入库时间", "实际离港", "实际到港",
                               "运输天数", "超期天数", "最新内部轨迹时间", "最新内部轨迹", "跟进状态",
                               "跟进次数", "最后跟进时间", "备注"])
    for r in items:
        code = (r.get("country_code" if manual else "countryCode") or "").strip()
        country = country_names.get(code.upper(), code)
        if manual:
            values = [r["shipment_no"], country, r.get("customer"),
                      r.get("channel_name_zh") or r.get("channel_code"), r.get("exception_name_zh"),
                      r.get("exception_opened_time"), r.get("daysOpen"), r.get("transportDays"),
                      r.get("trackingDays"), STATUSES.get(r["followupStatus"], "处理中"),
                      r.get("waitingFor"), r.get("nextFollowup"), "是" if r["followupDue"] else "否"]
        else:
            values = [r["shipmentNo"], country, r.get("customer"),
                      r.get("channelNameZh") or r.get("channelCode"), LEVELS.get(r["riskLevel"]),
                      "、".join(r.get("alertTypeLabels") or []), r.get("routeNameZh") or r.get("routeStatus"),
                      r.get("warehouseEntryTime"), r.get("atd"), r.get("ata"), r.get("daysInTransit"),
                      r.get("overdueDays"), r.get("latestTrackingTime"), r.get("latestTrackingDesc"),
                      STATUSES.get(r["status"], r["status"]), r.get("followUpCount"),
                      r.get("lastFollowUpTime"), r.get("note")]
        sheet.append(values)
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = sheet.dimensions
    for col, cell in enumerate(sheet[1], 1):
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = PatternFill("solid", fgColor="5545A5")
        sheet.column_dimensions[get_column_letter(col)].width = {
            "运单号": 24, "国家": 18, "渠道": 26, "关注原因": 38, "等待事项": 36,
            "最新内部轨迹": 56, "备注": 36,
        }.get(cell.value, 22)
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    output = BytesIO()
    book.save(output)
    return Response(output.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename=exceptions.xlsx"})
