"""时序路线回执：位置记录模块向迁徙路线模块交接的点序核定凭证。

乱序到达的位置记录必须先按「记录时间」重排，才能成为路线核定依据。
同一份路线的距离、起终点和来源清单必须来自同一次点序核定，即同一个回执
版本，验证台账与来源回查共用这一份不可变回执，不允许混用两个路线版本：

- 回执按追踪个体登记、按版本号留档；点序未变化时重复核定幂等返回原回执，
  迟到点入库后再次核定才签发新版本，旧版本（含已验证签认依据）不被覆盖。
- 同一采集点（设备编号 + 记录时间）重复提交只保留一次里程依据，重复登记
  记录在回执中列明，里程不重复累计。
- 任一已核定版本都可按回执内冻结的点序重算里程，用于回查当时的核定结果。
"""
from __future__ import annotations

import math
from copy import deepcopy
from datetime import datetime
from typing import Any

from app.store import store

# 回执登记台账：追踪个体 -> 按版本号顺序留档的回执（新版本只追加，不改旧版本）
_receipts: dict[str, list[dict[str, Any]]] = {}
# 路线验证台账：迁徙路线条目 id -> 历次验证签认记录（含当时冻结的回执快照）
_verifications: dict[int, list[dict[str, Any]]] = {}


def haversine_distance(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """计算两点间球面距离（km），Haversine 公式。"""
    radius = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return radius * c


def _parse_time(value: Any) -> datetime | None:
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _time_sort_key(row: dict[str, Any]) -> tuple[bool, datetime, str]:
    """排序键：可解析时间按时间先后，不可解析的排末尾并按原文兜底排序。"""
    raw = str(row.get("记录时间", "") or "")
    parsed = _parse_time(raw)
    return (parsed is None, parsed or datetime.max, raw)


def _parse_coordinate(value: Any) -> tuple[float, float] | None:
    coord = str(value or "").replace("°", ",").replace(" ", "")
    parts = [part for part in coord.split(",") if part != ""]
    if len(parts) < 2:
        return None
    try:
        return float(parts[0].strip()), float(parts[1].strip())
    except ValueError:
        return None


def _matched_locations(track_individual: str) -> list[dict[str, Any]]:
    """按与既有跨模块链路一致的匹配规则取回该追踪个体的位置记录。"""
    prefix = track_individual[:4]
    return [
        row for row in store.rows("location_record")
        if str(row.get("设备编号", "")).startswith(prefix)
        or track_individual in str(row.get("设备编号", ""))
    ]


def assemble_point_sequence(track_individual: str) -> dict[str, Any]:
    """核定时序点序：按记录时间重排、同采集点去重，并一次性算出全部路线要素。

    返回的距离、起终点、来源清单都来自同一条重排后的点序，保证口径一致。
    本函数只做核定、不落台账，便于聚合接口复用；落台账请走
    :func:`issue_route_receipt`。
    """
    all_locs = _matched_locations(track_individual)
    if not all_locs:
        return {
            "error": f"未找到追踪个体 {track_individual} 的位置数据",
            "location_count": 0,
        }

    ordered_rows = sorted(all_locs, key=_time_sort_key)

    points: list[dict[str, Any]] = []
    seen_collect_points: set[tuple[str, str]] = set()
    duplicate_submissions: list[dict[str, Any]] = []
    skipped_invalid = 0

    for row in ordered_rows:
        coord = _parse_coordinate(row.get("经纬度"))
        if coord is None:
            skipped_invalid += 1
            continue
        collect_point = (
            str(row.get("设备编号", "")).strip(),
            str(row.get("记录时间", "")).strip(),
        )
        # 同一采集点重复提交只算一次里程依据
        if collect_point in seen_collect_points:
            duplicate_submissions.append({
                "record_id": row.get("id"),
                "device_code": row.get("设备编号", ""),
                "record_time": row.get("记录时间", ""),
                "marked_duplicate": bool(row.get("重复提交")),
            })
            continue
        seen_collect_points.add(collect_point)
        points.append({
            "seq": len(points) + 1,
            "record_id": row.get("id"),
            "device_code": row.get("设备编号", ""),
            "record_time": row.get("记录时间", ""),
            "lat": coord[0],
            "lng": coord[1],
        })

    if len(points) < 2:
        return {
            "error": "位置数据不足以计算迁徙路线，至少需要2个有效坐标点",
            "location_count": len(all_locs),
            "point_count": len(points),
            "duplicate_count": len(duplicate_submissions),
            "skipped_invalid": skipped_invalid,
        }

    distance_km = round(sum(
        haversine_distance(
            points[i]["lat"], points[i]["lng"],
            points[i + 1]["lat"], points[i + 1]["lng"],
        )
        for i in range(len(points) - 1)
    ), 2)

    start = points[0]
    end = points[-1]
    via = points[len(points) // 2]

    return {
        "track_individual": track_individual,
        "points": points,
        "ordered_point_ids": [point["record_id"] for point in points],
        "point_count": len(points),
        "location_count": len(all_locs),
        "duplicate_submissions": duplicate_submissions,
        "duplicate_count": len(duplicate_submissions),
        "skipped_invalid": skipped_invalid,
        "distance_km": distance_km,
        "start_region": f"({start['lat']:.2f},{start['lng']:.2f})",
        "via_region": f"({via['lat']:.2f},{via['lng']:.2f})",
        "end_region": f"({end['lat']:.2f},{end['lng']:.2f})",
        "record_period": f"{start['record_time']} 至 {end['record_time']}",
    }


def _build_receipt(sequence: dict[str, Any], version: int) -> dict[str, Any]:
    receipt_key = sequence["track_individual"]
    return {
        "receipt_id": f"RCPT-{receipt_key}-v{version}",
        "receipt_key": receipt_key,
        "version": version,
        "track_individual": receipt_key,
        "issued_at": datetime.now().isoformat(timespec="seconds"),
        "point_count": sequence["point_count"],
        "ordered_point_ids": list(sequence["ordered_point_ids"]),
        "points": deepcopy(sequence["points"]),
        "distance_km": sequence["distance_km"],
        "start_region": sequence["start_region"],
        "via_region": sequence["via_region"],
        "end_region": sequence["end_region"],
        "record_period": sequence["record_period"],
        "duplicate_submissions": deepcopy(sequence["duplicate_submissions"]),
        "duplicate_count": sequence["duplicate_count"],
        "change_from_previous": None,
    }


def _diff_sequences(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    old_ids = list(old["ordered_point_ids"])
    new_ids = list(new["ordered_point_ids"])
    old_set, new_set = set(old_ids), set(new_ids)
    return {
        "previous_version": old["version"],
        "previous_receipt_id": old["receipt_id"],
        "added_point_ids": [rid for rid in new_ids if rid not in old_set],
        "removed_point_ids": [rid for rid in old_ids if rid not in new_set],
        "order_changed": old_ids != [rid for rid in new_ids if rid in old_set],
        "previous_distance_km": old["distance_km"],
        "current_distance_km": new["distance_km"],
        "distance_delta_km": round(new["distance_km"] - old["distance_km"], 2),
    }


def issue_route_receipt(track_individual: str) -> dict[str, Any]:
    """核定并登记时序路线回执（幂等：点序不变不签发新版本）。

    迟到点补录后点序发生变化时才追加新版本，历史回执原样留档；
    验证路线与更新路线入口都通过本函数接办迟到点。
    """
    sequence = assemble_point_sequence(track_individual)
    if "error" in sequence:
        return sequence

    history = _receipts.setdefault(track_individual, [])
    duplicate_ids = [item["record_id"] for item in sequence["duplicate_submissions"]]
    if history:
        latest = history[-1]
        latest_dup_ids = [item["record_id"] for item in latest["duplicate_submissions"]]
        if (
            latest["ordered_point_ids"] == sequence["ordered_point_ids"]
            and latest_dup_ids == duplicate_ids
        ):
            return {
                "created": False,
                "changed": False,
                "receipt": latest,
                "message": f"点序与回执 {latest['receipt_id']} 完全一致，沿用该版本，不重复签发",
            }
        receipt = _build_receipt(sequence, len(history) + 1)
        receipt["change_from_previous"] = _diff_sequences(latest, receipt)
    else:
        receipt = _build_receipt(sequence, 1)
    history.append(receipt)
    return {
        "created": True,
        "changed": True,
        "receipt": receipt,
        "message": (
            f"已签发时序路线回执 {receipt['receipt_id']}，"
            f"按记录时间核定 {receipt['point_count']} 个点，里程 {receipt['distance_km']} km"
        ),
    }


def list_route_receipts(track_individual: str) -> list[dict[str, Any]]:
    """回查该追踪个体全部回执版本（含已验证历史版本）。"""
    return [deepcopy(receipt) for receipt in _receipts.get(track_individual, [])]


def get_route_receipt(track_individual: str, version: int | None = None) -> dict[str, Any]:
    """取回指定版本回执；不传版本号返回最新版本。来源详情回查走这里。"""
    history = _receipts.get(track_individual, [])
    if not history:
        return {"error": f"追踪个体 {track_individual} 尚无时序路线回执"}
    if version is None:
        return deepcopy(history[-1])
    for receipt in history:
        if receipt["version"] == version:
            return deepcopy(receipt)
    return {"error": f"追踪个体 {track_individual} 的回执版本 v{version} 不存在"}


def recompute_receipt_distance(
    track_individual: str, version: int | None = None
) -> dict[str, Any]:
    """按已核定回执冻结的点序重算该路线版本的里程。"""
    receipt = get_route_receipt(track_individual, version)
    if "error" in receipt:
        return receipt
    points = receipt["points"]
    recomputed = round(sum(
        haversine_distance(
            points[i]["lat"], points[i]["lng"],
            points[i + 1]["lat"], points[i + 1]["lng"],
        )
        for i in range(len(points) - 1)
    ), 2)
    return {
        "receipt_id": receipt["receipt_id"],
        "version": receipt["version"],
        "ordered_point_ids": list(receipt["ordered_point_ids"]),
        "stored_distance_km": receipt["distance_km"],
        "recomputed_distance_km": recomputed,
        "distance_match": recomputed == receipt["distance_km"],
    }


def record_verification(track_id: int, receipt: dict[str, Any], action: str) -> dict[str, Any]:
    """在路线验证台账登记一次签认，冻结当时采用的回执点序快照。"""
    ledger = _verifications.setdefault(track_id, [])
    record = {
        "track_id": track_id,
        "action": action,
        "receipt_id": receipt["receipt_id"],
        "receipt_version": receipt["version"],
        "ordered_point_ids": list(receipt["ordered_point_ids"]),
        "distance_km": receipt["distance_km"],
        "verified_at": datetime.now().isoformat(timespec="seconds"),
        "receipt_snapshot": deepcopy(receipt),
    }
    ledger.append(record)
    return deepcopy(record)


def get_verification_ledger(track_id: int) -> dict[str, Any]:
    """取回某条迁徙路线的验证台账，含每次签认当时的点序依据。"""
    ledger = _verifications.get(track_id, [])
    if not ledger:
        return {"error": f"迁徙路线 {track_id} 尚无验证签认记录", "verifications": []}
    return {
        "track_id": track_id,
        "verifications": [deepcopy(item) for item in ledger],
        "latest_verification": deepcopy(ledger[-1]),
    }
