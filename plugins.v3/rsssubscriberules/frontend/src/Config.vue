<script setup>
import { onMounted, ref } from 'vue'
import RenderNode from './RenderNode.js'
import { unwrapResponse } from './apiResponse.js'

const props = defineProps({
  pluginId: { type: String, required: true },
  initialConfig: { type: Object, required: true },
  api: { type: Object, required: true },
})
const emit = defineEmits(['save', 'switch', 'close'])
const nodes = ref([])
const model = ref({ ...props.initialConfig })
const loading = ref(true)
const error = ref(false)
const formApi = {
  async post(path, payload) {
    return unwrapResponse(await props.api.post(path, payload))
  },
}

async function load() {
  loading.value = true
  error.value = false
  try {
    const result = unwrapResponse(await props.api.get(`plugin/form/${props.pluginId}`))
    if (!Array.isArray(result?.conf) || !result.model || typeof result.model !== 'object' || Array.isArray(result.model)) {
      throw new Error('无效的配置表单响应')
    }
    nodes.value = result.conf
    model.value = { ...props.initialConfig, ...result.model }
  } catch {
    error.value = true
  } finally {
    loading.value = false
  }
}

function save() {
  const config = Object.fromEntries(Object.entries(model.value).filter(([key]) => !key.startsWith('ui_')))
  emit('save', config)
}

onMounted(load)
</script>

<template>
  <div class="pa-4">
    <header class="d-flex align-center justify-space-between mb-4 ga-2">
      <h2 class="text-h6">自定义 RSS 订阅增强</h2>
      <VBtn icon="mdi-close" aria-label="关闭" variant="text" @click="emit('close')" />
    </header>
    <VProgressLinear v-if="loading" indeterminate />
    <VAlert v-else-if="error" type="error" variant="tonal">
      配置加载失败。
      <VBtn class="ml-2" size="small" variant="text" @click="load">重试</VBtn>
    </VAlert>
    <RenderNode v-else :nodes="nodes" :model="model" :api="formApi" />
    <footer class="d-flex align-center justify-space-between flex-wrap ga-2 mt-4">
      <VBtn variant="tonal" prepend-icon="mdi-history" @click="emit('switch')">查看详情</VBtn>
      <VBtn color="primary" :disabled="loading || error || !nodes.length" @click="save">保存</VBtn>
    </footer>
  </div>
</template>
