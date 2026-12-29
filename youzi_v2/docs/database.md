# 数据库结构

## 目录

- [概述](#概述)
- [连接与初始化](#连接与初始化)
- [ER 关系概览](#er-关系概览)
- [核心业务表](#核心业务表)
- [辅助与日志表](#辅助与日志表)
- [码表与配置](#码表与配置)
- [时间格式约定](#时间格式约定)

## 概述

Youzi v2 使用 **SQLite 单文件**数据库，默认路径 `youzi_v2/data/youzi.db`（可通过环境变量覆盖，见 [deployment.md](./deployment.md)）。

表定义在 `db/*_table.py`，启动时由 `db/connection.py` 的 `Database._bootstrap()` 调用各表 `ensure_schema()` 自动建表/迁移。

## 连接与初始化

```python
# db/connection.py
from youzi_v2.db.connection import get_database
db = get_database(db_path)
conn = db.conn  # sqlite3.Connection，row_factory=Row
```

启动顺序：建表 → `seed_if_empty`（码表、字典、地址簿种子数据）。

## ER 关系概览

```mermaid
erDiagram
    shipments ||--o{ shipment_group_members : "belongs to"
    shipment_groups ||--|{ shipment_group_members : contains
    shipments ||--o{ internal_tracking_logs : has
    shipments ||--o{ wms_tracking_logs : has
    shipments ||--o{ carrier_tracking_logs : has
    shipments ||--o{ shipment_exception_events : has
    shipments ||--o{ shipment_tracking_numbers : has
    shipments ||--o| shipment_subscriptions : subscribes
    vessel_voyages ||--|{ voyage_port_calls : contains
    voyage_port_calls ||--o| port_subscriptions : subscribes
    shipments }o--|| vessel_voyages : "vessel_voyage 逻辑关联"
    shipments }o--|| channels : channel_code
    shipments }o--|| customers : customer
```

> 注：除 `voyage_port_calls.voyage_id` 外，多数外键为**逻辑关联**（SQLite 不强制 FK），便于 Excel 分步导入历史数据。

## 核心业务表

### shipments（运单主表）

定义：`db/shipments_table.py`

| 字段 | 类型 | 说明 |
|------|------|------|
| id | TEXT PK | UUID |
| shipment_no | TEXT UNIQUE | 运单号 |
| customer | TEXT | 客户名 |
| customer_no | TEXT | 客户订单号（DPS：`internalOrderNum`） |
| ref_shipment_no | TEXT | 关联单号（DPS：`assOrderNumber`） |
| channel_code | TEXT | 渠道码 |
| country_code | TEXT | 目的国 |
| address_type | TEXT | AMZ / WFS / 3PL |
| address_code | TEXT | 地址编码 |
| delivery_address | TEXT | 派送地址 |
| ctns | INTEGER | 件数 |
| charged_weight | REAL | 计费重 kg（DPS 同步 `chargedWeight` 等） |
| actual_weight | REAL | 实重 kg，取 DPS `params.roughWeightTotal` |
| volume_cbm | REAL | 体积 m³，取 DPS `params.volumeTotal` |
| receivable_cny | REAL | 应收，人民币（DPS `receivable`） |
| collection_start_date | TEXT | 收款起算日。设了之后应付款日 = 起算日 + `payment_term_days` |
| payment_term_days | INTEGER | 账期天数，由设置时填写 |
| reminder_advance_days | INTEGER | 到期前几天进入待催，由设置时填写 |
| payable_cny | REAL | 应付，人民币（DPS `proRecCharge`） |
| profit_cny | REAL | 利润，人民币（DPS `profit`） |
| profit_rate | REAL | 利润率（DPS `profitRate`，按接口数值记录） |
| zipcode | TEXT | 邮编 |
| product_name | TEXT | 品名 |
| origin_warehouse_code | TEXT | 收货仓（DPS `receiveWarehouseName`） |
| supplier_name | TEXT | 供应商 |
| carrier_code | TEXT | 承运商 |
| carrier_id | TEXT | 承运商侧 ID |
| tracking_number | TEXT | 主跟踪号 |
| customer_shipment_id | TEXT | 货件号 |
| amazon_ref_id | TEXT | Amazon Ref |
| amz_push_origin_port | TEXT | 补货件号窗口确认的起运港（空则用规则默认） |
| amz_push_dest_port | TEXT | 补货件号窗口确认的目的港（空则用规则默认） |
| amz_push_at | TEXT | 最近一次亚马逊推送时间（成败都写入，60 秒冷却） |
| vessel_name, voyage_no, vessel_voyage | TEXT | 船名 / 航次 / 组合键 |
| etd, eta, atd, ata | TEXT | 海运时间节点 |
| origin_port_code, destination_port_code | TEXT | 起运港 / 目的港 |
| expected_delivery_time | TEXT | 预计送仓时间 |
| warehouse_entry_time | TEXT | 入仓时间（内部轨迹 `Your goods are in the warehouse` 回写） |
| delivered_time | TEXT | 签收时间 |
| status_code | TEXT | 粗状态码（`IN_TRANSIT` / `DELIVERED` 等） |
| route_status | TEXT | 轨迹明细状态（DPS `commerceWaybillRouteInfo.status` 映射，见 `shipment_route_status_codes`） |
| route_warehouse_in_time | TEXT | 明细状态 202 入库节点时间（异常跟踪「入库未开船」起算） |
| route_arrived_pod_time | TEXT | 明细状态 306 到港节点时间（「到港未送仓」起算） |
| route_dest_transit_warehouse_time | TEXT | 明细状态 502 到中转仓节点时间（「到仓未派送」起算） |
| route_last_mile_handover_time | TEXT | 明细状态 510 快递交仓节点时间 |
| route_track_signed_time | TEXT | 明细状态 601 轨迹签收节点时间 |
| exception_code | TEXT | 当前异常码 |
| exception_opened_time | TEXT | 异常开启时间 |
| latest_tracking_time, latest_tracking_desc | TEXT | 最新轨迹 |
| tracking_log_count | INTEGER | 轨迹条数 |
| created_time, updated_time | TEXT | 审计字段 |

### vessel_voyages / voyage_port_calls（船期）

定义：`db/vessel_voyages_table.py`

**vessel_voyages**

| 字段 | 说明 |
|------|------|
| id | UUID |
| vessel_voyage | 船名航次（唯一索引，与运单关联键） |
| vessel_name, voyage_no, vessel_code | 船信息 |
| shipping_company | 船公司 |
| notes | 备注 |

**voyage_port_calls**

| 字段 | 说明 |
|------|------|
| voyage_id | FK → vessel_voyages.id |
| port_name | 港口名 |
| sequence | 挂靠序号 |
| eta, ata, etd, atd | 到离港时间 |

### customers（客户）

定义：`db/customers_table.py` — 客户主数据，可从运单同步。

### quote_opportunities / quote_versions / quote_followups（报价跟进）

定义：`db/quote_opportunities_table.py`、`quote_versions_table.py`、`quote_followups_table.py`  
设计说明：[design/quote-followup-management-design.md](./design/quote-followup-management-design.md)

**quote_opportunities** — 报价机会主表（客户、有效期、跟进规则、当前报价摘要）

| 字段 | 类型 | 说明 |
|------|------|------|
| id | TEXT PK | UUID |
| quote_no | TEXT UNIQUE | 系统编号，如 `QT202607130001` |
| customer_id / customer_name | TEXT | 客户 ID 与名称快照 |
| is_new_customer | INTEGER | 1=尚未进入客户管理 |
| quote_date / deadline_date | TEXT | 报价日 / 有效期截止日 |
| followup_interval_days | INTEGER | 跟进间隔天数 |
| next_followup_date | TEXT | 下次跟进日 |
| status | TEXT | `QUOTED` / `FOLLOWING` / `WON` / `LOST` / `EXPIRED` / `CANCELLED` |
| current_* | | 当前有效报价版本摘要（金额/币种/利润/利润率） |

**quote_versions** — 报价版本历史（初次报价、降价、涨价等）；不覆盖、不删除。

**quote_followups** — 每次跟进记录，可关联 `quote_version_id`。

**order_flow_orders** — 订单流转快照，主键是流转系统运单号，不关联 `shipments`。状态以 `销售-` 开头记为待处理；接口不再返回的行保留并标为已结束。`order_flow_status_logs` 记录该票每次进入的节点、节点时间和记入时间。定义：`db/order_flow_orders_table.py`。

**quote_items** — 某一报价版本下的仓点渠道行（箱数、实重、方数、渠道、单价、计费重、总价、时效、备注）。`price_basis` 为 `kg` 或 `cbm`，表示单价和计费重的单位。定义：`db/quote_items_table.py`。主表另有 `pickup_fee`、`exchange_rate`（1 USD 兑多少 RMB，缺省按 6.7 折算美元利润）；版本表另有 `source_text` 保留原文。启动时自动补列。

### channels（渠道）

渠道表 `channel_codes` 的 `delivery_method`（接口字段 `deliveryMethod`）可选卡派、快递派或「卡派/快递派」。启动时自动补列，已有渠道及新建渠道默认为「卡派/快递派」。复制渠道沿用原值，旧版码表 Excel 未提供「尾端派送方式」时保留已有配置。该字段仅描述渠道可用方式，单票派送仍按运单信息判断。

通过 `db/channels_repository.py` 管理，含默认种子 `channel_seeds.py`（「渠道清单.xlsx」全量，约 105 条）。主键 `code` 写入运单 `channel_code`；`dps_channel_name`（API：`dpsChannelName`，对应 DPS `cnName`）用于同步映射。`POST /api/v1/channels/seed-defaults` 会**清空**现有渠道后全量导入，并把运单中等于英文 `name` 的 `channel_code` 映射到新 `code`。

### shipment_groups / shipment_group_members（运单分组）

定义：`db/shipment_groups_table.py`  
设计说明：[design/shipment-groups-design.md](./design/shipment-groups-design.md)

**shipment_groups** — 业务分组主表（客户批次、船次批次、手动分组等）

| 字段 | 类型 | 说明 |
|------|------|------|
| id | TEXT PK | UUID |
| group_no | TEXT UNIQUE | 分组编号，如 `G260622001` |
| group_name | TEXT | 分组展示名称 |
| primary_type | TEXT | 主分组类型（列表图标/默认展示）；`MANUAL` / `CUSTOMER_BATCH` / … |
| customer | TEXT | 组级客户名 |
| customer_no | TEXT | 组级客户订单号 |
| vessel_voyage | TEXT | 组级船名航次 |
| destination_port_code | TEXT | 目的港 |
| payment_status | TEXT | `UNPAID` / `PARTIAL` / `PAID` |
| payment_due_rule | TEXT | 催款触发规则，首版 `LAST_ARRIVAL` |
| note | TEXT | 备注 |
| created_time, updated_time | TEXT | 审计字段 |

**shipment_group_types** — 分组多类型关系（一批货可同时是到港批次 + 收款批次等）

| 字段 | 类型 | 说明 |
|------|------|------|
| id | TEXT PK | UUID |
| group_id | TEXT | → shipment_groups.id |
| group_type | TEXT | 业务类型枚举值 |
| created_time | TEXT | 创建时间 |

唯一约束：`(group_id, group_type)`。规则启用与 `groupType` 筛选均基于本表**包含**关系，而非仅 `primary_type`。

**shipment_group_members** — 分组成员（关系表；不在 `shipments` 表加 `group_id`）

| 字段 | 类型 | 说明 |
|------|------|------|
| id | TEXT PK | UUID |
| group_id | TEXT | → shipment_groups.id |
| shipment_id | TEXT | → shipments.id |
| shipment_no | TEXT | 运单号冗余 |
| role | TEXT | `NORMAL` / `LAST_BATCH` / `KEY_BATCH` |
| batch_no | TEXT | 批次号 |
| created_time | TEXT | 加入时间 |

唯一约束：`(group_id, shipment_id)`。

**shipment_group_rules** — 组提醒规则（阈值与开关）

| 字段 | 类型 | 说明 |
|------|------|------|
| id | TEXT PK | UUID |
| group_id | TEXT | → shipment_groups.id |
| rule_type | TEXT | `BATCH_DELIVERY_DEADLINE` / `GROUP_ARRIVED_PAYMENT` / `SINGLE_IN_TRANSIT_ETA_WARNING` |
| enabled | INTEGER | 1/0 |
| threshold_days | INTEGER | 签收期限天数（默认 30；单票到港规则不使用） |
| warning_days | INTEGER | 提前预警天数（签收默认 7；单票到港默认 10） |
| trigger_status | TEXT | 预留 |
| config_json | TEXT | 扩展配置 JSON |
| created_time, updated_time | TEXT | 审计字段 |

唯一约束：`(group_id, rule_type)`。新建分组时自动写入默认规则。

**shipment_group_notifications** — 规则扫描产生的提醒事件

| 字段 | 类型 | 说明 |
|------|------|------|
| id | TEXT PK | UUID |
| group_id | TEXT | → shipment_groups.id |
| rule_type | TEXT | 触发的规则类型 |
| severity | TEXT | `info` / `warning` / `urgent` |
| title, message | TEXT | 展示文案 |
| shipment_no | TEXT | 关联运单号（可选） |
| event_key | TEXT UNIQUE | 防重复键 |
| triggered_at | TEXT | 触发时间 |
| read_at, resolved_at | TEXT | 已读 / 已处理 |

定义：`db/shipment_group_alerts_repository.py`；评估逻辑：`services/shipment_group_alerts.py`。

**channel_sla_rules** — 渠道运输时效规则

| 字段 | 类型 | 说明 |
|------|------|------|
| id | TEXT PK | UUID |
| channel_code | TEXT | → channel_codes.code |
| carrier_code | TEXT | 承运商细分，空字符串为渠道默认 |
| start_field | TEXT | 起算字段，首版 `ATD` |
| estimated_days | INTEGER | 预估运输天数 |
| warning_days | INTEGER | 提前提醒天数（默认 3） |
| severe_overdue_days | INTEGER | 严重超时天数（默认 7） |
| enabled | INTEGER | 1/0 |

唯一约束：`(channel_code, carrier_code, start_field)`。配置入口：后台码表「渠道」→「时效」。

**shipment_sla_alerts** — 运输时效预警

| 字段 | 类型 | 说明 |
|------|------|------|
| id | TEXT PK | UUID |
| shipment_id, shipment_no | TEXT | 运单 |
| alert_type | TEXT | `DELIVERY_TIME` / `WAREHOUSE_NO_DEPARTURE` / `ARRIVAL_NO_DELIVERY` |
| risk_level | TEXT | `warning_soon` / `overdue` / `severe_overdue` |
| status | TEXT | `open` / `acknowledged` / `converted` / `resolved` / `ignored` |
| due_date, warning_date | TEXT | 截止日 / 提醒日 |
| event_key | TEXT UNIQUE | 防重复：全程超时 `shipment_id\|DELIVERY_TIME\|rule_id\|due_date`；入库未开船 `shipment_id\|WAREHOUSE_NO_DEPARTURE\|warehouse_entry_date`；到港未送仓 `shipment_id\|ARRIVAL_NO_DELIVERY\|ata_date` |

定义：`db/shipment_sla_alerts_repository.py`；扫描：`services/shipment_sla_scan.py`。

## 辅助与日志表

| 表 | 文件 | 用途 |
|----|------|------|
| internal_tracking_logs | internal_tracking_logs_table.py | DPS 内部路由和分表前的历史记录 |
| wms_tracking_logs | internal_tracking_logs_table.py | 预留空表，运单大状态同步不写入轨迹 |
| carrier_tracking_logs | carrier_tracking_logs_table.py | 承运商 API 轨迹 |
| shipment_exception_events | shipment_exception_events_table.py | 异常开/关事件 |
| shipment_tracking_numbers | shipment_tracking_numbers_table.py | 多跟踪号 |
| tracking_sync_jobs | tracking_sync_jobs_table.py | 同步任务记录 |
| port_subscriptions | port_subscriptions_table.py | 港口到港订阅 |
| shipment_subscriptions | shipment_subscriptions_table.py | 运单轨迹/到港订阅（含 `last_notified_eta_day` 按日去重） |

## 码表与配置

| 表/模块 | 说明 |
|---------|------|
| code_tables | 通用码表（国家、港口、状态等），见 `db/code_tables.py`；`carrier_codes.carrier_id` 存 DPS carrierId，反查 `carrier_code` |
| amz_update_port_rules | 亚马逊推送港口（空运三字 / 海运五字），见 [design/dps-update-amz-design.md](./design/dps-update-amz-design.md) |
| dict | 字典项，`db/dict_table.py` |
| app_settings | 应用设置键值，含新增路由常用节点 `shipment_route.presets` |
| bill_of_lading_bindings | 按规范化提单号保存一个航次及起运港、目的港挂靠 ID |
| shipment_customs_nodes | 按运单号与进出口阶段保留最新的 DPS 查验或放行节点 |
| shipment_bill_milestones | 按运单号与明细状态保存提单时间轴使用的最早有效节点时间，由 DPS 运单同步和明细状态同步写入 |
| quote_history | 报价历史，含提货费、派送费、超长费、超尺寸费和保险信息。后端启动时自动补充货值 `insured_value`、百分比费率 `insurance_rate`、计入单价标记 `include_insurance`，旧记录默认未投保。 |
| addresses | 派送地址簿 |
| addresses_warehouse | 仓库地址簿 |
| customer_addresses | 客户自己的收货地址。`address_kind` 为 `WAREHOUSE` 海外仓、`COMMERCIAL` 商业、`RESIDENTIAL` 住宅；`is_remote` 是否偏远。简称可空。不设默认地址 |

## 时间格式约定

所有时间列统一 **TEXT**，格式 `YYYY-MM-DD HH:mm:ss`（见各 `*_table.py` 文件头注释）。Repository 层通过 `db/datetime_util.py` 读写。

## 相关文档

- [shipment-flow.md](./shipment-flow.md) — 运单业务流
- [modules/shipment/README.md](./modules/shipment/README.md) — 运单模块
- [db/README.md](../db/README.md) — 数据层代码说明

## DW 窗口（2026-10-23）

- `channel_sla_rules` 新增 `estimated_days_min`（INTEGER），启动时将NULL回填为既有 `estimated_days`；原字段作为区间上限及预警期限。`dw_early_days`、`dw_late_days` 为兼容保留，但不再参与DW计算。
- 新表 `shipment_delivery_windows`：`shipment_id`（TEXT 主键）、`mode`（auto/range/amazon）、`manual_start`、`manual_end`（可空 ISO 日期）、`updated_time`。只保存每单最新确认设置，不代表客户回复历史。
- 自动预测在查询时计算，不落入运单 `expected_delivery_time`，单票DW设置不改动 SLA 预警期限；人工日期独立保存，外部运单同步不会覆盖。
- 升级前按既有流程备份数据库；重启后端建表、加列，不需手动回填。旧单值天数保持不变；修改区间时原时效字段同步保存上限。

### 到港后送仓区间

`channel_sla_rules` 新增 `post_arrival_days_min`（INTEGER NOT NULL DEFAULT 7）和 `post_arrival_days_max`（INTEGER NOT NULL DEFAULT 15）。启动时仅向缺列的数据库添加，旧规则默认7—15天，已配置范围不回填覆盖。此区间用于DW的ATA/ETA分段估算，不参与原异常预警期限计算。


**shipment_marks** — 运单与标识的独立关联表，按运单和标识键唯一。`mark_id` 可空，保存远端名称/颜色，未知标识在码表补齐后解析；按标识 ID、未匹配名称建立筛选索引。首次启动从旧 JSON 一次性回填，旧列冻结保留，不再作为读写来源。迁移与回退要求见[标识管理](./commerce-marks.md#运单标识关联表迁移)。

`shipments.remark` 保存 DPS 内部备注。DPS 运单同步读取响应顶层 `remark`；页面修改时远端成功后覆盖本地值，接口语义为覆盖而非追加。

### 运单实重与体积

启动时为已有运单表自动补充 `actual_weight`、`volume_cbm` 两个可空 REAL 字段，不回算历史值。港前及在途运单下一次 DPS 同步后补齐；新增和更新均受运单同步字段配置控制。仅从 params 读取有限非负数值，接受零；缺失、空值、负数及非数值不覆盖已有数据。实重和体积独立保存，不替代计费重。
