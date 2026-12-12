/** 按宿主名称识别测试的规则追加，保留已有顺序和并发校验。 */
export async function appendIdentifiers(api, text) {
  const lines = text.trim().split(/\r?\n/).filter(line => line.trim() && line.trim().toLowerCase() !== '@global')
  if (!lines.length) return 0
  const snapshot = await api.get('system/identifiers', { feedback: 'silent' })
  if (snapshot?.success === false) throw new Error(snapshot.message || '读取自定义识别词失败。')
  const existing = (snapshot?.data ?? snapshot)?.identifiers
  if (!Array.isArray(existing) || !existing.every(line => typeof line === 'string')) {
    throw new Error('无法读取完整的自定义识别词列表，请重试。')
  }
  const append = [...new Set(lines)].filter(line => !existing.includes(line))
  if (!append.length) return 0
  const saved = await api.post('system/identifiers', {
    identifiers: [...existing, ...append],
    expected_identifiers: existing,
  }, { feedback: 'silent' })
  if (saved?.success === false) throw new Error(saved.message || '保存自定义识别词失败。')
  return append.length
}
