<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <template v-for="row in rows" :key="String(row.id)">
        <tr :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="isMigrationTrack"
              class="link"
              type="button"
              :data-testid="`receipt-${row.id}`"
              @click="toggleReceiptPanel(row)"
            >
              {{ expandedTrackId === row.id ? '收起回执' : '回执台账' }}
            </button>
          </td>
        </tr>
        <tr v-if="isMigrationTrack && expandedTrackId === row.id">
          <td :colspan="meta.fields.length + 2" class="receipt-panel">
            <div v-if="receiptLoading" class="receipt-hint">回执加载中…</div>
            <div v-else-if="receiptError" class="error-text">{{ receiptError }}</div>
            <div v-else-if="!receipts.length" class="receipt-hint">
              该路线尚未核定时序路线回执，执行「验证路线」或「更新路线」后即可查看点序依据
            </div>
            <div v-else class="receipt-body" :data-testid="`receipt-panel-${row.id}`">
              <p v-if="row['审核提示']" class="receipt-audit" data-testid="audit-hint">
                <strong>审核提示：</strong>{{ row['审核提示'] }}
              </p>
              <div class="receipt-toolbar">
                <button class="btn small" type="button" data-testid="issue-receipt" @click="issueReceipt(row)">
                  接办迟到点/重核回执
                </button>
                <button class="btn small" type="button" data-testid="load-ledger" @click="loadLedger(row)">
                  刷新验证台账
                </button>
              </div>
              <table class="receipt-table">
                <thead>
                  <tr>
                    <th>回执版本</th>
                    <th>点序（来源记录ID）</th>
                    <th>里程(km)</th>
                    <th>采集时段</th>
                    <th>重复采集点</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="receipt in receipts" :key="receipt.receipt_id" :data-testid="`receipt-row-${receipt.version}`">
                    <td>{{ receipt.receipt_id }}</td>
                    <td class="point-order">{{ receipt.ordered_point_ids.join(' → ') }}</td>
                    <td>{{ receipt.distance_km }}</td>
                    <td>{{ receipt.record_period }}</td>
                    <td>{{ receipt.duplicate_count }}</td>
                    <td>
                      <button class="link" type="button" :data-testid="`recompute-${receipt.version}`" @click="recompute(row, receipt.version)">
                        重算里程
                      </button>
                    </td>
                  </tr>
                </tbody>
              </table>
              <p v-if="recomputeResult" class="receipt-hint" data-testid="recompute-result">{{ recomputeResult }}</p>
              <section v-if="ledger && ledger.verifications?.length" class="ledger-block">
                <h4>路线验证台账（每次签认冻结当时点序）</h4>
                <ul>
                  <li v-for="(item, index) in ledger.verifications" :key="`${item.receipt_id}-${index}`">
                    第{{ index + 1 }}次 · {{ item.action }} · {{ item.receipt_id }} ·
                    点序 {{ item.ordered_point_ids.join(' → ') }} · 里程 {{ item.distance_km }} km ·
                    {{ item.verified_at }}
                  </li>
                </ul>
              </section>
            </div>
          </td>
        </tr>
        </template>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  getTrackVerificationLedger,
  issueRouteReceipt,
  listEntries,
  listRouteReceipts,
  moduleMeta,
  recomputeRouteReceiptDistance,
  runAction as applyAction,
} from '@/api/backend-service'
import type {
  DistanceRecompute,
  ReceiptIssueResult,
  RouteReceipt,
  VerificationLedger,
} from '@/domain/migration_track'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const isMigrationTrack = props.moduleKey === 'migration_track'
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const expandedTrackId = ref<number | null>(null)
const receipts = ref<RouteReceipt[]>([])
const ledger = ref<VerificationLedger | null>(null)
const receiptLoading = ref(false)
const receiptError = ref('')
const recomputeResult = ref('')
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    errorMessage.value = result.message
    await reload()
    // 迁徙路线动作会消费时序路线回执，展开面板同步刷新到最新版本
    if (isMigrationTrack && expandedTrackId.value === Number(row.id)) {
      await refreshReceiptPanel(row)
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function toggleReceiptPanel(row: EntryRow) {
  if (expandedTrackId.value === Number(row.id)) {
    expandedTrackId.value = null
    return
  }
  expandedTrackId.value = Number(row.id)
  await refreshReceiptPanel(row)
}

async function refreshReceiptPanel(row: EntryRow) {
  receiptLoading.value = true
  receiptError.value = ''
  recomputeResult.value = ''
  ledger.value = null
  try {
    const individual = String(row['追踪个体'] ?? '')
    const [receiptPayload, ledgerPayload] = await Promise.allSettled([
      listRouteReceipts(individual),
      getTrackVerificationLedger(Number(row.id)),
    ])
    if (receiptPayload.status === 'fulfilled') {
      receipts.value = (receiptPayload.value.receipts ?? []) as RouteReceipt[]
    } else {
      receipts.value = []
      receiptError.value = '时序路线回执读取失败'
    }
    if (ledgerPayload.status === 'fulfilled') {
      ledger.value = ledgerPayload.value as VerificationLedger
    }
  } finally {
    receiptLoading.value = false
  }
}

async function issueReceipt(row: EntryRow) {
  receiptError.value = ''
  try {
    const result = (await issueRouteReceipt(String(row['追踪个体'] ?? ''))) as ReceiptIssueResult
    errorMessage.value = result.message
    await refreshReceiptPanel(row)
  } catch (error) {
    receiptError.value = error instanceof Error ? error.message : '回执签发失败'
  }
}

async function loadLedger(row: EntryRow) {
  receiptError.value = ''
  try {
    ledger.value = (await getTrackVerificationLedger(Number(row.id))) as VerificationLedger
  } catch (error) {
    receiptError.value = error instanceof Error ? error.message : '验证台账读取失败'
  }
}

async function recompute(row: EntryRow, version: number) {
  receiptError.value = ''
  try {
    const result = (await recomputeRouteReceiptDistance(
      String(row['追踪个体'] ?? ''),
      version,
    )) as DistanceRecompute
    recomputeResult.value = `回执 ${result.receipt_id} 按冻结点序重算里程 ${result.recomputed_distance_km} km，`
      + (result.distance_match ? '与台账里程一致' : `与台账 ${result.stored_distance_km} km 不一致，请核查`)
  } catch (error) {
    receiptError.value = error instanceof Error ? error.message : '里程重算失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
