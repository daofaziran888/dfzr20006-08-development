<template>
  <section class="retrain-panel" data-testid="retrain-panel">
    <header class="retrain-head">
      <div>
        <h3>补训接续</h3>
        <p>
          演练补训建议在这里落到报名回执：同一演练同一班组只算一次有效补训，
          回执和课次已持久保存，服务重启后可按补训接续号继续办理。
        </p>
      </div>
      <span class="retrain-badge">{{ moduleKey === 'training_safe' ? '安全培训确认班组与办结' : '演练侧报名与接续' }}</span>
    </header>

    <p v-if="notice" class="retrain-notice" :class="{ error: noticeError }" data-testid="retrain-notice">
      {{ notice }}
    </p>

    <form class="retrain-lookup" @submit.prevent="lookup">
      <label>
        <span>补训接续号</span>
        <input v-model="lookupNo" data-testid="retrain-lookup-input" placeholder="如 BTX-D0002-001" />
      </label>
      <button class="btn" type="submit" data-testid="retrain-lookup-button">按接续号回查</button>
      <button class="btn ghost" type="button" data-testid="retrain-refresh" @click="refresh">刷新</button>
    </form>

    <template v-if="moduleKey === 'drill_record'">
      <table class="data-table retrain-table">
        <thead>
          <tr>
            <th>演练科目</th><th>评估得分</th><th>参演人数</th><th>补训建议</th>
            <th>已登记补训</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in drillRows" :key="`drill-${row.id}`" :data-testid="`retrain-drill-${row.id}`">
            <td>{{ row['演练科目'] }}</td>
            <td>{{ row['评估得分'] ?? '—' }}</td>
            <td>{{ row['参演人数'] }}</td>
            <td>{{ suggestions[Number(row.id)]?.补训建议 || '—' }}</td>
            <td>{{ suggestions[Number(row.id)]?.有效补训数 ?? 0 }}</td>
            <td class="row-actions">
              <button
                class="link"
                type="button"
                :data-testid="`retrain-enroll-open-${row.id}`"
                @click="openEnroll(row)"
              >
                登记补训
              </button>
              <button
                class="link"
                type="button"
                :data-testid="`retrain-drill-view-${row.id}`"
                @click="showDrill(Number(row.id))"
              >
                查看接续
              </button>
            </td>
          </tr>
        </tbody>
      </table>

      <form v-if="enrolling" class="retrain-form" @submit.prevent="submitEnroll">
        <h4>登记补训 · {{ enrolling['演练科目'] }}</h4>
        <label>
          <span>参训班组</span>
          <input v-model="enrollValues.班组" data-testid="retrain-enroll-team" required />
        </label>
        <label>
          <span>参训人数</span>
          <input v-model="enrollValues.参训人数" data-testid="retrain-enroll-count" required />
        </label>
        <label>
          <span>实际受理人数（可选）</span>
          <input v-model="enrollValues.实际受理人数" data-testid="retrain-enroll-accepted" />
        </label>
        <label>
          <span>负责人</span>
          <input v-model="enrollValues.负责人" data-testid="retrain-enroll-owner" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="enrolling = null">取消</button>
          <button class="btn primary" type="submit" data-testid="retrain-enroll-submit" :disabled="busy">
            提交报名
          </button>
        </div>
      </form>
    </template>

    <template v-else>
      <table class="data-table retrain-table">
        <thead>
          <tr>
            <th>补训接续号</th><th>班组</th><th>受理人数</th><th>归属</th>
            <th>办理状态</th><th>补训义务</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in obligations" :key="item.补训接续号" :data-testid="`retrain-obligation-${item.补训接续号}`">
            <td>{{ item.补训接续号 }}</td>
            <td>{{ item.班组 }}</td>
            <td>{{ item.实际受理人数 }}</td>
            <td>{{ item.归属 }}</td>
            <td>{{ item.办理状态 }}</td>
            <td>{{ item.已完训 ? '已完成' : '仍有补训义务' }}</td>
            <td class="row-actions">
              <button class="link" type="button" @click="select(item)">办理</button>
            </td>
          </tr>
          <tr v-if="!obligations.length">
            <td colspan="7" class="empty-state">当前没有待确认或待完训的补训报名</td>
          </tr>
        </tbody>
      </table>
    </template>

    <article v-if="selected" class="retrain-detail" data-testid="retrain-detail">
      <h4>
        {{ selected.补训接续号 }}
        <span class="retrain-chip" data-testid="retrain-ownership">{{ selected.归属 }}</span>
        <span class="retrain-chip" data-testid="retrain-stage">{{ selected.办理状态 }}</span>
      </h4>
      <dl>
        <div><dt>参训班组</dt><dd data-testid="retrain-detail-team">{{ selected.班组 }}</dd></div>
        <div><dt>实际受理人数</dt><dd data-testid="retrain-detail-accepted">{{ selected.实际受理人数 }}</dd></div>
        <div><dt>报名人</dt><dd>{{ selected.报名人 }}</dd></div>
        <div><dt>报名状态</dt><dd>{{ selected.状态 }}</dd></div>
        <div v-if="selected.课次"><dt>课次</dt><dd>{{ selected.课次['课次号'] }} · {{ selected.课次['状态'] }}</dd></div>
        <div v-else><dt>课次</dt><dd>尚未安排</dd></div>
        <div v-if="selected.演练待办"><dt>演练待办</dt><dd>{{ selected.演练待办['状态'] }}</dd></div>
        <div><dt>补训义务</dt><dd>{{ selected.已完训 ? '已履行' : '仍有补训义务' }}</dd></div>
      </dl>

      <div class="retrain-callout">
        <strong>旧演练依据</strong>
        <span data-testid="retrain-basis">
          {{ basisText }}
        </span>
        <small v-if="selected.演练已归档">该演练主记录已归档，依据仍取报名时固化的快照。</small>
        <small v-else>报名时固化，补录演练评分不会改写这份依据。</small>
      </div>

      <p v-if="detailMessage" class="retrain-notice" data-testid="retrain-detail-message">{{ detailMessage }}</p>

      <div class="row-actions">
        <button
          v-if="!selected.has_session && !selected.已完训"
          class="btn"
          type="button"
          data-testid="retrain-arrange"
          :disabled="busy"
          @click="arrange"
        >
          安排补训课次
        </button>
        <button
          v-if="selected.has_session && selected.办理状态 !== '已完训'"
          class="btn"
          type="button"
          data-testid="retrain-confirm"
          :disabled="busy"
          @click="confirmTeam"
        >
          确认参训班组
        </button>
        <button
          v-if="!selected.已完训"
          class="btn primary"
          type="button"
          data-testid="retrain-complete"
          :disabled="busy"
          @click="complete"
        >
          登记完训结论
        </button>
      </div>
    </article>

    <article v-if="drillView" class="retrain-drill-summary" data-testid="retrain-drill-summary">
      <h4>演练 {{ drillView.drill_id }} 的补训接续</h4>
      <p>{{ drillView.补训建议 || '该演练未产生补训建议' }}</p>
      <ul>
        <li v-for="item in drillView.报名" :key="item.补训接续号">
          {{ item.补训接续号 }} · {{ item.班组 }} · {{ item.实际受理人数 }} 人 ·
          {{ item.归属 }} · {{ item.办理状态 }} ·
          {{ item.已完训 ? '已完训' : '仍有补训义务' }}
        </li>
        <li v-if="!drillView.报名.length">尚无补训报名</li>
      </ul>
    </article>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'

import { listEntries } from '@/api/backend-service'
import {
  arrangeRetrain,
  completeRetrain,
  confirmRetrain,
  enrollRetrain,
  loadDrillRetrain,
  loadObligations,
  loadRetrain,
  lastContinuityNo,
  rememberContinuityNo,
  type DrillRetrainView,
  type RetrainRequestView,
  type RetrainResult,
} from '@/api/retrain'

const props = defineProps<{ moduleKey: string }>()

const notice = ref('')
const noticeError = ref(false)
const detailMessage = ref('')
const busy = ref(false)
const lookupNo = ref('')
const selected = ref<RetrainRequestView | null>(null)
const drillRows = ref<Record<string, unknown>[]>([])
const suggestions = reactive<Record<number, DrillRetrainView>>({})
const obligations = ref<RetrainRequestView[]>([])
const enrolling = ref<Record<string, unknown> | null>(null)
const enrollValues = reactive({ 班组: '', 参训人数: '', 实际受理人数: '', 负责人: '' })
const drillView = ref<DrillRetrainView | null>(null)

const basisText = computed(() => {
  const basis = selected.value?.依据快照 ?? {}
  const parts = [
    basis['演练科目'] ? `演练 ${basis['演练科目']}` : '',
    basis['演练日期'] ? `日期 ${basis['演练日期']}` : '',
    basis['评估得分'] !== undefined ? `得分 ${basis['评估得分']}` : '',
    basis['参演人数'] !== undefined ? `参演 ${basis['参演人数']} 人` : '',
    basis['触发建议'] ? `建议 ${basis['触发建议']}` : '',
  ]
  return parts.filter(Boolean).join(' · ') || '（无快照）'
})

function setNotice(message: string, error = false) {
  notice.value = message
  noticeError.value = error
}

function applyResult(result: RetrainResult) {
  if (!result.ok) {
    setNotice(result.message, true)
    return false
  }
  if (result.报名) selected.value = result.报名
  setNotice(result.message)
  detailMessage.value = result.message
  return true
}

async function refresh() {
  noticeError.value = false
  if (!lookupNo.value) lookupNo.value = lastContinuityNo()
  if (props.moduleKey === 'drill_record') {
    try {
      const payload = await listEntries('drill_record')
      drillRows.value = payload.items as unknown as Record<string, unknown>[]
      await Promise.all(
        drillRows.value.map(async (row) => {
          try {
            suggestions[Number(row.id)] = await loadDrillRetrain(Number(row.id))
          } catch {
            /* 单场演练读取失败不阻塞整个面板 */
          }
        }),
      )
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '演练列表读取失败', true)
    }
  } else {
    try {
      const payload = await loadObligations()
      obligations.value = payload.items
      const memoryNo = lastContinuityNo()
      if (memoryNo && !selected.value) {
        const known = payload.items.some((item) => item.补训接续号 === memoryNo)
        if (known) await showByNo(memoryNo)
      }
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '补训义务读取失败', true)
    }
  }
}

function openEnroll(row: Record<string, unknown>) {
  enrolling.value = row
  enrollValues.班组 = ''
  enrollValues.参训人数 = String(row['参演人数'] ?? '')
  enrollValues.实际受理人数 = ''
  enrollValues.负责人 = String(row['负责人'] ?? '')
}

async function submitEnroll() {
  if (!enrolling.value) return
  busy.value = true
  try {
    const result = await enrollRetrain({
      drill_id: Number(enrolling.value.id),
      班组: enrollValues.班组,
      参训人数: enrollValues.参训人数,
      实际受理人数: enrollValues.实际受理人数 || undefined,
      负责人: enrollValues.负责人,
    })
    if (applyResult(result)) {
      enrolling.value = null
      lookupNo.value = String(result.补训接续号 ?? '')
      if (result.补训接续号) rememberContinuityNo(String(result.补训接续号))
      await refresh()
      if (result.补训接续号) await showByNo(String(result.补训接续号))
    }
  } catch (error) {
    setNotice(error instanceof Error ? error.message : '报名失败', true)
  } finally {
    busy.value = false
  }
}

function select(item: RetrainRequestView) {
  selected.value = item
  detailMessage.value = ''
  lookupNo.value = item.补训接续号
}

async function showByNo(continuityNo: string) {
  try {
    const payload = await loadRetrain(continuityNo)
    if (!payload.ok) {
      setNotice(payload.message, true)
      return
    }
    selected.value = payload
    detailMessage.value = ''
    rememberContinuityNo(continuityNo)
  } catch (error) {
    setNotice(error instanceof Error ? error.message : '补训接续读取失败', true)
  }
}

async function lookup() {
  if (!lookupNo.value.trim()) {
    setNotice('请先填写补训接续号', true)
    return
  }
  await showByNo(lookupNo.value.trim())
}

async function showDrill(drillId: number) {
  try {
    drillView.value = await loadDrillRetrain(drillId)
    setNotice(`已加载演练 ${drillId} 的补训接续`)
  } catch (error) {
    setNotice(error instanceof Error ? error.message : '演练接续读取失败', true)
  }
}
async function arrange() {
  if (!selected.value) return
  busy.value = true
  try {
    applyResult(await arrangeRetrain(selected.value.补训接续号, {}))
    await showByNo(selected.value.补训接续号)
    await refresh()
  } catch (error) {
    setNotice(error instanceof Error ? error.message : '安排课次失败', true)
  } finally {
    busy.value = false
  }
}

async function confirmTeam() {
  if (!selected.value) return
  busy.value = true
  try {
    applyResult(await confirmRetrain(selected.value.补训接续号, {
      班组: selected.value.班组,
    }))
    await showByNo(selected.value.补训接续号)
    await refresh()
  } catch (error) {
    setNotice(error instanceof Error ? error.message : '确认班组失败', true)
  } finally {
    busy.value = false
  }
}

async function complete() {
  if (!selected.value) return
  busy.value = true
  try {
    applyResult(await completeRetrain(selected.value.补训接续号, {
      班组: selected.value.班组,
      完训结论: '补训完成',
    }))
    await showByNo(selected.value.补训接续号)
    await refresh()
  } catch (error) {
    setNotice(error instanceof Error ? error.message : '登记完训失败', true)
  } finally {
    busy.value = false
  }
}

onMounted(refresh)
watch(() => props.moduleKey, refresh)
</script>

<style scoped>
.retrain-panel { margin-top: 18px; border: 1px solid var(--border); border-radius: 10px; background: #fff; padding: 14px 16px; }
.retrain-head { display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; }
.retrain-head h3 { margin: 0; font-size: 15px; }
.retrain-head p { margin: 4px 0 0; color: var(--muted); font-size: 12px; max-width: 720px; }
.retrain-badge { font-size: 12px; color: var(--brand); background: #eaf2ff; border-radius: 999px; padding: 4px 10px; white-space: nowrap; }
.retrain-notice { margin: 10px 0 0; font-size: 13px; color: #1d4ed8; background: #eff6ff; border-radius: 6px; padding: 6px 10px; }
.retrain-notice.error { color: #b42318; background: #fef3f2; }
.retrain-lookup { display: flex; gap: 10px; align-items: flex-end; margin: 12px 0; flex-wrap: wrap; }
.retrain-lookup label span { display: block; font-size: 12px; color: var(--muted); }
.retrain-lookup input { border: 1px solid var(--border); border-radius: 6px; padding: 6px 8px; min-width: 240px; }
.retrain-table { margin-top: 8px; }
.retrain-form { margin-top: 14px; padding: 12px; border: 1px dashed var(--border); border-radius: 8px; display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-end; }
.retrain-form h4 { width: 100%; margin: 0 0 4px; font-size: 14px; }
.retrain-form label span { display: block; font-size: 12px; color: var(--muted); }
.retrain-form input { border: 1px solid var(--border); border-radius: 6px; padding: 6px 8px; }
.retrain-detail, .retrain-drill-summary { margin-top: 14px; padding: 12px; border: 1px solid var(--border); border-radius: 8px; background: #fafbfc; }
.retrain-detail h4, .retrain-drill-summary h4 { margin: 0 0 8px; font-size: 14px; display: flex; gap: 8px; align-items: center; }
.retrain-chip { font-size: 11px; font-weight: normal; padding: 2px 8px; border-radius: 999px; background: #e2e8f0; color: #334155; }
.retrain-detail dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 8px; margin: 0 0 10px; }
.retrain-detail dt { font-size: 12px; color: var(--muted); }
.retrain-detail dd { margin: 2px 0 0; font-size: 13px; }
.retrain-callout { display: flex; flex-direction: column; gap: 2px; padding: 8px 10px; background: #fff; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; margin-bottom: 10px; }
.retrain-callout small { color: var(--muted); font-size: 11px; }
.retrain-drill-summary ul { margin: 6px 0 0; padding-left: 18px; font-size: 13px; }
</style>
