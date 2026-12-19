<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import RenderNode from './RenderNode.js'
import { unwrapResponse } from './apiResponse.js'

const props = defineProps({
  pluginId: { type: String, required: true },
  api: { type: Object, required: true },
  show_switch: { type: Boolean, default: true },
})
const emit = defineEmits(['switch', 'close'])
const nodes = ref([])
const records = ref([])
const query = ref('')
const action = ref('')
const fromDate = ref('')
const toDate = ref('')
const page = ref(1)
const size = ref(20)
const loading = ref(true)
const error = ref(false)
const actions = [
  { title: '全部动作', value: '' },
  { title: '订阅', value: '订阅' },
  { title: '下载', value: '下载' },
]
const headers = [
  { title: '标题', key: 'title', sortable: false },
  { title: '种子大小', key: 'size', sortable: false, nowrap: true },
  { title: '动作', key: 'action', sortable: false, nowrap: true },
  { title: '提交时间', key: 'time', sortable: false, nowrap: true },
]
const invalidRange = computed(() => fromDate.value && toDate.value && fromDate.value > toDate.value)
const filtered = computed(() => {
  if (invalidRange.value) return []
  const keyword = (query.value ?? '').trim().toLowerCase()
  return records.value.filter(record => {
    const date = record.time.slice(0, 10)
    return (!keyword || record.title.toLowerCase().includes(keyword))
      && (!action.value || record.action === action.value)
      && (!fromDate.value || date >= fromDate.value)
      && (!toDate.value || date <= toDate.value)
  })
})

watch([query, action, fromDate, toDate, size], () => { page.value = 1 }, { flush: 'sync' })

function formatTorrentSize(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return '—'
  let amount = bytes
  for (const unit of ['B', 'KiB', 'MiB', 'GiB', 'TiB']) {
    if (amount < 1024 || unit === 'TiB') {
      return `${amount.toFixed(unit === 'B' ? 0 : 2)} ${unit}`
    }
    amount /= 1024
  }
}

function clearFilters() {
  query.value = ''
  action.value = ''
  fromDate.value = ''
  toDate.value = ''
}

async function load() {
  loading.value = true
  error.value = false
  try {
    const result = unwrapResponse(await props.api.get(`plugin/${props.pluginId}/history`))
    if (!Array.isArray(result?.status) || !Array.isArray(result.items)) {
      throw new Error('无效的历史记录响应')
    }
    nodes.value = result.status
    records.value = result.items.map((record, id) => ({ ...record, id }))
    page.value = 1
  } catch {
    error.value = true
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="pa-4">
    <header class="d-flex align-center justify-space-between flex-wrap ga-2 mb-4">
      <h2 class="text-h6">自定义 RSS 订阅增强</h2>
      <div class="d-flex align-center ga-2">
        <VBtn v-if="show_switch" variant="tonal" prepend-icon="mdi-cog-outline" @click="emit('switch')">配置</VBtn>
        <VBtn icon="mdi-close" aria-label="关闭" variant="text" @click="emit('close')" />
      </div>
    </header>
    <VProgressLinear v-if="loading" indeterminate />
    <VAlert v-else-if="error" type="error" variant="tonal">
      历史记录加载失败。
      <VBtn class="ml-2" size="small" variant="text" @click="load">重试</VBtn>
    </VAlert>
    <template v-else>
      <RenderNode :nodes="nodes" />
      <section class="mt-4" aria-labelledby="rss-history-title">
        <div class="d-flex align-center justify-space-between flex-wrap ga-2 mb-3">
          <h3 id="rss-history-title" class="text-subtitle-1 font-weight-medium">历史记录</h3>
          <VBtn size="small" variant="text" prepend-icon="mdi-refresh" @click="load">刷新记录</VBtn>
        </div>
        <div class="history-filters">
          <VTextField v-model="query" label="搜索标题" prepend-inner-icon="mdi-magnify" clearable density="compact" hide-details />
          <VSelect v-model="action" label="动作" :items="actions" density="compact" hide-details />
          <VTextField v-model="fromDate" type="date" label="开始日期" density="compact" hide-details persistent-placeholder />
          <VTextField v-model="toDate" type="date" label="结束日期" density="compact" hide-details persistent-placeholder />
        </div>
        <div class="d-flex align-center justify-space-between ga-2 my-2">
          <span class="text-body-2 text-medium-emphasis" role="status">找到 {{ filtered.length }} 条，共 {{ records.length }} 条</span>
          <VBtn size="small" variant="text" :disabled="!(query || action || fromDate || toDate)" @click="clearFilters">清除筛选</VBtn>
        </div>
        <VAlert v-if="invalidRange" type="warning" variant="tonal" density="compact" text="结束日期须在开始日期当天或之后。" />
        <VDataTable
          v-else
          v-model:page="page"
          v-model:items-per-page="size"
          class="history-table"
          :items-per-page-options="[10, 20, 50]"
          :headers="headers"
          :items="filtered"
          :no-data-text="records.length ? '没有符合筛选条件的记录' : '暂无订阅或下载记录'"
          items-per-page-text="每页条数"
          mobile-breakpoint="sm"
          density="compact"
        >
          <template #[`item.title`]="{ item }"><span class="history-title">{{ item.title }}</span></template>
          <template #[`item.size`]="{ item }">{{ formatTorrentSize(item.size) }}</template>
          <template #[`item.action`]="{ item }">
            <VChip size="small" variant="tonal" :color="item.action === '下载' ? 'primary' : 'secondary'">{{ item.action }}</VChip>
          </template>
        </VDataTable>
      </section>
    </template>
  </div>
</template>

<style scoped>
.history-filters {
  display: grid;
  grid-template-columns: minmax(12rem, 1.5fr) repeat(3, minmax(9rem, 1fr));
  gap: 0.75rem;
}
.history-title { overflow-wrap: anywhere; }
@media (max-width: 770px) {
  .history-filters { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 420px) {
  .history-filters { grid-template-columns: minmax(0, 1fr); }
  .history-table :deep(.v-data-table-footer) { justify-content: center; }
}
</style>
