"""时序路线回执端到端业务测试。

复现题述场景：
  1. 同一条路线先登记 11 时、9 时两个点（乱序到达），验证请求随即到达，
     10 时的迟到点仍在入库途中；
  2. 验证必须消费位置记录模块跨模块交来的时序路线回执，来源清单与
     路线验证台账点序一致，距离/起终点/来源来自同一次点序核定；
  3. 补入 10 时偏离直线的点后自然曲线路径里程增大，审核员能从验证或
     更新入口接办迟到点，并知道该确认哪一版、是否核对新路线；
  4. 同一采集点重复提交只算一次里程依据；
  5. 历史已验证版本签认依据可回查、可按当时点序重算里程，不受新补录覆盖；
  6. 重投 10 时记录幂等，不产生新版本、不重复计里程。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import route_receipt
from app.cross_module import build_migration_from_locations
from app.routers import cross_module as cross_router
from app.services import service_for


# 复现专用设备与追踪个体，避免与种子数据互相干扰。
# 跨模块匹配以追踪个体前 4 字符为设备号前缀，因此每个用例使用 4 字符
# 完全唯一的设备号，并以该设备号作为追踪个体名。
DEVICE_PREFIX = "L9T"
# 9 时与 11 时在同一经度上（直线），10 时偏离直线形成自然曲线路径
POINT_09 = ("30.0000", "100.0000", "2026-11-28 09:00")
POINT_10 = ("30.1000", "100.0500", "2026-11-28 10:00")
POINT_11 = ("30.2000", "100.0000", "2026-11-28 11:00")


class TestTimedRouteReceipt(unittest.TestCase):
    """时序路线回执：乱序点序核定、版本留档与验证台账。"""

    _seq = 0

    def setUp(self) -> None:
        # 每个用例使用独立 4 字符设备号，回执/台账与位置数据互不污染
        TestTimedRouteReceipt._seq += 1
        self.device = f"{DEVICE_PREFIX}{TestTimedRouteReceipt._seq:01d}"
        self.individual = self.device

    def _add_raw(self, lat: str, lng: str, record_time: str) -> dict:
        svc = service_for("location_record")
        entry, missing = svc.create_entry({
            "设备编号": self.device,
            "经纬度": f"{lat},{lng}",
            "海拔高度": "3000",
            "记录时间": record_time,
            "数据来源": "GPS项圈",
        })
        assert not missing
        return entry

    def _create_track(self) -> int:
        svc = service_for("migration_track")
        entry, missing = svc.create_entry({
            "追踪个体": self.individual,
            "起点区域": "待核定",
            "途经区域": "待核定",
        })
        assert not missing
        return int(entry["id"])

    def test_out_of_order_points_produce_time_ordered_receipt(self):
        """依次登记 11 时与 9 时：回执必须按记录时间核定，起点对应 9 时。"""
        self._add_raw(*POINT_11)
        self._add_raw(*POINT_09)
        track_id = self._create_track()

        svc = service_for("migration_track")
        entry, message = svc.run_action(track_id, "验证路线")
        self.assertIsNotNone(entry, message)

        receipt = route_receipt.get_route_receipt(self.individual)
        self.assertEqual(receipt["version"], 1)
        # 实际点序按记录时间而非入库顺序：9 时在前、11 时在后
        self.assertEqual(
            [p["record_time"] for p in receipt["points"]],
            [POINT_09[2], POINT_11[2]],
        )
        # 起点必须对应采集时段最早的 9 时点，而非先入库的 11 时点
        self.assertTrue(receipt["start_region"].startswith("(30.00"))
        self.assertTrue(receipt["end_region"].startswith("(30.20"))

    def test_source_list_matches_verification_ledger_order(self):
        """来源清单、聚合结果与验证台账必须共用同一份点序。"""
        self._add_raw(*POINT_11)
        self._add_raw(*POINT_09)
        track_id = self._create_track()

        svc = service_for("migration_track")
        entry, _ = svc.run_action(track_id, "验证路线")
        receipt = route_receipt.get_route_receipt(self.individual)
        ledger = route_receipt.get_verification_ledger(track_id)
        aggregate = build_migration_from_locations(self.individual)

        self.assertEqual(entry["来源清单"], receipt["ordered_point_ids"])
        self.assertEqual(
            ledger["latest_verification"]["ordered_point_ids"],
            receipt["ordered_point_ids"],
        )
        self.assertEqual(aggregate["source_records"], receipt["ordered_point_ids"])
        # 距离与起终点在三处口径完全一致
        self.assertEqual(float(entry["迁徙距离"]), receipt["distance_km"])
        self.assertEqual(aggregate["distance_km"], receipt["distance_km"])
        self.assertEqual(entry["起点区域"], receipt["start_region"])
        self.assertEqual(ledger["latest_verification"]["distance_km"], receipt["distance_km"])

    def test_late_point_increases_distance_and_creates_new_version(self):
        """补入 10 时偏离点：里程增大、签发 v2，v1 签认依据仍可回查。"""
        self._add_raw(*POINT_11)
        self._add_raw(*POINT_09)
        track_id = self._create_track()
        svc = service_for("migration_track")

        entry_v1, _ = svc.run_action(track_id, "验证路线")
        receipt_v1 = route_receipt.get_route_receipt(self.individual, 1)
        distance_v1 = receipt_v1["distance_km"]

        # 10 时迟到点入库（偏离 9-11 时直线）
        self._add_raw(*POINT_10)

        # 从验证入口接办迟到点
        entry_v2, message_v2 = svc.run_action(track_id, "验证路线")
        self.assertIsNotNone(entry_v2, message_v2)
        receipt_v2 = route_receipt.get_route_receipt(self.individual)
        self.assertEqual(receipt_v2["version"], 2)
        self.assertEqual(
            [p["record_time"] for p in receipt_v2["points"]],
            [POINT_09[2], POINT_10[2], POINT_11[2]],
        )
        # 自然曲线路径补点后里程增大
        self.assertGreater(receipt_v2["distance_km"], distance_v1)
        self.assertEqual(
            receipt_v2["change_from_previous"]["added_point_ids"],
            [receipt_v2["points"][1]["record_id"]],
        )
        # 审核员知道该确认哪一版、是否核对新路线
        self.assertIn("v2", entry_v2["审核提示"])
        self.assertIn("核对新路线", entry_v2["审核提示"])
        self.assertIn(str(receipt_v2["distance_km"]), entry_v2["审核提示"])

        # 历史 v1 签认依据不受新补录覆盖
        frozen_v1 = route_receipt.get_route_receipt(self.individual, 1)
        self.assertEqual(len(frozen_v1["points"]), 2)
        self.assertEqual(frozen_v1["distance_km"], distance_v1)
        ledger = route_receipt.get_verification_ledger(track_id)
        self.assertEqual(len(ledger["verifications"]), 2)
        self.assertEqual(ledger["verifications"][0]["receipt_version"], 1)
        self.assertEqual(
            ledger["verifications"][0]["receipt_snapshot"]["ordered_point_ids"],
            receipt_v1["ordered_point_ids"],
        )

    def test_recompute_distance_for_any_approved_version(self):
        """查询任一已核定路线点序时，可按冻结点序重算里程且与台账一致。"""
        self._add_raw(*POINT_11)
        self._add_raw(*POINT_09)
        track_id = self._create_track()
        svc = service_for("migration_track")
        svc.run_action(track_id, "验证路线")
        distance_v1 = route_receipt.get_route_receipt(self.individual, 1)["distance_km"]

        self._add_raw(*POINT_10)
        svc.run_action(track_id, "验证路线")

        recomputed_v1 = route_receipt.recompute_receipt_distance(self.individual, 1)
        self.assertTrue(recomputed_v1["distance_match"])
        self.assertEqual(recomputed_v1["recomputed_distance_km"], distance_v1)

        recomputed_v2 = route_receipt.recompute_receipt_distance(self.individual, 2)
        self.assertTrue(recomputed_v2["distance_match"])
        self.assertGreater(recomputed_v2["recomputed_distance_km"], distance_v1)

    def test_duplicate_collection_point_counts_once(self):
        """同一采集点重复提交只算一次里程依据，重复记录留痕。"""
        first = self._add_raw(*POINT_09)
        duplicate = self._add_raw(*POINT_09)
        self._add_raw(*POINT_11)

        # 登记侧已标记重复提交
        self.assertTrue(duplicate["重复提交"])
        self.assertEqual(duplicate["重复于记录"], first["id"])

        issued = route_receipt.issue_route_receipt(self.individual)
        receipt = issued["receipt"]
        self.assertEqual(receipt["point_count"], 2)
        self.assertEqual(receipt["duplicate_count"], 1)
        self.assertEqual(
            receipt["duplicate_submissions"][0]["record_id"], duplicate["id"],
        )
        # 重投不改变点序时幂等返回原回执
        again = route_receipt.issue_route_receipt(self.individual)
        self.assertFalse(again["created"])
        self.assertEqual(again["receipt"]["version"], receipt["version"])

    def test_late_duplicate_after_verification_leaves_trace_without_new_route(self):
        """验证后重投同采集点：留痕新回执版本，但点序/里程不变、路线无需重核。"""
        self._add_raw(*POINT_11)
        self._add_raw(*POINT_09)
        track_id = self._create_track()
        svc = service_for("migration_track")
        svc.run_action(track_id, "验证路线")
        v1 = route_receipt.get_route_receipt(self.individual)

        # 验证之后才重投 9 时记录
        duplicate = self._add_raw(*POINT_09)
        self.assertTrue(duplicate["重复提交"])
        issued = route_receipt.issue_route_receipt(self.individual)
        self.assertTrue(issued["created"])
        new_receipt = issued["receipt"]
        self.assertEqual(new_receipt["version"], v1["version"] + 1)
        # 点序与里程保持 v1 口径，仅重复留痕增加
        self.assertEqual(new_receipt["ordered_point_ids"], v1["ordered_point_ids"])
        self.assertEqual(new_receipt["distance_km"], v1["distance_km"])
        self.assertEqual(new_receipt["duplicate_count"], 1)
        self.assertEqual(
            new_receipt["duplicate_submissions"][0]["record_id"], duplicate["id"],
        )
        # 更新入口接办后路线仍为已验证，提示无需核对新路线
        entry, _ = svc.run_action(track_id, "更新路线")
        self.assertEqual(entry["status"], "已验证")
        self.assertIn("重复采集点", entry["审核提示"])
        self.assertEqual(float(entry["迁徙距离"]), v1["distance_km"])

    def test_update_entry_accepts_late_point_and_then_verify(self):
        """更新路线入口同样接办迟到点；点序未变时维持已验证、不制造新版本。"""
        self._add_raw(*POINT_11)
        self._add_raw(*POINT_09)
        track_id = self._create_track()
        svc = service_for("migration_track")
        svc.run_action(track_id, "验证路线")

        # 重投既有 9 时记录：点序与里程无变化，仅重复留痕并签发留痕版本
        self._add_raw(*POINT_09)
        entry, message = svc.run_action(track_id, "更新路线")
        self.assertEqual(entry["status"], "已验证")
        trace_receipt = route_receipt.get_route_receipt(self.individual)
        self.assertEqual(trace_receipt["version"], 2)
        self.assertEqual(trace_receipt["duplicate_count"], 1)
        self.assertIn("无需核对新路线", entry["审核提示"])

        # 10 时迟到点：更新入口接办并转待更新
        self._add_raw(*POINT_10)
        entry, message = svc.run_action(track_id, "更新路线")
        self.assertEqual(entry["status"], "待更新")
        self.assertEqual(route_receipt.get_route_receipt(self.individual)["version"], 3)
        self.assertIn("核对新路线", entry["审核提示"])

        entry, _ = svc.run_action(track_id, "验证路线")
        self.assertEqual(entry["status"], "已验证")
        # 再次验证同一签认点序（留痕版本）：沿用签认依据、无需核对新路线
        entry, _ = svc.run_action(track_id, "验证路线")
        self.assertIn("继续确认", entry["审核提示"])
        self.assertIn("无需核对新路线", entry["审核提示"])

    def test_repost_late_point_is_idempotent(self):
        """全流程后重投 10 时记录：点序与里程不变，仅重复留痕，验证台账签认点序不变。"""
        self._add_raw(*POINT_11)
        self._add_raw(*POINT_09)
        track_id = self._create_track()
        svc = service_for("migration_track")
        svc.run_action(track_id, "验证路线")
        self._add_raw(*POINT_10)
        svc.run_action(track_id, "验证路线")

        before = route_receipt.get_route_receipt(self.individual)
        ledger_before = route_receipt.get_verification_ledger(track_id)
        self._add_raw(*POINT_10)  # 重投 10 时
        issued = route_receipt.issue_route_receipt(self.individual)
        after = issued["receipt"]

        # 点序与里程口径完全不变，只新增重复留痕
        self.assertEqual(after["ordered_point_ids"], before["ordered_point_ids"])
        self.assertEqual(after["distance_km"], before["distance_km"])
        self.assertEqual(after["duplicate_count"], before["duplicate_count"] + 1)
        # 再次核定（重复清单也未变）严格幂等，不再签发
        again = route_receipt.issue_route_receipt(self.individual)
        self.assertFalse(again["created"])
        self.assertEqual(again["receipt"]["version"], after["version"])
        # 验证台账在未重新验证前保持原签认记录
        self.assertEqual(
            route_receipt.get_verification_ledger(track_id)["verifications"],
            ledger_before["verifications"],
        )

    def test_http_routes_expose_receipt_ledger_and_distance(self):
        """路由层可签发/回查回执、查验证台账并重算里程。"""
        self._add_raw(*POINT_11)
        self._add_raw(*POINT_09)
        track_id = self._create_track()
        service = service_for("migration_track")
        service.run_action(track_id, "验证路线")

        list_resp = cross_router.list_route_receipts(self.individual)
        receipts = list_resp["receipts"]
        self.assertEqual(len(receipts), 1)

        detail = cross_router.get_route_receipt(self.individual, 1)
        self.assertEqual(detail["receipt_id"], receipts[0]["receipt_id"])

        distance = cross_router.recompute_route_receipt_distance(self.individual, 1)
        self.assertTrue(distance["distance_match"])

        ledger = cross_router.get_track_verification_ledger(track_id)
        self.assertEqual(
            ledger["latest_verification"]["ordered_point_ids"],
            receipts[0]["ordered_point_ids"],
        )

        issue = cross_router.issue_route_receipt(self.individual)
        self.assertFalse(issue["created"])

        from fastapi import HTTPException
        with self.assertRaises(HTTPException):
            cross_router.get_route_receipt(self.individual, 99)


if __name__ == "__main__":
    unittest.main(verbosity=2)
