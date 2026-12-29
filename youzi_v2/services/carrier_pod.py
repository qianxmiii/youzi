"""按运单实时读取承运商 POD，回单地址不落库。"""
from urllib.parse import urlsplit

import requests
from fastapi import HTTPException

from ..db.code_tables_repository import CodeTablesRepository
from .carrier_vendors import (
    build_vendor_maps, detect_platform, load_vendors_config, matched_pod_url, secure_pod_url, query_rtb56, resolve_vendor_chain_for_row,
)

MAX_BYTES = 25 * 1024 * 1024


def pod_route_eligible(status):
    return str(status or "").strip().upper() in {
        "TRUCK_DISPATCH_APPOINTED", "509", "509.0", "TRACK_SIGNED", "601", "601.0",
    }


def is_senlei(vendor):
    return (vendor.get("name") or "").strip() in {"森磊", "森磊2"}


def pod_vendors(database, path, row):
    code = (row.get("carrierCode") or "").strip()
    if not code or not pod_route_eligible(row.get("routeStatus")):
        return []
    try:
        names, ids = build_vendor_maps(load_vendors_config(path))
        chain = resolve_vendor_chain_for_row(
            {"carrier_code": code}, names, ids,
            code_to_carrier_id=CodeTablesRepository(database).carrier_code_vendor_id_lookup(),
        )
        if not chain or not is_senlei(chain[0]):
            return []
        return [v for v in chain if is_senlei(v) and detect_platform(v) == "rtb56"
                and (urlsplit(v.get("apiUrl") or "").hostname or "").endswith(".rtb56.com")]
    except (OSError, ValueError):
        return []


def _download(url, host):
    with requests.get(secure_pod_url(url, host), timeout=20,
                      stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError("无法读取回单")
        data = bytearray()
        for chunk in response.iter_content(65536):
            if len(data) + len(chunk) > MAX_BYTES:
                raise HTTPException(413, "POD 超过 25 MB，请在承运商系统下载")
            data.extend(chunk)
        if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]:
            raise ValueError("无效 PDF")
        return bytes(data)


def fetch_pod(shipment_no, vendors, *, check_only=False):
    if not vendors:
        raise HTTPException(404, "该承运商暂不支持下载 POD")
    missing = False
    for vendor in vendors:
        try:
            api = urlsplit(vendor["apiUrl"])
            secure_vendor = dict(vendor, apiUrl=api._replace(scheme="https").geturl())
            result = query_rtb56(shipment_no, secure_vendor, timeout=15, allow_redirects=False)
            url = matched_pod_url(result, shipment_no)
            if url is None:
                continue
            if not url:
                missing = True
                continue
            if check_only:
                secure_pod_url(url, api.hostname)
                return
            return _download(url, api.hostname)
        except (requests.RequestException, KeyError, ValueError, TypeError):
            continue
    if missing:
        raise HTTPException(404, "承运商暂未提供 POD")
    raise HTTPException(502, "承运商未返回可用的 POD，请稍后重试")
