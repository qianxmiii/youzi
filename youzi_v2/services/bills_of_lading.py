"""按 DPS 提单号归集运单，将航次及清关进度展示在提单层。"""

from collections import defaultdict
from datetime import datetime

from ..db.datetime_util import DATETIME_FMT, normalize_tracking_time, now_str
from ..db.internal_tracking_logs_table import LATEST_INTERNAL_LOG_DESC, LATEST_INTERNAL_LOG_JOIN, LATEST_INTERNAL_LOG_TIME
from ..db.shipment_route_status import map_dps_route_status
from ..db.shipment_sla import sql_sla_delivered
from ..db.tracking_freshness import fcl_only_filter_sql
from .port_code_resolve import PortCodeResolver

_BILL_FILTER = "TRIM(COALESCE(s.bill_of_lading_no, '')) <> ''"
_BILL_KEY = "UPPER(TRIM(s.bill_of_lading_no))"
_CUSTOMS_STATES = {
    "EXPORT_CUSTOMS_EXCEPTION": ("export", "inspection"),
    "EXPORT_CUSTOMS_RELEASE": ("export", "released"),
    "IMPORT_CUSTOMS_EXCEPTION": ("import", "inspection"),
    "IMPORT_CUSTOMS_RELEASE": ("import", "released"),
}
_BILL_MILESTONES = frozenset({
    "WAREHOUSE_IN", "WAREHOUSE_OUT", "DEPARTED_POL", "ARRIVED_POD",
    "DEST_TRANSIT_WAREHOUSE", "TRUCK_DISPATCH_APPOINTED", "LAST_MILE_HANDOVER", "TRACK_SIGNED",
})


def _node_time(value):
    time = normalize_tracking_time(str(value or ""))
    try:
        return datetime.strptime(time, DATETIME_FMT).strftime(DATETIME_FMT)
    except ValueError:
        return None


def record_bill_route_nodes(database, shipment_no, nodes):
    record_customs_nodes(database, shipment_no, nodes)
    values = []
    for node in nodes:
        code = map_dps_route_status(node.get("status"))
        if code in _BILL_MILESTONES and (time := _node_time(node.get("nodeTime"))):
            values.append((shipment_no, code, time))
    if not values:
        return
    with database.lock, database.conn:
        database.conn.executemany("""
            INSERT INTO shipment_bill_milestones (shipment_no, route_status, node_time)
            VALUES (?, ?, ?)
            ON CONFLICT(shipment_no, route_status) DO UPDATE SET node_time=excluded.node_time
            WHERE excluded.node_time < shipment_bill_milestones.node_time
        """, values)


def record_customs_nodes(database, shipment_no, nodes):
    values = []
    for node in nodes:
        mapping = _CUSTOMS_STATES.get(map_dps_route_status(node.get("status")))
        if mapping is None:
            continue
        time = _node_time(node.get("nodeTime"))
        if not time:
            continue
        phase, status = mapping
        values.append((shipment_no, phase, status, time, str(node.get("nodeDesc") or "").strip()))
    if not values:
        return
    with database.lock, database.conn:
        database.conn.executemany("""
            INSERT INTO shipment_customs_nodes (shipment_no, phase, status, node_time, description)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(shipment_no, phase) DO UPDATE SET
                status=excluded.status, node_time=excluded.node_time, description=excluded.description
            WHERE excluded.node_time > shipment_customs_nodes.node_time
               OR (excluded.node_time = shipment_customs_nodes.node_time AND excluded.status = 'inspection')
        """, values)


def _customs_evidence(rows, phase, known):
    evidence = []
    for row in rows:
        shipment_no = row["shipment_no"]
        item = known.get((shipment_no, phase))
        if item:
            evidence.append(dict(shipmentNo=shipment_no, status=item["status"], time=item["node_time"], description=item["description"]))
        route_code = (row["route_status"] or "").strip().upper()
        route_code = map_dps_route_status(route_code) or route_code
        exception_code = (row["exception_code"] or "").strip().upper()
        current = [(exception_code, normalize_tracking_time(row["exception_opened_time"]) or None)]
        if route_code != exception_code:
            current.append((route_code, None))
        for code, time in current:
            parsed = _CUSTOMS_STATES.get(code)
            if not parsed or parsed[0] != phase:
                continue
            # 保留原始节点的时间和描述，同时允许当前异常重新打开已放行的阶段。
            if item and (item["status"] != "released" or parsed[1] != "inspection"):
                continue
            evidence.append(dict(shipmentNo=shipment_no, status=parsed[1], time=time, description=""))
    latest = max(evidence, key=lambda item: (item["time"] or "", item["status"] == "inspection"), default=None)
    if latest and latest["status"] == "released":
        # 无节点时间的查验，无法确认发生在这次放行之前。
        return next((item for item in evidence if item["status"] == "inspection" and not item["time"]), latest)
    return latest


def _group_by_container(rows):
    groups = defaultdict(list)
    codes = {(row["container_no"] or "").strip().upper() for row in rows} - {""}
    inferred = next(iter(codes)) if len(codes) == 1 else ""
    for row in rows:
        key = (row["container_no"] or "").strip().upper() or inferred
        groups[key].append(row)
    return groups


def _shipment_milestones(row, known, saved):
    shipment_no = row["shipment_no"]
    raw_status = (row["route_status"] or "").strip().upper()
    current = map_dps_route_status(raw_status) or raw_status

    def milestone(code, fallback=None, *, confirmed=False):
        time = saved.get((shipment_no, code)) or _node_time(fallback)
        return dict(time=time, status=code) if time or current == code or confirmed else None

    def release(phase):
        evidence = _customs_evidence([row], phase, known)
        if evidence and evidence["status"] == "released":
            return dict(time=evidence["time"], status=f"{phase.upper()}_CUSTOMS_RELEASE")
        return None

    dispatch = [
        entry for entry in (
            milestone("TRUCK_DISPATCH_APPOINTED"),
            milestone("LAST_MILE_HANDOVER", row["route_last_mile_handover_time"]),
        ) if entry
    ]
    signed_time = _node_time(row["delivered_time"])
    return dict(
        warehouseIn=milestone("WAREHOUSE_IN", row["route_warehouse_in_time"] or row["warehouse_entry_time"]),
        warehouseOut=milestone("WAREHOUSE_OUT"),
        exportRelease=release("export"),
        departed=milestone("DEPARTED_POL", row["atd"]),
        arrived=milestone("ARRIVED_POD", row["route_arrived_pod_time"] or row["ata"]),
        importRelease=release("import"),
        pickedUp=milestone("DEST_TRANSIT_WAREHOUSE", row["route_dest_transit_warehouse_time"]),
        deliveryArranged=min(dispatch, key=lambda entry: (not entry["time"], entry["time"] or ""), default=None),
        signed=dict(time=signed_time, status="TRACK_SIGNED") if signed_time else milestone(
            "TRACK_SIGNED", row["route_track_signed_time"], confirmed=row["is_delivered"],
        ),
    )


def get_shipment_milestones(database, shipment_id):
    with database.lock:
        shipment = database.conn.execute(
            f"""SELECT s.*, {sql_sla_delivered("s.route_status")} AS is_delivered
                FROM shipments s WHERE s.id = ?""",
            (shipment_id,),
        ).fetchone()
        if shipment is None:
            return None
        shipment_no = shipment["shipment_no"]
        customs = database.conn.execute(
            "SELECT * FROM shipment_customs_nodes WHERE shipment_no = ?",
            (shipment_no,),
        ).fetchall()
        milestones = database.conn.execute(
            "SELECT route_status, node_time FROM shipment_bill_milestones WHERE shipment_no = ?",
            (shipment_no,),
        ).fetchall()
    return _shipment_milestones(
        shipment,
        {(shipment_no, row["phase"]): row for row in customs},
        {(shipment_no, row["route_status"]): row["node_time"] for row in milestones},
    )


def _members(rows, known, milestones=None):
    groups = _group_by_container(rows)
    containers = []
    for code, members in sorted(groups.items(), key=lambda pair: (not pair[0], pair[0])):
        customs = {phase: _customs_evidence(members, phase, known) for phase in ("export", "import")}
        evidence_nos = {item["shipmentNo"] for item in customs.values() if item and item["status"] == "inspection"}
        members.sort(key=lambda row: (row["shipment_no"] not in evidence_nos, row["shipment_no"]))
        containers.append(dict(
            containerNo=code or None, unassigned=not code and len(groups) > 1,
            shipmentCount=len(members), customs=customs,
            shipments=[dict(
                id=row["id"], shipmentNo=row["shipment_no"], customer=row["customer"],
                channelCode=row["channel_code"], channelNameZh=row["channel_name_zh"],
                addressCode=row["address_code"], routeStatus=row["route_status"],
                vesselVoyage=row["vessel_voyage"], latestTrackingTime=row["tracking_time"],
                latestTrackingDesc=row["tracking_desc"],
                **({"milestones": _shipment_milestones(row, known, milestones)} if milestones is not None else {}),
            ) for row in members],
        ))
    return containers


def _read(database, bill_no=None, *, voyage_id=None, port_call_id=None):
    binding_filters = []
    binding_params = []
    if bill_no:
        binding_filters.append("b.bill_no = ?")
        binding_params.append(bill_no)
    if voyage_id:
        binding_filters.append("b.voyage_id = ?")
        binding_params.append(voyage_id)
    if port_call_id:
        binding_filters.append("? IN (b.origin_call_id, b.destination_call_id)")
        binding_params.append(port_call_id)
    binding_where = " WHERE " + " AND ".join(binding_filters) if binding_filters else ""
    where = _BILL_FILTER
    params = []
    if bill_no:
        where += f" AND {_BILL_KEY} = ?"
        params.append(bill_no)
    if voyage_id or port_call_id:
        where += f" AND {_BILL_KEY} IN (SELECT b.bill_no FROM bill_of_lading_bindings b{binding_where})"
        params.extend(binding_params)
    fcl_sql, fcl_params = fcl_only_filter_sql(include_fcl=True)
    with database.lock:
        rows = database.conn.execute(f"""
            SELECT s.id, s.shipment_no, {_BILL_KEY} AS bill_no, s.container_no, {fcl_sql} AS is_fcl,
                   s.country_code, s.customer, s.address_code, s.route_status, s.exception_code,
                   s.channel_code, NULLIF(TRIM(cc.name_zh), '') AS channel_name_zh,
                   s.origin_port_code, s.destination_port_code,
                   s.atd, s.ata, s.delivered_time, s.warehouse_entry_time, s.route_warehouse_in_time,
                   s.route_arrived_pod_time, s.route_dest_transit_warehouse_time,
                   s.route_last_mile_handover_time, s.route_track_signed_time,
                   s.exception_opened_time, s.vessel_voyage, {sql_sla_delivered("s.route_status")} AS is_delivered,
                   {LATEST_INTERNAL_LOG_TIME} AS tracking_time, {LATEST_INTERNAL_LOG_DESC} AS tracking_desc
            FROM shipments s
            LEFT JOIN channel_codes cc ON cc.code = s.channel_code
            {LATEST_INTERNAL_LOG_JOIN}
            WHERE {where}
            ORDER BY s.shipment_no
        """, [*fcl_params, *params]).fetchall()
        nodes = database.conn.execute(f"""
            SELECT n.* FROM shipment_customs_nodes n
            JOIN shipments s ON s.shipment_no = n.shipment_no
            WHERE {where}
        """, params).fetchall()
        bindings = database.conn.execute("""
            SELECT b.*, v.vessel_voyage,
                   origin.port_name AS origin_port, origin.sequence AS origin_sequence, origin.etd, origin.atd,
                   destination.port_name AS destination_port, destination.sequence AS destination_sequence,
                   destination.eta, destination.ata
            FROM bill_of_lading_bindings b
            LEFT JOIN vessel_voyages v ON v.id=b.voyage_id
            LEFT JOIN voyage_port_calls origin ON origin.id=b.origin_call_id AND origin.voyage_id=b.voyage_id
            LEFT JOIN voyage_port_calls destination ON destination.id=b.destination_call_id AND destination.voyage_id=b.voyage_id
        """ + binding_where, binding_params).fetchall()
        milestones = database.conn.execute(f"""
            SELECT n.* FROM shipment_bill_milestones n
            JOIN shipments s ON s.shipment_no = n.shipment_no
            WHERE {_BILL_KEY} = ?
        """, (bill_no,)).fetchall() if bill_no else []
    return (
        rows, {(r["shipment_no"], r["phase"]): r for r in nodes}, {r["bill_no"]: r for r in bindings},
        {(r["shipment_no"], r["route_status"]): r["node_time"] for r in milestones},
    )


def _binding(row):
    if row is None:
        return None
    return dict(
        voyageId=row["voyage_id"], vesselVoyage=row["vessel_voyage"],
        originCallId=row["origin_call_id"], destinationCallId=row["destination_call_id"],
        originPort=row["origin_port"], destinationPort=row["destination_port"],
        etd=row["etd"], atd=row["atd"], eta=row["eta"], ata=row["ata"],
        needsReview=not (
            row["vessel_voyage"] and row["origin_port"] and row["destination_port"]
            and row["origin_sequence"] < row["destination_sequence"]
        ),
    )


def _summary(bill_no, rows, known, binding, milestones=None):
    containers = _members(rows, known, milestones)
    countries = sorted({row["country_code"].strip().upper() for row in rows if (row["country_code"] or "").strip()})
    has_inspection = any(
        event and event["status"] == "inspection"
        for container in containers for event in container["customs"].values()
    )
    state = (
        "unbound" if binding is None else "review" if binding["needsReview"]
        else "arrived" if binding["ata"] else "departed" if binding["atd"] else "planned"
    )
    return dict(billNo=bill_no, shipmentCount=len(rows), deliveredCount=sum(row["is_delivered"] for row in rows),
                hasFcl=any(row["is_fcl"] for row in rows),
                countries=countries, binding=binding,
                state=state, hasInspection=has_inspection, containers=containers)


def _port_choices(members, binding, resolver):
    def resolve(raw):
        name = (raw or "").strip()
        match = resolver.resolve(name)
        if match:
            code = match["code"].strip().upper()
            label = match["nameZh"] or match["nameEn"]
            return code, f"{label}（{code}）" if label else code
        return name.upper(), name

    bound = binding or {}
    return {
        (resolve(bound.get("originPort") or row["origin_port_code"]),
         resolve(bound.get("destinationPort") or row["destination_port_code"]))
        for row in members
    }


def _format_port_options(options):
    return [dict(value=value, label=label) for value, label in sorted(options.items(), key=lambda item: item[1].casefold())]


def list_bills(database, country, search, state, limit, offset, *, voyage_id=None, port_call_id=None,
               origin_port="", destination_port="", delivery_scope="all", progress=False):
    rows, known, bindings, _ = _read(database, voyage_id=voyage_id, port_call_id=port_call_id)
    with database.lock:
        resolver = PortCodeResolver(database.conn)
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["bill_no"]].append(row)
    items = []
    origins = {}
    destinations = {}
    query = search.strip().lower()
    for bill_no, members in grouped.items():
        if country and not any((row["country_code"] or "").strip().upper() == country for row in members):
            continue
        binding = _binding(bindings.get(bill_no))
        pairs = _port_choices(members, binding, resolver)
        bill_origins = dict(origin for origin, _ in sorted(pairs) if origin[0])
        bill_destinations = dict(destination for _, destination in sorted(pairs) if destination[0])
        origins.update(bill_origins)
        destinations.update(bill_destinations)
        if (origin_port or destination_port) and not any(
            (not origin_port or origin[0] == origin_port) and (not destination_port or destination[0] == destination_port)
            for origin, destination in pairs
        ):
            continue
        item = _summary(bill_no, members, known, binding)
        item["originPorts"] = sorted(bill_origins.values())
        item["destinationPorts"] = sorted(bill_destinations.values())
        if state == "inspection" and not item["hasInspection"]:
            continue
        all_delivered = item["deliveredCount"] == item["shipmentCount"]
        if (state == "delivered" or delivery_scope == "delivered") and not all_delivered:
            continue
        if delivery_scope == "open" and all_delivered:
            continue
        if state not in ("", "inspection", "delivered") and state != item["state"]:
            continue
        containers = item["containers"]
        if query and not any(query in value.lower() for value in (
            bill_no, (item["binding"] or {}).get("vesselVoyage") or "",
            *(container["containerNo"] or "" for container in containers),
        )):
            continue
        for container in containers:
            container.pop("shipments")
        items.append(item)
    items.sort(key=lambda item: (
        not item["hasFcl"],
        not item["hasInspection"],
        item["state"] not in ("unbound", "review"),
        item["billNo"],
    ))
    page = items[offset:offset + limit]
    if progress and page:
        _add_progress(database, page, grouped, known)
    return dict(items=page, total=len(items),
                portOptions=dict(origins=_format_port_options(origins), destinations=_format_port_options(destinations)))


def _add_progress(database, page, grouped, known):
    # 只读当前页的提单，复用详情的节点判定，不逐票调用详情接口。
    numbers = [item["billNo"] for item in page]
    with database.lock:
        saved = {
            (row["shipment_no"], row["route_status"]): row["node_time"]
            for row in database.conn.execute(f"""
                SELECT m.shipment_no, m.route_status, m.node_time
                FROM shipment_bill_milestones m JOIN shipments s ON s.shipment_no = m.shipment_no
                WHERE {_BILL_KEY} IN ({",".join("?" for _ in numbers)})
            """, numbers)
        }
    for item in page:
        counts = {}
        for row in grouped[item["billNo"]]:
            # 按单票从签收向前检查，避免其他票的后续节点掩盖本票尚未到达的阶段。
            later_recorded = False
            for key, event in reversed(_shipment_milestones(row, known, saved).items()):
                node = counts.setdefault(key, {"count": 0, "latest": None, "missing": 0})
                if event:
                    later_recorded = True
                    node["count"] += 1
                    if event["time"] and event["time"] > (node["latest"] or ""):
                        node["latest"] = event["time"]
                elif later_recorded:
                    node["missing"] += 1
        item["progress"] = counts


def get_bill(database, bill_no):
    rows, known, bindings, milestones = _read(database, bill_no)
    return _summary(bill_no, rows, known, _binding(bindings.get(bill_no)), milestones) if rows else None


def save_container_binding(database, bill_no, previous_container, shipment_ids, container_no):
    container_no = container_no.strip().upper()
    if not container_no:
        raise ValueError("请输入柜号")
    previous_container = (previous_container or "").strip().upper()
    with database.lock, database.conn:
        if not database.conn.in_transaction:
            database.conn.execute("BEGIN IMMEDIATE")
        rows = database.conn.execute(
            f"SELECT s.id, s.container_no FROM shipments s WHERE {_BILL_KEY} = ?",
            (bill_no,),
        ).fetchall()
        if not rows:
            return False
        group = _group_by_container(rows).get(previous_container, [])
        if not group or {row["id"] for row in group} != set(shipment_ids):
            raise ValueError("这组运单已变化，请刷新提单详情后重试")
        now = now_str()
        database.conn.executemany(
            "UPDATE shipments SET container_no = ?, updated_time = ? WHERE id = ?",
            [(container_no, now, row["id"]) for row in group if row["container_no"] != container_no],
        )
    return True


def save_binding(database, bill_no, voyage_id, origin_call_id, destination_call_id):
    with database.lock, database.conn:
        if database.conn.execute(f"SELECT 1 FROM shipments s WHERE {_BILL_FILTER} AND {_BILL_KEY}=? LIMIT 1", (bill_no,)).fetchone() is None:
            return False
        if voyage_id is None:
            database.conn.execute("DELETE FROM bill_of_lading_bindings WHERE bill_no=?", (bill_no,))
            return True
        ports = {row["id"]: row["sequence"] for row in database.conn.execute("""
            SELECT id, sequence FROM voyage_port_calls WHERE voyage_id=? AND id IN (?, ?)
        """, (voyage_id, origin_call_id, destination_call_id))}
        if len(ports) != 2 or ports[origin_call_id] >= ports[destination_call_id]:
            raise ValueError("请选择同一航次中顺序正确的起运港和目的港")
        database.conn.execute("""
            INSERT INTO bill_of_lading_bindings VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(bill_no) DO UPDATE SET voyage_id=excluded.voyage_id,
                origin_call_id=excluded.origin_call_id, destination_call_id=excluded.destination_call_id,
                updated_at=excluded.updated_at
        """, (bill_no, voyage_id, origin_call_id, destination_call_id, now_str()))
        return True
