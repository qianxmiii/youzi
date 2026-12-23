from fastapi import APIRouter

from ..context import *
from ..db.app_settings_table import get_setting
from ..services.expense_types import LAST_SYNC, sync_expense_types

from ..db.tracking_freshness import FCL_CARRIER_NAME_ZH
from ..services.carrier_vendors import build_vendor_maps, load_vendors_config, resolve_vendor_for_row

router = APIRouter()


def _add_vendor_status(items):
    try:
        vendors = build_vendor_maps(load_vendors_config(LOGISTICS_CONFIG_PATH))
    except (OSError, ValueError, TypeError, AttributeError):
        vendors = None
    for row in items:
        code = row["code"]
        if FCL_CARRIER_NAME_ZH in (code, row["nameZh"]):
            status = "skipped"
        elif vendors is None:
            status = "unknown"
        else:
            vendor = resolve_vendor_for_row(
                {"carrier_code": code}, *vendors,
                code_to_carrier_id={code: row.get("carrierId") or ""},
            )
            status = "matched" if vendor else "missing"
        row["vendorStatus"] = status


@router.get("/api/v1/admin/code-tables/{table_name}/references/shipments")
def list_reference_shipments(table_name: str, code: str, ambiguous: bool = False,
                             limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    try:
        return code_tables_repo.references(table_name, code, ambiguous, limit, offset)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/api/v1/admin/code-tables/{table_name}/active")
def set_code_active(table_name: str, code: str, active: bool):
    try:
        found = code_tables_repo.set_active(table_name, code, active)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not found:
        raise HTTPException(status_code=404, detail="记录不存在")
    return {"isActive": active}


@router.get("/api/v1/admin/code-tables")
def list_code_table_types():
    from ..db.code_tables_repository import list_table_meta as _list_table_meta

    return {"tables": _list_table_meta()}

@router.post("/api/v1/admin/code-tables/expense_type_codes/sync")
def sync_expense_type_codes():
    try:
        return sync_expense_types(code_tables_repo._database, LOGISTICS_CONFIG_PATH, force=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/v1/admin/code-tables/{table_name}")
def list_code_table_rows(
    table_name: str,
    include_references: bool = Query(False, alias="includeReferences"),
    search: str | None = None,
    active_only: bool | None = Query(None, alias="activeOnly"),
    limit: int = 200,
    offset: int = 0,
):
    try:
        result = code_tables_repo.list_rows(
            table_name, include_references=include_references, search=search, active_only=active_only, limit=limit, offset=offset
        )
        if table_name == "expense_type_codes":
            db = code_tables_repo._database
            with db.lock:
                result["lastSyncTime"] = get_setting(db.conn, LAST_SYNC)
        if table_name == "carrier_codes":
            _add_vendor_status(result["items"])
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.get("/api/v1/admin/code-tables/{table_name}/template")
def download_code_table_template(table_name: str):
    try:
        data = build_template_bytes(table_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StreamingResponse(
        iter([data]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{table_name}_template.xlsx"'
        },
    )

@router.get("/api/v1/admin/code-tables/{table_name}/{code}")
def get_code_table_row(table_name: str, code: str):
    try:
        row = code_tables_repo.get_row(table_name, code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail="记录不存在")
    return row

@router.post("/api/v1/admin/code-tables/{table_name}")
def create_code_table_row(table_name: str, payload: CodeTableRecordIn):
    try:
        return code_tables_repo.insert_row(table_name, payload.to_payload())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        detail = {
            "carrier_codes": "承运商编码已存在。请修改现有记录，或使用其他编码新增。",
            "commerce_mark_codes": "标识 ID 或名称已存在",
        }.get(table_name, "编码已存在")
        raise HTTPException(status_code=409, detail=detail) from exc

@router.put("/api/v1/admin/code-tables/{table_name}/{code}")
def update_code_table_row(table_name: str, code: str, payload: CodeTableUpdateIn):
    try:
        return code_tables_repo.update_row(table_name, code, payload.to_payload())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="记录不存在") from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail="编码或名称已存在") from exc

@router.delete("/api/v1/admin/code-tables/{table_name}/{code}")
def delete_code_table_row(table_name: str, code: str):
    try:
        deleted = code_tables_repo.delete_row(table_name, code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="记录不存在")
    return {"deleted": True}

@router.post("/api/v1/admin/code-tables/{table_name}/import")
async def import_code_table_excel(table_name: str, file: UploadFile = File(...)):
    if table_name.strip() == "expense_type_codes":
        raise HTTPException(status_code=400, detail="费用类型由 DPS 同步，请在 DPS 维护")
    filename = (file.filename or "").lower()
    if not filename.endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="请上传 .xlsx 或 .xls 文件")
    task_id = str(uuid.uuid4())
    extension = Path(filename).suffix if Path(filename).suffix else ".xlsx"
    upload_path = UPLOAD_DIR / f"code_table_{task_id}{extension}"
    with upload_path.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    try:
        return import_code_table_excel(code_tables_repo, table_name, upload_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        if upload_path.exists():
            upload_path.unlink(missing_ok=True)
