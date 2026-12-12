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
        <button v-if="meta.templatePath" class="btn" data-testid="download-template" type="button" @click="downloadTemplate">
          下载导入模板
        </button>
        <button v-if="meta.importPath" class="btn" data-testid="open-import" type="button" @click="openImport">
          导入回执文件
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

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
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
            <a
              v-if="meta.sheetPath"
              class="link"
              :data-testid="`sheet-${row.id}`"
              :href="sheetUrl(row)"
              :download="`task-${row.id}-receipt.csv`"
            >
              导出回执表
            </a>
            <button
              v-if="meta.showSettlement && row.status !== '已结清'"
              class="link"
              data-testid="view-evidence"
              type="button"
              @click="loadEvidence(row)"
            >
              查看结清证据
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="showImport" class="modal-backdrop" data-testid="import-modal">
      <form class="modal" @submit.prevent="submitImport">
        <h3>导入{{ meta.name }}回执</h3>
        <p class="page-desc">
          同一派工同一田块只记一次实测；已结清地段保留首次回执和车辆，补交不会重开已结地段。
        </p>
        <label class="create-field">
          <span>对应作业单</span>
          <select v-model="importTaskId" data-testid="import-task">
            <option value="">按文件里的派工单号匹配</option>
            <option v-for="task in taskOptions" :key="task.id" :value="String(task.id)">
              {{ task.登记编号 }} · {{ task.作业田块 || task.田块编号 }}
            </option>
          </select>
        </label>
        <label class="create-field">
          <span>回执文件（CSV）</span>
          <input ref="fileInput" data-testid="import-file" type="file" accept=".csv,text/csv" @change="onFileChange" />
        </label>
        <div v-if="importPreview.length" class="import-preview" data-testid="import-preview">
          <p>识别到 {{ importPreview.length }} 行实测；未填深度或旋耕次数的行会记入待补测。</p>
          <ul>
            <li v-for="(line, index) in importPreview.slice(0, 8)" :key="index">
              {{ line.田块 || '（无田块）' }}：{{ line.实测深度厘米 || '缺深度' }} / {{ line.旋耕次数 || '缺次数' }} 次
              · {{ line.执行车辆 || '未填车辆' }}
            </li>
          </ul>
        </div>
        <div class="page-actions">
          <button class="btn" type="button" @click="showImport = false">取消</button>
          <button class="btn primary" data-testid="submit-import" type="submit" :disabled="!importFile || importing">
            {{ importing ? '导入中…' : '确认导入' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="evidence" class="modal-backdrop" data-testid="evidence-modal">
      <div class="modal">
        <h3>结清证据 · {{ evidence.dispatch_no }}</h3>
        <p class="page-desc">{{ evidence.settle?.message || evidence.progress?.task_status }}</p>
        <p class="page-desc" data-testid="evidence-signed">
          已签收时点：{{ evidence.progress?.signed_at || '—' }}；
          可先行结清：{{ (evidence.progress?.completable_plots || []).join('、') || '无' }}
        </p>
        <table class="data-table">
          <thead>
            <tr><th>田块</th><th>状态</th><th>实测深度</th><th>旋耕次数</th><th>执行车辆</th><th>缺项</th></tr>
          </thead>
          <tbody>
            <tr v-for="row in evidence.rows" :key="row.田块" :data-testid="`evidence-${row.田块}`">
              <td>{{ row.田块 }}</td>
              <td>{{ row.状态 }}</td>
              <td>{{ row.实测深度厘米 || '—' }}</td>
              <td>{{ row.旋耕次数 || '—' }}</td>
              <td>{{ row.执行车辆 || '—' }}</td>
              <td>{{ row.缺项?.length ? row.缺项.join('、') : '—' }}</td>
            </tr>
          </tbody>
        </table>
        <p v-if="evidence.incomplete?.length" class="error-text" data-testid="evidence-owed">
          欠：{{ owedText }}
        </p>
        <div class="page-actions">
          <button class="btn" type="button" @click="evidence = null">关闭</button>
        </div>
      </div>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>

    <div v-if="crossLinks.length" class="cross-module">
      <h3>跨模块联动</h3>
      <div class="cross-grid">
        <article v-for="link in crossLinks" :key="link.label" class="cross-card">
          <h4>{{ link.label }}</h4>
          <button class="btn small" data-testid="cross-fetch" type="button" @click="fetchCrossData(link.endpoint)">
            加载数据
          </button>
        </article>
      </div>
      <pre v-if="crossResult" class="cross-result" data-testid="cross-result">{{ formattedResult }}</pre>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
  CROSS_MODULE_MAP,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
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
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)

// ---- 回执导入 / 结清证据 ----
import { request } from '@/api/client'
import { parseCsv, readFileText, toCsvFile } from '@/api/receipt-csv'

const showImport = ref(false)
const importing = ref(false)
const importFile = ref<File | null>(null)
const importTaskId = ref('')
const importPreview = ref<Record<string, string>[]>([])
const taskOptions = ref<EntryRow[]>([])
const evidence = ref<Record<string, any> | null>(null)

type OwedItem = { 田块: string; 缺项: string[] }
const owedText = computed(() =>
  ((evidence.value?.incomplete || []) as OwedItem[])
    .map((item) => `${item.田块}（${item.缺项.join('、')}）`)
    .join('；'),
)

function openImport() {
  importFile.value = null
  importPreview.value = []
  importTaskId.value = meta.key === 'tillagereceipt' ? '' : ''
  errorMessage.value = ''
  showImport.value = true
  void loadTaskOptions()
}

async function loadTaskOptions() {
  if (meta.key !== 'tillagereceipt') return
  try {
    const payload = await listEntries('task', {})
    taskOptions.value = payload.items
  } catch {
    taskOptions.value = []
  }
}

async function onFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0] || null
  importFile.value = file
  importPreview.value = file ? parseCsv(await readFileText(file)) : []
}

async function submitImport() {
  if (!importFile.value) return
  importing.value = true
  errorMessage.value = ''
  try {
    const target = meta.importPath as string
    const path = importTaskId.value ? `${target}?task_id=${importTaskId.value}` : target
    const response = await request(path, {
      method: 'POST',
      headers: { 'Content-Type': 'text/csv' },
      body: await importFile.value.text(),
    })
    const result = await response.json()
    if (!result.ok) throw new Error(result.message)
    showImport.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回执导入失败'
  } finally {
    importing.value = false
  }
}

function sheetUrl(row: EntryRow) {
  return (meta.sheetPath as string).replace('{id}', String(row.id))
}

async function loadEvidence(row: EntryRow) {
  errorMessage.value = ''
  try {
    const response = await request(`/api/task/evidence/${row.id}`)
    if (!response.ok) throw new Error('结清证据读取失败')
    evidence.value = await response.json()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '结清证据读取失败'
  }
}

async function downloadTemplate() {
  errorMessage.value = ''
  try {
    const response = await request(meta.templatePath as string)
    if (!response.ok) throw new Error('模板下载失败')
    toCsvFile(`${meta.key}-template.csv`, await response.text())
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '模板下载失败'
  }
}

// ---- 跨模块联动 ----

const crossLinks = CROSS_MODULE_MAP[props.moduleKey] || []
const crossResult = ref<Record<string, unknown> | null>(null)

const formattedResult = computed(() => {
  if (!crossResult.value) return ''
  return JSON.stringify(crossResult.value, null, 2)
})

async function fetchCrossData(endpoint: string) {
  errorMessage.value = ''
  try {
    const id = rows.value.length > 0 ? String(rows.value[0].id) : '1'
    let url = `/api/business/${endpoint}`
    if (!endpoint.includes('dashboard') && !endpoint.includes('freeze') && !endpoint.includes('hold-plan')) {
      url = `${url}/${id}`
    }
    const response = await request(url)
    if (!response.ok) throw new Error('跨模块数据加载失败')
    crossResult.value = await response.json()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '跨模块查询失败'
  }
}
</script>
