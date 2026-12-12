<script setup>
import { computed, onMounted, ref } from 'vue'
import { appendIdentifiers } from './identifiers.js'

const props = defineProps({
  api: { type: Object, required: true },
  route: { type: String, required: true },
  reportId: { type: String, required: true },
  path: { type: String, required: true },
  labels: { type: Object, required: true },
})
const emit = defineEmits(['close', 'rescan'])
const editor = ref(null)
const words = ref('')
const output = ref(null)
const busy = ref(false)
const error = ref('')
const notice = ref('')
const saved = ref(false)
const hasRules = computed(() => words.value.split(/\r?\n/).some(line => line.trim() && line.trim().toLowerCase() !== '@global'))
const parsedLabel = computed(() => {
  const parsed = output.value?.parsed
  if (!parsed) return ''
  const season = parsed.season == null ? '' : `S${String(parsed.season).padStart(2, '0')}`
  let episode = parsed.episode == null ? '' : `E${String(parsed.episode).padStart(2, '0')}`
  if (episode && parsed.episode_end != null && parsed.episode_end !== parsed.episode) {
    episode += `–E${String(parsed.episode_end).padStart(2, '0')}`
  }
  return [parsed.name, parsed.year, season + episode].filter(Boolean).join(' · ')
})

function onEdit() {
  output.value = null
  error.value = ''
  notice.value = ''
  saved.value = false
}

async function testWords() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  output.value = null
  try {
    output.value = await props.api.post(props.route, {
      report_id: props.reportId,
      path: props.path,
      custom_words: words.value,
    }, { feedback: 'silent' })
  } catch (cause) {
    error.value = cause?.message || '识别词测试失败。'
  } finally {
    busy.value = false
  }
}

async function saveWords() {
  if (busy.value || !hasRules.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    const count = await appendIdentifiers(props.api, words.value)
    notice.value = count ? `已追加 ${count} 条识别词到 MoviePilot。` : '这些识别词已在 MoviePilot 中。'
    saved.value = true
  } catch (cause) {
    error.value = cause?.response?.status === 409
      ? '全局识别词刚被修改，请再点一次保存。'
      : cause?.message || '保存自定义识别词失败。'
  } finally {
    busy.value = false
  }
}

onMounted(() => editor.value?.focus())
</script>

<template>
  <section class="word-test" aria-label="识别词测试">
    <label class="editor">
      <strong>识别词测试</strong>
      <textarea ref="editor" v-model="words" rows="4" maxlength="12000" :disabled="busy" spellcheck="false"
        placeholder="原名称 => 正式名称" @input="onEdit" />
    </label>
    <small>每行一条规则。留空时使用全局识别词。填写规则时，可用单独一行 <code>@global</code> 引入全局规则。</small>
    <div class="actions">
      <button class="primary" :disabled="busy" @click="testWords">临时测试</button>
      <button :disabled="busy || !hasRules" @click="saveWords">保存到全局识别词</button>
      <button v-if="saved" :disabled="busy" @click="emit('rescan')">重扫此文件</button>
      <button :disabled="busy" @click="emit('close')">关闭</button>
    </div>
    <small v-if="busy" role="status">正在处理…</small>
    <small v-if="error" class="test-error" role="alert">{{ error }}</small>
    <small v-if="notice" role="status">{{ notice }}</small>
    <dl v-if="output?.result" class="test-output" aria-live="polite">
      <dt>测试结果</dt><dd>{{ labels[output.result.display_status] || output.result.display_status }}</dd>
      <template v-if="parsedLabel"><dt>名称解析</dt><dd>{{ parsedLabel }}</dd></template>
      <template v-if="output.result.title"><dt>识别结果</dt><dd>{{ output.result.title }} {{ output.result.episode }}</dd></template>
      <template v-if="output.result.target"><dt>预计路径</dt><dd>{{ output.result.target }}</dd></template>
      <template v-if="output.result.target_conflict"><dt>冲突</dt><dd>同一报告中已有文件使用该预计路径。</dd></template>
      <template v-if="output.result.reason"><dt>原因</dt><dd>{{ output.result.reason }}</dd></template>
      <template v-if="output.parsed?.words?.length"><dt>命中规则</dt><dd>{{ output.parsed.words.join(' · ') }}</dd></template>
    </dl>
  </section>
</template>

<style scoped>
.word-test { display: grid; gap: 0.5rem; padding: 0.25rem 0; }
.editor { display: grid; gap: 0.25rem; }
.editor textarea { width: 100%; resize: vertical; padding: 0.5rem; color: inherit; border: 1px solid rgba(var(--v-theme-on-surface), 0.24); border-radius: 6px; }
.actions { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.test-output { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 0.25rem 0.65rem; margin: 0.35rem 0; }
.test-output dt { font-weight: 600; }
.test-output dd { overflow-wrap: anywhere; }
.test-error { color: rgb(var(--v-theme-error)); }
</style>
