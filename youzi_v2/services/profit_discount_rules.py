"""拼箱比重减与低利润预警规则，首项为未绑定渠道的默认规则。"""
import json
from pathlib import Path

from pydantic import BaseModel, Field, field_validator, model_validator

from ..db.app_settings_table import get_setting, set_setting

KEY = "shipment_profit.discount_rules"
LOCAL_DISCOUNT_PATH = Path(__file__).resolve().parents[2] / "config" / "profit-discount.local.json"


class Tier(BaseModel):
    floor: float = Field(ge=0, allow_inf_nan=False)
    price: float = Field(gt=0, allow_inf_nan=False)

    @field_validator("price")
    @classmethod
    def check_precision(cls, value):
        if round(value, 2) != value:
            raise ValueError("优惠单价最多两位小数")
        return value


class ChannelRule(BaseModel):
    name: str = Field(max_length=48)
    channels: list[str]
    enabled: bool = True

    @model_validator(mode="after")
    def normalize(self):
        self.name = self.name.strip()
        self.channels = [code.strip() for code in self.channels]
        if not self.name or any(not code for code in self.channels):
            raise ValueError("请填写规则名称和渠道")
        return self


class WarningRule(ChannelRule):
    minRate: float | None = Field(None, ge=0, le=100, allow_inf_nan=False)
    minPerKg: float | None = Field(None, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_limits(self):
        if self.enabled and self.minRate is None and self.minPerKg is None:
            raise ValueError("请至少填写一个预警下限")
        if any(v is not None and round(v, 2) != v for v in (self.minRate, self.minPerKg)):
            raise ValueError("预警下限最多两位小数")
        return self


class DiscountRule(ChannelRule):
    tiers: list[Tier]

    @model_validator(mode="after")
    def normalize_tiers(self):
        if self.enabled and not self.tiers:
            raise ValueError("启用比重减规则前请添加档位")
        if len({t.floor for t in self.tiers}) != len(self.tiers):
            raise ValueError("同一规则的比重下限不能重复")
        self.tiers.sort(key=lambda t: t.floor, reverse=True)
        return self


class ChannelConfig(BaseModel):
    revision: int = Field(ge=0)
    rules: list[ChannelRule] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_rules(self):
        if self.rules[0].channels or any(not r.channels for r in self.rules[1:]):
            raise ValueError("默认规则以外的规则必须选择渠道")
        if len({r.name for r in self.rules}) != len(self.rules):
            raise ValueError("规则名称不能重复")
        codes = [code for r in self.rules for code in r.channels]
        if len(set(codes)) != len(codes):
            raise ValueError("同一渠道只能绑定一条规则")
        return self


class DiscountConfig(ChannelConfig):
    rules: list[DiscountRule] = Field(min_length=1)


class WarningConfig(ChannelConfig):
    rules: list[WarningRule] = Field(min_length=1)


WARNING_KEY = "shipment_profit.warning_rules"


def read_warnings(conn):
    raw = get_setting(conn, WARNING_KEY)
    if raw:
        return WarningConfig.model_validate_json(raw)
    return WarningConfig(revision=0, rules=[WarningRule(name="默认规则", channels=[], enabled=False)])


def read_config(conn):
    raw = get_setting(conn, KEY)
    if raw:
        return DiscountConfig.model_validate_json(raw)
    try:
        data = json.loads(LOCAL_DISCOUNT_PATH.read_text(encoding="utf-8"))
        default = DiscountRule(name="默认规则", channels=[], tiers=data["tiers"])
    except FileNotFoundError:
        default = DiscountRule(name="默认规则", channels=[], enabled=False, tiers=[])
    except (OSError, ValueError, TypeError, KeyError):
        raise ValueError("本地比重减配置无效，请检查档位格式") from None
    return DiscountConfig(revision=0, rules=[default])


def save_config(conn, config):
    warning = isinstance(config, WarningConfig)
    current = read_warnings(conn) if warning else read_config(conn)
    if current.revision != config.revision:
        raise ValueError("规则已更新，请重新打开后再保存")
    updated = config.model_copy(update={"revision": current.revision + 1})
    set_setting(conn, WARNING_KEY if warning else KEY, updated.model_dump_json())
    return updated
