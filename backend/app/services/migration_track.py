"""__NAME__领域服务：迁徙路线的状态流转与跨模块时序路线回执对接。

验证路线 / 更新路线入口消费位置记录模块交来的时序路线回执
（app.route_receipt）：
- 同一份路线的距离、起终点和来源清单取自同一个回执版本，验证台账冻结
  当时的点序快照，不混用两个路线版本；
- 回执发生新版本（迟到点补录）时，从验证或更新入口接办并提示审核员
  应继续确认哪一版、是否需要核对新路线；
- 历史已验证版本的回执原样留档，新补录不覆盖，可随时回查当时点序并重算里程。
"""
from __future__ import annotations

from typing import Any

from app import route_receipt
from app.services.base import BaseModuleService


class MigrationTrackService(BaseModuleService):
    MODULE = "migration_track"
    ENTITY = "迁徙路径"
    OPERATION_TERM = "绘制路线"
    LIST_FIELDS = ["追踪个体", "起点区域", "途经区域", "终点区域", "迁徙距离", "记录人", "记录时段", "备注说明"]
    REQUIRED_FIELDS = ["追踪个体", "起点区域", "途经区域"]
    STATUS_ORDER = ["待绘制", "已绘制", "已验证", "待更新"]
    ACTION_RULES = {"绘制路线": "已绘制", "验证路线": "已验证", "更新路线": "待更新"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        from app.store import store

        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "绘制路线":
            return self._apply_base_action(entry, action)

        individual = str(entry.get("追踪个体", "")).strip()
        # 消费位置记录模块跨模块交来的时序路线回执；迟到点在此接办
        issued = route_receipt.issue_route_receipt(individual)
        if "error" in issued:
            return None, f"{action}失败：{issued['error']}"

        receipt = issued["receipt"]
        self._apply_receipt_to_entry(entry, receipt)

        if action == "验证路线":
            return self._verify_route(entry, entry_id, receipt, bool(issued["created"]))
        return self._update_route(entry, entry_id, receipt, bool(issued["created"]))

    def _apply_base_action(self, entry: dict[str, Any], action: str) -> tuple[dict[str, Any], str]:
        target = self.ACTION_RULES[action]
        entry["status"] = target
        entry["pending"] = target != self.STATUS_ORDER[-1]
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    @staticmethod
    def _apply_receipt_to_entry(entry: dict[str, Any], receipt: dict[str, Any]) -> None:
        """用同一份回执一次性写入路线要素，保证距离/起终点/来源点序同源。"""
        entry["起点区域"] = receipt["start_region"]
        entry["途经区域"] = receipt["via_region"]
        entry["终点区域"] = receipt["end_region"]
        entry["迁徙距离"] = str(receipt["distance_km"])
        entry["记录时段"] = receipt["record_period"]
        entry["时序回执编号"] = receipt["receipt_id"]
        entry["点序版本"] = receipt["version"]
        entry["来源清单"] = list(receipt["ordered_point_ids"])
        entry["点数"] = receipt["point_count"]
        entry["重复采集点数"] = receipt["duplicate_count"]

    def _verify_route(
        self, entry: dict[str, Any], entry_id: int, receipt: dict[str, Any], receipt_changed: bool
    ) -> tuple[dict[str, Any], str]:
        ledger_info = route_receipt.get_verification_ledger(entry_id)
        last = ledger_info.get("latest_verification") if "error" not in ledger_info else None
        diff = receipt.get("change_from_previous") or {}
        # 点序与里程均未变（可能只是重复提交留痕），路线核定结论沿用
        same_as_signed = (
            last is not None
            and last["ordered_point_ids"] == receipt["ordered_point_ids"]
            and last["distance_km"] == receipt["distance_km"]
        )

        if same_as_signed:
            # 回执点序与上次签认一致（含纯留痕新版本），沿用原签认依据
            route_receipt.record_verification(entry_id, receipt, "验证路线")
            ledger_count = len(route_receipt.get_verification_ledger(entry_id)["verifications"])
            entry["status"] = "已验证"
            entry["pending"] = False
            entry["abnormal"] = False
            if receipt.get("duplicate_count"):
                entry["审核提示"] = (
                    f"回执 {receipt['receipt_id']} 点序与里程未变化，仅登记重复采集点留痕 "
                    f"{receipt['duplicate_count']} 条，继续确认原已验证版本即可，无需核对新路线"
                )
            else:
                entry["审核提示"] = (
                    f"当前回执 {receipt['receipt_id']} 点序未变化，继续确认该版本即可，"
                    f"无需核对新路线（里程 {receipt['distance_km']} km）"
                )
            return entry, (
                f"{self.ENTITY}已验证路线，沿用回执 v{last['receipt_version']} 的点序签认依据；"
                f"验证台账第 {ledger_count} 条"
            )

        route_receipt.record_verification(entry_id, receipt, "验证路线")
        entry["status"] = "已验证"
        entry["pending"] = False
        entry["abnormal"] = False

        if last is None:
            entry["审核提示"] = (
                f"首次验证，采用回执 {receipt['receipt_id']}（v{receipt['version']}），"
                f"按记录时间核定 {receipt['point_count']} 个点，请核对该版本路线"
            )
            return entry, (
                f"{self.ENTITY}已验证路线，签认依据为回执 {receipt['receipt_id']}，"
                f"来源清单与验证台账点序一致（{receipt['point_count']} 个点）"
            )

        added = diff.get("added_point_ids", [])
        delta = diff.get("distance_delta_km", 0.0)
        entry["审核提示"] = (
            f"检测到迟到点补录，应确认新版本 {receipt['receipt_id']}（v{receipt['version']}）："
            f"新增点 {added or '无'}，里程由 {diff.get('previous_distance_km')} km "
            f"变为 {receipt['distance_km']} km（变化 {delta:+.2f} km），请核对新路线；"
            f"上一版 v{last['receipt_version']} 的签认点序仍可回查"
        )
        return entry, (
            f"{self.ENTITY}已按回执 {receipt['receipt_id']} 完成验证，"
            f"新版本点序已冻结进验证台账，审核提示：{entry['审核提示']}"
        )

    def _update_route(
        self, entry: dict[str, Any], entry_id: int, receipt: dict[str, Any], receipt_changed: bool
    ) -> tuple[dict[str, Any], str]:
        route_receipt.record_verification(entry_id, receipt, "更新路线")
        diff = receipt.get("change_from_previous") or {}
        # 仅重复提交留痕、点序与里程均未变化时，不需要审核员核对新路线
        point_order_unchanged = (
            not diff.get("added_point_ids")
            and not diff.get("removed_point_ids")
            and not diff.get("order_changed")
            and diff.get("distance_delta_km", 0.0) == 0.0
        )
        if not receipt_changed or point_order_unchanged:
            # 点序未变，不制造新的路线核定结论，路线维持已验证状态
            entry["status"] = "已验证"
            entry["pending"] = False
            entry["abnormal"] = False
            if receipt.get("duplicate_count"):
                entry["审核提示"] = (
                    f"重投记录被识别为重复采集点（回执 {receipt['receipt_id']} 留痕 "
                    f"{receipt['duplicate_count']} 条），点序与里程未变化（"
                    f"{receipt['distance_km']} km），无需核对新路线"
                )
            else:
                entry["审核提示"] = (
                    f"重投/更新后点序与回执 {receipt['receipt_id']}（v{receipt['version']}）一致，"
                    f"里程未变化（{receipt['distance_km']} km），无需核对新路线"
                )
            return entry, (
                f"{self.ENTITY}更新路线：点序无变化，沿用回执 {receipt['receipt_id']}，"
                f"继续确认当前已验证版本"
            )

        entry["status"] = "待更新"
        entry["pending"] = True
        entry["abnormal"] = False
        entry["审核提示"] = (
            f"补点形成新路线版本 {receipt['receipt_id']}（v{receipt['version']}），"
            f"新增点 {diff.get('added_point_ids', [])}，里程变化 "
            f"{diff.get('distance_delta_km', 0.0):+.2f} km，请核对新路线后再执行验证路线"
        )
        return entry, (
            f"{self.ENTITY}已接办迟到点并生成回执 {receipt['receipt_id']}，路线转为待更新，"
            f"请审核员核对新路线"
        )
