"""__NAME__领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

位置记录可能乱序、重复到达，本服务在登记时额外标记同一采集点
（设备编号 + 记录时间）的重复提交，供时序路线回执去重里程依据。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class LocationRecordService(BaseModuleService):
    MODULE = "location_record"
    ENTITY = "位置数据"
    OPERATION_TERM = "清洗数据"
    LIST_FIELDS = ["设备编号", "经纬度", "海拔高度", "移动速度", "温度读数", "记录时间", "数据来源", "备注说明"]
    REQUIRED_FIELDS = ["设备编号", "经纬度", "海拔高度"]
    STATUS_ORDER = ["已接收", "已清洗", "已标注", "异常数据"]
    ACTION_RULES = {"清洗数据": "已清洗", "标注异常": "已标注", "重采样数据": "异常数据"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing

        device_code = str(values.get("设备编号", "")).strip()
        record_time = str(values.get("记录时间", "")).strip()
        duplicate_of = next(
            (
                int(row.get("id", 0))
                for row in self._table_rows()
                if str(row.get("设备编号", "")).strip() == device_code
                and str(row.get("记录时间", "")).strip() == record_time
                and int(row.get("id", 0)) != int(entry["id"])
            ),
            None,
        )
        # 重复提交照常入库可审计，但打上标记；路线核定时只保留一次里程依据
        entry["重复提交"] = duplicate_of is not None
        entry["重复于记录"] = duplicate_of
        return entry, []

    def _table_rows(self) -> list[dict[str, Any]]:
        from app.store import store
        return store.rows(self.MODULE)
