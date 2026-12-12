<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import WordsTest from './WordsTest.vue'

const props = defineProps({
  pluginId: { type: String, default: 'DirectoryPreflight' },
  api: { type: Object, required: true },
})
const source = ref('')
const target = ref('')
const options = ref({ sources: [], libraries: [], labels: {} })
const browser = ref(null)
const browsing = ref(false)
const report = ref(null)
const rows = ref([])
const group = ref('issues')
const page = ref(1)
const matches = ref(0)
const checked = ref([])
const editingPath = ref('')
const busy = ref(false)
const error = ref('')
const notice = ref('')
const size = 40
let timer
let disposed = false
let request = 0

const running = computed(() => report.value?.status === 'running')
const pages = computed(() => Math.max(1, Math.ceil(matches.value / size)))
const statuses = { running: '预检中', complete: '已完成', cancelled: '已停止', limited: '达到扫描上限', failed: '任务异常' }
const endpoint = name => `plugin/${props.pluginId}/${name}`
const get = (name, params) => props.api.get(endpoint(name), { params })
const post = (name, payload) => props.api.post(endpoint(name), payload)

function showError(cause) {
  const detail = cause?.response?.data?.detail
  error.value = typeof detail === 'string' ? detail : (cause?.message || '请求失败，请重试。')
}

async function refresh() {
  const id = ++request
  try {
    const result = await get('report', { group: group.value, page: page.value, size })
    if (disposed || id !== request) return
    if (report.value?.id !== result.report?.id) {
      checked.value = []
      editingPath.value = ''
    }
    report.value = result.report
    rows.value = result.items
    matches.value = result.matches
    if (page.value > pages.value) {
      page.value = pages.value
      return refresh()
    }
  } catch (cause) {
    if (!disposed && id === request) showError(cause)
  }
}

async function browse(path) {
  if (browsing.value) return
  browsing.value = true
  error.value = ''
  try {
    browser.value = await get('browse', { path: path || '/' })
  } catch (cause) {
    showError(cause)
  } finally {
    browsing.value = false
  }
}

function chooseDirectory() {
  source.value = browser.value.directory
  browser.value = null
}

async function action(name, payload) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    await post(name, payload)
    if (name !== 'cancel') {
      page.value = 1
      group.value = 'issues'
      checked.value = []
    }
    await refresh()
  } catch (cause) {
    showError(cause)
  } finally {
    busy.value = false
  }
}

function retry(paths = null) {
  return action('retry', { report_id: report.value.id, paths })
}

function rescanTested(path) {
  editingPath.value = ''
  return retry([path])
}

async function exportCsv() {
  try {
    error.value = ''
    const result = await get('export', { report_id: report.value.id })
    const url = URL.createObjectURL(new Blob([result.csv], { type: 'text/csv;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = url
    link.download = result.filename
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (cause) {
    showError(cause)
  }
}

async function copyPath(relative) {
  const path = relative === '.' ? report.value.directory : `${report.value.directory.replace(/[\\/]$/, '')}/${relative}`
  try {
    await navigator.clipboard.writeText(path)
    notice.value = '已复制源路径。'
  } catch {
    notice.value = path
  }
}

async function tick() {
  if (!disposed) {
    if (running.value && !busy.value) await refresh()
    if (!disposed) timer = setTimeout(tick, 1300)
  }
}

onMounted(async () => {
  try {
    options.value = await get('options')
  } catch (cause) {
    showError(cause)
  }
  await refresh()
  if (!disposed) {
    source.value = report.value?.directory || ''
    target.value = report.value?.target || ''
    timer = setTimeout(tick, 1300)
  }
})
onUnmounted(() => {
  disposed = true
  clearTimeout(timer)
})
</script>

<template>
  <section class="preflight">
    <form class="controls" @submit.prevent="action('scan', { directory: source.trim(), target })">
      <label class="field source">
        <span>源目录</span>
        <input v-model="source" list="directory-preflight-sources" placeholder="输入 MoviePilot 中的绝对路径" required />
        <datalist id="directory-preflight-sources">
          <option v-for="path in options.sources" :key="path" :value="path" />
        </datalist>
      </label>
      <button type="button" :disabled="browsing" @click="browse(source.trim())">浏览目录</button>
      <label class="field target">
        <span>目标媒体库</span>
        <select v-model="target">
          <option value="">按 MoviePilot 配置自动匹配</option>
          <option v-for="library in options.libraries" :key="library.value" :value="library.value">{{ library.label }}</option>
        </select>
      </label>
      <button class="primary" :disabled="running || busy || !source.trim()">开始预检</button>
    </form>

    <div v-if="browser" class="panel" aria-label="选择源目录">
      <div class="line">
        <strong class="path">{{ browser.directory }}</strong>
        <button v-if="browser.parent" :disabled="browsing" @click="browse(browser.parent)">上一级</button>
        <button class="primary" @click="chooseDirectory">选择此目录</button>
        <button @click="browser = null">关闭</button>
      </div>
      <div v-if="browser.folders.length" class="folders">
        <button v-for="path in browser.folders" :key="path" :disabled="browsing" @click="browse(path)">
          {{ path.split(/[\\/]/).pop() }}
        </button>
      </div>
      <small v-else>没有可进入的子目录。</small>
      <small v-if="browser.limited">仅显示前 1000 个子目录，可直接输入完整路径。</small>
    </div>

    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <p v-if="notice" role="status" class="path">{{ notice }}</p>

    <template v-if="report">
      <div class="panel summary" role="status">
        <div class="line">
          <strong>{{ statuses[report.status] }}</strong>
          <span class="path">{{ report.directory }}</span>
          <button v-if="running" :disabled="busy || !!report.message" @click="action('cancel', { report_id: report.id })">停止</button>
          <button @click="refresh">刷新</button>
        </div>
        <div class="line totals">
          <span>已检查 <b>{{ report.processed }}{{ report.total ? ` / ${report.total}` : '' }}</b></span>
          <span v-if="running && report.mode === 'scan'">已发现 <b>{{ report.discovered }}</b></span>
          <span>通过 <b>{{ report.counts.passed || 0 }}</b></span>
          <span>需处理 <b>{{ report.issue_count }}</b></span>
          <span>跳过 <b>{{ report.counts.skipped || 0 }}</b></span>
        </div>
        <progress v-if="running && report.total" :value="report.processed" :max="report.total" aria-label="复扫进度" />
        <progress v-else-if="running" aria-label="扫描进行中" />
        <small v-if="report.message">{{ report.message }}</small>
      </div>

      <div class="line toolbar">
        <label>结果
          <select v-model="group" @change="page = 1; checked = []; refresh()">
            <option value="issues">需要处理</option>
            <option value="all">全部</option>
            <option v-for="(label, key) in options.labels" :key="key" :value="key">{{ label }}（{{ report.counts[key] || 0 }}）</option>
          </select>
        </label>
        <button :disabled="running || busy || !report.retry_count" @click="retry()">重扫失败项</button>
        <button :disabled="running || busy || !checked.length" @click="retry(checked)">重扫所选{{ checked.length ? `（${checked.length}）` : '' }}</button>
        <button :disabled="!report.issue_count" @click="exportCsv">导出失败 CSV</button>
      </div>

      <div v-if="rows.length" class="table-wrap">
        <table>
          <thead><tr><th scope="col">选择</th><th scope="col">源文件</th><th scope="col">预检结果</th><th scope="col">识别与预计目标</th></tr></thead>
          <tbody>
            <template v-for="row in rows" :key="row.path">
              <tr>
                <td><input v-if="row.retriable" v-model="checked" type="checkbox" :value="row.path" :disabled="running || (checked.length >= 500 && !checked.includes(row.path))" :aria-label="`选择 ${row.path}`" /></td>
                <td class="path">
                  <span>{{ row.path }}</span>
                  <button class="copy" @click="copyPath(row.path)">复制路径</button>
                  <button v-if="row.retriable && editingPath !== row.path" class="copy" :disabled="running || busy"
                    @click="editingPath = row.path">识别词测试</button>
                </td>
                <td>
                  <strong :class="{ issue: !['passed', 'skipped'].includes(row.display_status) }">{{ options.labels[row.display_status] || row.display_status }}</strong>
                  <small v-if="row.target_conflict">多个文件预计落到同一路径</small>
                  <small v-if="row.reason" class="path">{{ row.reason }}</small>
                  <small v-if="row.action">{{ row.action }}</small>
                </td>
                <td class="path">
                  <span>{{ [row.title, row.episode].filter(Boolean).join(' · ') || '—' }}</span>
                  <small v-if="row.target">{{ row.target }}</small>
                  <small v-if="row.words.length">识别词 {{ row.words.join(' · ') }}</small>
                </td>
              </tr>
              <tr v-if="editingPath === row.path && !running">
                <td colspan="4">
                  <WordsTest :api="props.api" :route="endpoint('test-words')" :report-id="report.id"
                    :path="row.path" :labels="options.labels" @close="editingPath = ''" @rescan="rescanTested(row.path)" />
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>
      <p v-else class="empty">{{ running ? '等待符合筛选条件的结果。' : '当前筛选下没有结果。' }}</p>

      <div v-if="pages > 1" class="line pagination">
        <button :disabled="page === 1" @click="page--; refresh()">上一页</button>
        <span>{{ page }} / {{ pages }} 页，共 {{ matches }} 项</span>
        <button :disabled="page >= pages" @click="page++; refresh()">下一页</button>
      </div>
    </template>
    <p v-else class="empty">选择一个包含影视文件的目录，预检其所有子目录。</p>
  </section>
</template>

<style scoped>
.preflight { display: grid; gap: 1rem; padding: 0.25rem; }
.controls, .line { display: flex; align-items: center; flex-wrap: wrap; gap: 0.6rem; }
.controls { align-items: end; }
.source { flex: 2 1 15rem; }
.target { flex: 1 1 12rem; }
.field { display: grid; gap: 0.25rem; min-width: 0; }
.preflight button, .preflight select, .field input { min-height: 2.3rem; padding: 0.25rem 0.65rem; border: 1px solid rgba(var(--v-theme-on-surface), 0.24); border-radius: 6px; color: inherit; }
.preflight button { cursor: pointer; white-space: nowrap; }
.preflight button:disabled { opacity: 0.45; cursor: default; }
.preflight select, .preflight select option { background: rgb(var(--v-theme-surface)); }
.preflight .primary { background: rgb(var(--v-theme-primary)); color: rgb(var(--v-theme-on-primary)); }
.panel { display: grid; gap: 0.65rem; padding: 0.85rem; border: 1px solid rgba(var(--v-theme-on-surface), 0.2); border-radius: 8px; }
.folders { display: flex; flex-wrap: wrap; gap: 0.35rem; overflow: auto; max-height: 12rem; }
.empty, .totals { color: rgba(var(--v-theme-on-surface), 0.72); }
.summary progress { width: 100%; accent-color: rgb(var(--v-theme-primary)); }
.path { overflow-wrap: anywhere; }
.error, .issue { color: rgb(var(--v-theme-error)); }
.table-wrap { overflow: auto; }
.preflight table { border-collapse: collapse; width: 100%; text-align: start; }
.preflight th, .preflight td { padding: 0.55rem; text-align: start; vertical-align: top; border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.14); }
.preflight td:nth-child(2), .preflight td:last-child { min-width: 9rem; }
.preflight small { display: block; margin-top: 0.2rem; }
.preflight .copy { display: block; border: 0; min-height: 1.8rem; padding: 0; font-size: 0.8rem; text-decoration: underline; }
.pagination { justify-content: end; }
</style>
