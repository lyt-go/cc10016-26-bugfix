/**
 * 迁徙路线领域逻辑：时序路线回执与验证台账的展示约定。
 *
 * 后端把位置记录按记录时间重排后签发不可变的时序路线回执（RCPT-*），
 * 同一份路线的距离、起终点和来源清单必须来自同一个回执版本。本文件只
 * 承载展示口径，真实核定与版本留档在后端 app/route_receipt.py 完成。
 */

export type RoutePoint = {
  seq: number
  record_id: number
  device_code: string
  record_time: string
  lat: number
  lng: number
}

export type DuplicateSubmission = {
  record_id: number
  device_code: string
  record_time: string
  marked_duplicate: boolean
}

export type ReceiptChange = {
  previous_version: number
  previous_receipt_id: string
  added_point_ids: number[]
  removed_point_ids: number[]
  order_changed: boolean
  previous_distance_km: number
  current_distance_km: number
  distance_delta_km: number
} | null

export type RouteReceipt = {
  receipt_id: string
  receipt_key: string
  version: number
  track_individual: string
  issued_at: string
  point_count: number
  ordered_point_ids: number[]
  points: RoutePoint[]
  distance_km: number
  start_region: string
  via_region: string
  end_region: string
  record_period: string
  duplicate_submissions: DuplicateSubmission[]
  duplicate_count: number
  change_from_previous: ReceiptChange
}

export type ReceiptIssueResult = {
  created: boolean
  changed: boolean
  receipt: RouteReceipt
  message: string
}

export type VerificationRecord = {
  track_id: number
  action: string
  receipt_id: string
  receipt_version: number
  ordered_point_ids: number[]
  distance_km: number
  verified_at: string
  receipt_snapshot: RouteReceipt
}

export type VerificationLedger = {
  track_id: number
  verifications: VerificationRecord[]
  latest_verification: VerificationRecord
}

export type DistanceRecompute = {
  receipt_id: string
  version: number
  ordered_point_ids: number[]
  stored_distance_km: number
  recomputed_distance_km: number
  distance_match: boolean
}

/** 审核提示：告诉审核员这次该确认哪一版、是否要核对新路线。 */
export function describeReceiptChange(receipt: RouteReceipt): string {
  const change = receipt.change_from_previous
  if (!change) {
    return `回执 ${receipt.receipt_id} 为首个核定版本，按记录时间核定 ${receipt.point_count} 个点`
  }
  const sign = change.distance_delta_km > 0 ? '+' : ''
  return (
    `新版本 ${receipt.receipt_id} 新增点 ${change.added_point_ids.join('、') || '无'}，` +
    `里程 ${change.previous_distance_km} → ${change.current_distance_km} km` +
    `（${sign}${change.distance_delta_km} km），请核对新路线`
  )
}

/** 把回执点序渲染成「序号 时间(坐标)」的人工核对文本。 */
export function formatPointSequence(receipt: RouteReceipt): string {
  return receipt.points
    .map((point) => `#${point.seq} ${point.record_time} (${point.lat},${point.lng}) ←记录${point.record_id}`)
    .join('\n')
}
