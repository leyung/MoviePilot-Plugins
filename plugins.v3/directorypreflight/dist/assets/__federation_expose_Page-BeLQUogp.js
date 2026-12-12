import { importShared } from './__federation_fn_import-JrT3xvdd.js';

/** 按宿主名称识别测试的规则追加，保留已有顺序和并发校验。 */
async function appendIdentifiers(api, text) {
  const lines = text.trim().split(/\r?\n/).filter(line => line.trim() && line.trim().toLowerCase() !== '@global');
  if (!lines.length) return 0
  const snapshot = await api.get('system/identifiers', { feedback: 'silent' });
  if (snapshot?.success === false) throw new Error(snapshot.message || '读取自定义识别词失败。')
  const existing = (snapshot?.data ?? snapshot)?.identifiers;
  if (!Array.isArray(existing) || !existing.every(line => typeof line === 'string')) {
    throw new Error('无法读取完整的自定义识别词列表，请重试。')
  }
  const append = [...new Set(lines)].filter(line => !existing.includes(line));
  if (!append.length) return 0
  const saved = await api.post('system/identifiers', {
    identifiers: [...existing, ...append],
    expected_identifiers: existing,
  }, { feedback: 'silent' });
  if (saved?.success === false) throw new Error(saved.message || '保存自定义识别词失败。')
  return append.length
}

const _export_sfc = (sfc, props) => {
  const target = sfc.__vccOpts || sfc;
  for (const [key, val] of props) {
    target[key] = val;
  }
  return target;
};

const {createElementVNode:_createElementVNode$1,vModelText:_vModelText$1,withDirectives:_withDirectives$1,createTextVNode:_createTextVNode$1,openBlock:_openBlock$1,createElementBlock:_createElementBlock$1,createCommentVNode:_createCommentVNode$1,toDisplayString:_toDisplayString$1,Fragment:_Fragment$1} = await importShared('vue');


const _hoisted_1$1 = {
  class: "word-test",
  "aria-label": "识别词测试"
};
const _hoisted_2$1 = { class: "editor" };
const _hoisted_3$1 = ["disabled"];
const _hoisted_4$1 = { class: "actions" };
const _hoisted_5$1 = ["disabled"];
const _hoisted_6$1 = ["disabled"];
const _hoisted_7$1 = ["disabled"];
const _hoisted_8$1 = ["disabled"];
const _hoisted_9$1 = {
  key: 0,
  role: "status"
};
const _hoisted_10$1 = {
  key: 1,
  class: "test-error",
  role: "alert"
};
const _hoisted_11$1 = {
  key: 2,
  role: "status"
};
const _hoisted_12$1 = {
  key: 3,
  class: "test-output",
  "aria-live": "polite"
};

const {computed: computed$1,onMounted: onMounted$1,ref: ref$1} = await importShared('vue');


const _sfc_main$1 = {
  __name: 'WordsTest',
  props: {
  api: { type: Object, required: true },
  route: { type: String, required: true },
  reportId: { type: String, required: true },
  path: { type: String, required: true },
  labels: { type: Object, required: true },
},
  emits: ['close', 'rescan'],
  setup(__props, { emit: __emit }) {

const props = __props;
const emit = __emit;
const editor = ref$1(null);
const words = ref$1('');
const output = ref$1(null);
const busy = ref$1(false);
const error = ref$1('');
const notice = ref$1('');
const saved = ref$1(false);
const hasRules = computed$1(() => words.value.split(/\r?\n/).some(line => line.trim() && line.trim().toLowerCase() !== '@global'));
const parsedLabel = computed$1(() => {
  const parsed = output.value?.parsed;
  if (!parsed) return ''
  const season = parsed.season == null ? '' : `S${String(parsed.season).padStart(2, '0')}`;
  let episode = parsed.episode == null ? '' : `E${String(parsed.episode).padStart(2, '0')}`;
  if (episode && parsed.episode_end != null && parsed.episode_end !== parsed.episode) {
    episode += `–E${String(parsed.episode_end).padStart(2, '0')}`;
  }
  return [parsed.name, parsed.year, season + episode].filter(Boolean).join(' · ')
});

function onEdit() {
  output.value = null;
  error.value = '';
  notice.value = '';
  saved.value = false;
}

async function testWords() {
  if (busy.value) return
  busy.value = true;
  error.value = '';
  output.value = null;
  try {
    output.value = await props.api.post(props.route, {
      report_id: props.reportId,
      path: props.path,
      custom_words: words.value,
    }, { feedback: 'silent' });
  } catch (cause) {
    error.value = cause?.message || '识别词测试失败。';
  } finally {
    busy.value = false;
  }
}

async function saveWords() {
  if (busy.value || !hasRules.value) return
  busy.value = true;
  error.value = '';
  notice.value = '';
  try {
    const count = await appendIdentifiers(props.api, words.value);
    notice.value = count ? `已追加 ${count} 条识别词到 MoviePilot。` : '这些识别词已在 MoviePilot 中。';
    saved.value = true;
  } catch (cause) {
    error.value = cause?.response?.status === 409
      ? '全局识别词刚被修改，请再点一次保存。'
      : cause?.message || '保存自定义识别词失败。';
  } finally {
    busy.value = false;
  }
}

onMounted$1(() => editor.value?.focus());

return (_ctx, _cache) => {
  return (_openBlock$1(), _createElementBlock$1("section", _hoisted_1$1, [
    _createElementVNode$1("label", _hoisted_2$1, [
      _cache[3] || (_cache[3] = _createElementVNode$1("strong", null, "识别词测试", -1)),
      _withDirectives$1(_createElementVNode$1("textarea", {
        ref_key: "editor",
        ref: editor,
        "onUpdate:modelValue": _cache[0] || (_cache[0] = $event => ((words).value = $event)),
        rows: "4",
        maxlength: "12000",
        disabled: busy.value,
        spellcheck: "false",
        placeholder: "原名称 => 正式名称",
        onInput: onEdit
      }, null, 40, _hoisted_3$1), [
        [_vModelText$1, words.value]
      ])
    ]),
    _cache[12] || (_cache[12] = _createElementVNode$1("small", null, [
      _createTextVNode$1("每行一条规则。留空时使用全局识别词。填写规则时，可用单独一行 "),
      _createElementVNode$1("code", null, "@global"),
      _createTextVNode$1(" 引入全局规则。")
    ], -1)),
    _createElementVNode$1("div", _hoisted_4$1, [
      _createElementVNode$1("button", {
        class: "primary",
        disabled: busy.value,
        onClick: testWords
      }, "临时测试", 8, _hoisted_5$1),
      _createElementVNode$1("button", {
        disabled: busy.value || !hasRules.value,
        onClick: saveWords
      }, "保存到全局识别词", 8, _hoisted_6$1),
      (saved.value)
        ? (_openBlock$1(), _createElementBlock$1("button", {
            key: 0,
            disabled: busy.value,
            onClick: _cache[1] || (_cache[1] = $event => (emit('rescan')))
          }, "重扫此文件", 8, _hoisted_7$1))
        : _createCommentVNode$1("", true),
      _createElementVNode$1("button", {
        disabled: busy.value,
        onClick: _cache[2] || (_cache[2] = $event => (emit('close')))
      }, "关闭", 8, _hoisted_8$1)
    ]),
    (busy.value)
      ? (_openBlock$1(), _createElementBlock$1("small", _hoisted_9$1, "正在处理…"))
      : _createCommentVNode$1("", true),
    (error.value)
      ? (_openBlock$1(), _createElementBlock$1("small", _hoisted_10$1, _toDisplayString$1(error.value), 1))
      : _createCommentVNode$1("", true),
    (notice.value)
      ? (_openBlock$1(), _createElementBlock$1("small", _hoisted_11$1, _toDisplayString$1(notice.value), 1))
      : _createCommentVNode$1("", true),
    (output.value?.result)
      ? (_openBlock$1(), _createElementBlock$1("dl", _hoisted_12$1, [
          _cache[11] || (_cache[11] = _createElementVNode$1("dt", null, "测试结果", -1)),
          _createElementVNode$1("dd", null, _toDisplayString$1(__props.labels[output.value.result.display_status] || output.value.result.display_status), 1),
          (parsedLabel.value)
            ? (_openBlock$1(), _createElementBlock$1(_Fragment$1, { key: 0 }, [
                _cache[4] || (_cache[4] = _createElementVNode$1("dt", null, "名称解析", -1)),
                _createElementVNode$1("dd", null, _toDisplayString$1(parsedLabel.value), 1)
              ], 64))
            : _createCommentVNode$1("", true),
          (output.value.result.title)
            ? (_openBlock$1(), _createElementBlock$1(_Fragment$1, { key: 1 }, [
                _cache[5] || (_cache[5] = _createElementVNode$1("dt", null, "识别结果", -1)),
                _createElementVNode$1("dd", null, _toDisplayString$1(output.value.result.title) + " " + _toDisplayString$1(output.value.result.episode), 1)
              ], 64))
            : _createCommentVNode$1("", true),
          (output.value.result.target)
            ? (_openBlock$1(), _createElementBlock$1(_Fragment$1, { key: 2 }, [
                _cache[6] || (_cache[6] = _createElementVNode$1("dt", null, "预计路径", -1)),
                _createElementVNode$1("dd", null, _toDisplayString$1(output.value.result.target), 1)
              ], 64))
            : _createCommentVNode$1("", true),
          (output.value.result.target_conflict)
            ? (_openBlock$1(), _createElementBlock$1(_Fragment$1, { key: 3 }, [
                _cache[7] || (_cache[7] = _createElementVNode$1("dt", null, "冲突", -1)),
                _cache[8] || (_cache[8] = _createElementVNode$1("dd", null, "同一报告中已有文件使用该预计路径。", -1))
              ], 64))
            : _createCommentVNode$1("", true),
          (output.value.result.reason)
            ? (_openBlock$1(), _createElementBlock$1(_Fragment$1, { key: 4 }, [
                _cache[9] || (_cache[9] = _createElementVNode$1("dt", null, "原因", -1)),
                _createElementVNode$1("dd", null, _toDisplayString$1(output.value.result.reason), 1)
              ], 64))
            : _createCommentVNode$1("", true),
          (output.value.parsed?.words?.length)
            ? (_openBlock$1(), _createElementBlock$1(_Fragment$1, { key: 5 }, [
                _cache[10] || (_cache[10] = _createElementVNode$1("dt", null, "命中规则", -1)),
                _createElementVNode$1("dd", null, _toDisplayString$1(output.value.parsed.words.join(' · ')), 1)
              ], 64))
            : _createCommentVNode$1("", true)
        ]))
      : _createCommentVNode$1("", true)
  ]))
}
}

};
const WordsTest = /*#__PURE__*/_export_sfc(_sfc_main$1, [['__scopeId',"data-v-49937b11"]]);

const {createElementVNode:_createElementVNode,vModelText:_vModelText,withDirectives:_withDirectives,renderList:_renderList,Fragment:_Fragment,openBlock:_openBlock,createElementBlock:_createElementBlock,toDisplayString:_toDisplayString,vModelSelect:_vModelSelect,withModifiers:_withModifiers,createCommentVNode:_createCommentVNode,createTextVNode:_createTextVNode,vModelCheckbox:_vModelCheckbox,normalizeClass:_normalizeClass,createVNode:_createVNode} = await importShared('vue');


const _hoisted_1 = { class: "preflight" };
const _hoisted_2 = { class: "field source" };
const _hoisted_3 = { id: "directory-preflight-sources" };
const _hoisted_4 = ["value"];
const _hoisted_5 = ["disabled"];
const _hoisted_6 = { class: "field target" };
const _hoisted_7 = ["value"];
const _hoisted_8 = ["disabled"];
const _hoisted_9 = {
  key: 0,
  class: "panel",
  "aria-label": "选择源目录"
};
const _hoisted_10 = { class: "line" };
const _hoisted_11 = { class: "path" };
const _hoisted_12 = ["disabled"];
const _hoisted_13 = {
  key: 0,
  class: "folders"
};
const _hoisted_14 = ["disabled", "onClick"];
const _hoisted_15 = { key: 1 };
const _hoisted_16 = { key: 2 };
const _hoisted_17 = {
  key: 1,
  role: "alert",
  class: "error"
};
const _hoisted_18 = {
  key: 2,
  role: "status",
  class: "path"
};
const _hoisted_19 = {
  class: "panel summary",
  role: "status"
};
const _hoisted_20 = { class: "line" };
const _hoisted_21 = { class: "path" };
const _hoisted_22 = ["disabled"];
const _hoisted_23 = { class: "line totals" };
const _hoisted_24 = { key: 0 };
const _hoisted_25 = ["value", "max"];
const _hoisted_26 = {
  key: 1,
  "aria-label": "扫描进行中"
};
const _hoisted_27 = { key: 2 };
const _hoisted_28 = { class: "line toolbar" };
const _hoisted_29 = ["value"];
const _hoisted_30 = ["disabled"];
const _hoisted_31 = ["disabled"];
const _hoisted_32 = ["disabled"];
const _hoisted_33 = {
  key: 0,
  class: "table-wrap"
};
const _hoisted_34 = ["value", "disabled", "aria-label"];
const _hoisted_35 = { class: "path" };
const _hoisted_36 = ["onClick"];
const _hoisted_37 = ["disabled", "onClick"];
const _hoisted_38 = { key: 0 };
const _hoisted_39 = {
  key: 1,
  class: "path"
};
const _hoisted_40 = { key: 2 };
const _hoisted_41 = { class: "path" };
const _hoisted_42 = { key: 0 };
const _hoisted_43 = { key: 1 };
const _hoisted_44 = { key: 0 };
const _hoisted_45 = { colspan: "4" };
const _hoisted_46 = {
  key: 1,
  class: "empty"
};
const _hoisted_47 = {
  key: 2,
  class: "line pagination"
};
const _hoisted_48 = ["disabled"];
const _hoisted_49 = ["disabled"];
const _hoisted_50 = {
  key: 4,
  class: "empty"
};

const {computed,onMounted,onUnmounted,ref} = await importShared('vue');

const size = 40;

const _sfc_main = {
  __name: 'Page',
  props: {
  pluginId: { type: String, default: 'DirectoryPreflight' },
  api: { type: Object, required: true },
},
  setup(__props) {

const props = __props;
const source = ref('');
const target = ref('');
const options = ref({ sources: [], libraries: [], labels: {} });
const browser = ref(null);
const browsing = ref(false);
const report = ref(null);
const rows = ref([]);
const group = ref('issues');
const page = ref(1);
const matches = ref(0);
const checked = ref([]);
const editingPath = ref('');
const busy = ref(false);
const error = ref('');
const notice = ref('');
let timer;
let disposed = false;
let request = 0;

const running = computed(() => report.value?.status === 'running');
const pages = computed(() => Math.max(1, Math.ceil(matches.value / size)));
const statuses = { running: '预检中', complete: '已完成', cancelled: '已停止', limited: '达到扫描上限', failed: '任务异常' };
const endpoint = name => `plugin/${props.pluginId}/${name}`;
const get = (name, params) => props.api.get(endpoint(name), { params });
const post = (name, payload) => props.api.post(endpoint(name), payload);

function showError(cause) {
  const detail = cause?.response?.data?.detail;
  error.value = typeof detail === 'string' ? detail : (cause?.message || '请求失败，请重试。');
}

async function refresh() {
  const id = ++request;
  try {
    const result = await get('report', { group: group.value, page: page.value, size });
    if (disposed || id !== request) return
    if (report.value?.id !== result.report?.id) {
      checked.value = [];
      editingPath.value = '';
    }
    report.value = result.report;
    rows.value = result.items;
    matches.value = result.matches;
    if (page.value > pages.value) {
      page.value = pages.value;
      return refresh()
    }
  } catch (cause) {
    if (!disposed && id === request) showError(cause);
  }
}

async function browse(path) {
  if (browsing.value) return
  browsing.value = true;
  error.value = '';
  try {
    browser.value = await get('browse', { path: path || '/' });
  } catch (cause) {
    showError(cause);
  } finally {
    browsing.value = false;
  }
}

function chooseDirectory() {
  source.value = browser.value.directory;
  browser.value = null;
}

async function action(name, payload) {
  if (busy.value) return
  busy.value = true;
  error.value = '';
  notice.value = '';
  try {
    await post(name, payload);
    if (name !== 'cancel') {
      page.value = 1;
      group.value = 'issues';
      checked.value = [];
    }
    await refresh();
  } catch (cause) {
    showError(cause);
  } finally {
    busy.value = false;
  }
}

function retry(paths = null) {
  return action('retry', { report_id: report.value.id, paths })
}

function rescanTested(path) {
  editingPath.value = '';
  return retry([path])
}

async function exportCsv() {
  try {
    error.value = '';
    const result = await get('export', { report_id: report.value.id });
    const url = URL.createObjectURL(new Blob([result.csv], { type: 'text/csv;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = result.filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (cause) {
    showError(cause);
  }
}

async function copyPath(relative) {
  const path = relative === '.' ? report.value.directory : `${report.value.directory.replace(/[\\/]$/, '')}/${relative}`;
  try {
    await navigator.clipboard.writeText(path);
    notice.value = '已复制源路径。';
  } catch {
    notice.value = path;
  }
}

async function tick() {
  if (!disposed) {
    if (running.value && !busy.value) await refresh();
    if (!disposed) timer = setTimeout(tick, 1300);
  }
}

onMounted(async () => {
  try {
    options.value = await get('options');
  } catch (cause) {
    showError(cause);
  }
  await refresh();
  if (!disposed) {
    source.value = report.value?.directory || '';
    target.value = report.value?.target || '';
    timer = setTimeout(tick, 1300);
  }
});
onUnmounted(() => {
  disposed = true;
  clearTimeout(timer);
});

return (_ctx, _cache) => {
  return (_openBlock(), _createElementBlock("section", _hoisted_1, [
    _createElementVNode("form", {
      class: "controls",
      onSubmit: _cache[3] || (_cache[3] = _withModifiers($event => (action('scan', { directory: source.value.trim(), target: target.value })), ["prevent"]))
    }, [
      _createElementVNode("label", _hoisted_2, [
        _cache[15] || (_cache[15] = _createElementVNode("span", null, "源目录", -1)),
        _withDirectives(_createElementVNode("input", {
          "onUpdate:modelValue": _cache[0] || (_cache[0] = $event => ((source).value = $event)),
          list: "directory-preflight-sources",
          placeholder: "输入 MoviePilot 中的绝对路径",
          required: ""
        }, null, 512), [
          [_vModelText, source.value]
        ]),
        _createElementVNode("datalist", _hoisted_3, [
          (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(options.value.sources, (path) => {
            return (_openBlock(), _createElementBlock("option", {
              key: path,
              value: path
            }, null, 8, _hoisted_4))
          }), 128))
        ])
      ]),
      _createElementVNode("button", {
        type: "button",
        disabled: browsing.value,
        onClick: _cache[1] || (_cache[1] = $event => (browse(source.value.trim())))
      }, "浏览目录", 8, _hoisted_5),
      _createElementVNode("label", _hoisted_6, [
        _cache[17] || (_cache[17] = _createElementVNode("span", null, "目标媒体库", -1)),
        _withDirectives(_createElementVNode("select", {
          "onUpdate:modelValue": _cache[2] || (_cache[2] = $event => ((target).value = $event))
        }, [
          _cache[16] || (_cache[16] = _createElementVNode("option", { value: "" }, "按 MoviePilot 配置自动匹配", -1)),
          (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(options.value.libraries, (library) => {
            return (_openBlock(), _createElementBlock("option", {
              key: library.value,
              value: library.value
            }, _toDisplayString(library.label), 9, _hoisted_7))
          }), 128))
        ], 512), [
          [_vModelSelect, target.value]
        ])
      ]),
      _createElementVNode("button", {
        class: "primary",
        disabled: running.value || busy.value || !source.value.trim()
      }, "开始预检", 8, _hoisted_8)
    ], 32),
    (browser.value)
      ? (_openBlock(), _createElementBlock("div", _hoisted_9, [
          _createElementVNode("div", _hoisted_10, [
            _createElementVNode("strong", _hoisted_11, _toDisplayString(browser.value.directory), 1),
            (browser.value.parent)
              ? (_openBlock(), _createElementBlock("button", {
                  key: 0,
                  disabled: browsing.value,
                  onClick: _cache[4] || (_cache[4] = $event => (browse(browser.value.parent)))
                }, "上一级", 8, _hoisted_12))
              : _createCommentVNode("", true),
            _createElementVNode("button", {
              class: "primary",
              onClick: chooseDirectory
            }, "选择此目录"),
            _createElementVNode("button", {
              onClick: _cache[5] || (_cache[5] = $event => (browser.value = null))
            }, "关闭")
          ]),
          (browser.value.folders.length)
            ? (_openBlock(), _createElementBlock("div", _hoisted_13, [
                (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(browser.value.folders, (path) => {
                  return (_openBlock(), _createElementBlock("button", {
                    key: path,
                    disabled: browsing.value,
                    onClick: $event => (browse(path))
                  }, _toDisplayString(path.split(/[\\/]/).pop()), 9, _hoisted_14))
                }), 128))
              ]))
            : (_openBlock(), _createElementBlock("small", _hoisted_15, "没有可进入的子目录。")),
          (browser.value.limited)
            ? (_openBlock(), _createElementBlock("small", _hoisted_16, "仅显示前 1000 个子目录，可直接输入完整路径。"))
            : _createCommentVNode("", true)
        ]))
      : _createCommentVNode("", true),
    (error.value)
      ? (_openBlock(), _createElementBlock("p", _hoisted_17, _toDisplayString(error.value), 1))
      : _createCommentVNode("", true),
    (notice.value)
      ? (_openBlock(), _createElementBlock("p", _hoisted_18, _toDisplayString(notice.value), 1))
      : _createCommentVNode("", true),
    (report.value)
      ? (_openBlock(), _createElementBlock(_Fragment, { key: 3 }, [
          _createElementVNode("div", _hoisted_19, [
            _createElementVNode("div", _hoisted_20, [
              _createElementVNode("strong", null, _toDisplayString(statuses[report.value.status]), 1),
              _createElementVNode("span", _hoisted_21, _toDisplayString(report.value.directory), 1),
              (running.value)
                ? (_openBlock(), _createElementBlock("button", {
                    key: 0,
                    disabled: busy.value || !!report.value.message,
                    onClick: _cache[6] || (_cache[6] = $event => (action('cancel', { report_id: report.value.id })))
                  }, "停止", 8, _hoisted_22))
                : _createCommentVNode("", true),
              _createElementVNode("button", { onClick: refresh }, "刷新")
            ]),
            _createElementVNode("div", _hoisted_23, [
              _createElementVNode("span", null, [
                _cache[18] || (_cache[18] = _createTextVNode("已检查 ", -1)),
                _createElementVNode("b", null, _toDisplayString(report.value.processed) + _toDisplayString(report.value.total ? ` / ${report.value.total}` : ''), 1)
              ]),
              (running.value && report.value.mode === 'scan')
                ? (_openBlock(), _createElementBlock("span", _hoisted_24, [
                    _cache[19] || (_cache[19] = _createTextVNode("已发现 ", -1)),
                    _createElementVNode("b", null, _toDisplayString(report.value.discovered), 1)
                  ]))
                : _createCommentVNode("", true),
              _createElementVNode("span", null, [
                _cache[20] || (_cache[20] = _createTextVNode("通过 ", -1)),
                _createElementVNode("b", null, _toDisplayString(report.value.counts.passed || 0), 1)
              ]),
              _createElementVNode("span", null, [
                _cache[21] || (_cache[21] = _createTextVNode("需处理 ", -1)),
                _createElementVNode("b", null, _toDisplayString(report.value.issue_count), 1)
              ]),
              _createElementVNode("span", null, [
                _cache[22] || (_cache[22] = _createTextVNode("跳过 ", -1)),
                _createElementVNode("b", null, _toDisplayString(report.value.counts.skipped || 0), 1)
              ])
            ]),
            (running.value && report.value.total)
              ? (_openBlock(), _createElementBlock("progress", {
                  key: 0,
                  value: report.value.processed,
                  max: report.value.total,
                  "aria-label": "复扫进度"
                }, null, 8, _hoisted_25))
              : (running.value)
                ? (_openBlock(), _createElementBlock("progress", _hoisted_26))
                : _createCommentVNode("", true),
            (report.value.message)
              ? (_openBlock(), _createElementBlock("small", _hoisted_27, _toDisplayString(report.value.message), 1))
              : _createCommentVNode("", true)
          ]),
          _createElementVNode("div", _hoisted_28, [
            _createElementVNode("label", null, [
              _cache[25] || (_cache[25] = _createTextVNode("结果 ", -1)),
              _withDirectives(_createElementVNode("select", {
                "onUpdate:modelValue": _cache[7] || (_cache[7] = $event => ((group).value = $event)),
                onChange: _cache[8] || (_cache[8] = $event => {page.value = 1; checked.value = []; refresh();})
              }, [
                _cache[23] || (_cache[23] = _createElementVNode("option", { value: "issues" }, "需要处理", -1)),
                _cache[24] || (_cache[24] = _createElementVNode("option", { value: "all" }, "全部", -1)),
                (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(options.value.labels, (label, key) => {
                  return (_openBlock(), _createElementBlock("option", {
                    key: key,
                    value: key
                  }, _toDisplayString(label) + "（" + _toDisplayString(report.value.counts[key] || 0) + "）", 9, _hoisted_29))
                }), 128))
              ], 544), [
                [_vModelSelect, group.value]
              ])
            ]),
            _createElementVNode("button", {
              disabled: running.value || busy.value || !report.value.retry_count,
              onClick: _cache[9] || (_cache[9] = $event => (retry()))
            }, "重扫失败项", 8, _hoisted_30),
            _createElementVNode("button", {
              disabled: running.value || busy.value || !checked.value.length,
              onClick: _cache[10] || (_cache[10] = $event => (retry(checked.value)))
            }, "重扫所选" + _toDisplayString(checked.value.length ? `（${checked.value.length}）` : ''), 9, _hoisted_31),
            _createElementVNode("button", {
              disabled: !report.value.issue_count,
              onClick: exportCsv
            }, "导出失败 CSV", 8, _hoisted_32)
          ]),
          (rows.value.length)
            ? (_openBlock(), _createElementBlock("div", _hoisted_33, [
                _createElementVNode("table", null, [
                  _cache[26] || (_cache[26] = _createElementVNode("thead", null, [
                    _createElementVNode("tr", null, [
                      _createElementVNode("th", { scope: "col" }, "选择"),
                      _createElementVNode("th", { scope: "col" }, "源文件"),
                      _createElementVNode("th", { scope: "col" }, "预检结果"),
                      _createElementVNode("th", { scope: "col" }, "识别与预计目标")
                    ])
                  ], -1)),
                  _createElementVNode("tbody", null, [
                    (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(rows.value, (row) => {
                      return (_openBlock(), _createElementBlock(_Fragment, {
                        key: row.path
                      }, [
                        _createElementVNode("tr", null, [
                          _createElementVNode("td", null, [
                            (row.retriable)
                              ? _withDirectives((_openBlock(), _createElementBlock("input", {
                                  key: 0,
                                  "onUpdate:modelValue": _cache[11] || (_cache[11] = $event => ((checked).value = $event)),
                                  type: "checkbox",
                                  value: row.path,
                                  disabled: running.value || (checked.value.length >= 500 && !checked.value.includes(row.path)),
                                  "aria-label": `选择 ${row.path}`
                                }, null, 8, _hoisted_34)), [
                                  [_vModelCheckbox, checked.value]
                                ])
                              : _createCommentVNode("", true)
                          ]),
                          _createElementVNode("td", _hoisted_35, [
                            _createElementVNode("span", null, _toDisplayString(row.path), 1),
                            _createElementVNode("button", {
                              class: "copy",
                              onClick: $event => (copyPath(row.path))
                            }, "复制路径", 8, _hoisted_36),
                            (row.retriable && editingPath.value !== row.path)
                              ? (_openBlock(), _createElementBlock("button", {
                                  key: 0,
                                  class: "copy",
                                  disabled: running.value || busy.value,
                                  onClick: $event => (editingPath.value = row.path)
                                }, "识别词测试", 8, _hoisted_37))
                              : _createCommentVNode("", true)
                          ]),
                          _createElementVNode("td", null, [
                            _createElementVNode("strong", {
                              class: _normalizeClass({ issue: !['passed', 'skipped'].includes(row.display_status) })
                            }, _toDisplayString(options.value.labels[row.display_status] || row.display_status), 3),
                            (row.target_conflict)
                              ? (_openBlock(), _createElementBlock("small", _hoisted_38, "多个文件预计落到同一路径"))
                              : _createCommentVNode("", true),
                            (row.reason)
                              ? (_openBlock(), _createElementBlock("small", _hoisted_39, _toDisplayString(row.reason), 1))
                              : _createCommentVNode("", true),
                            (row.action)
                              ? (_openBlock(), _createElementBlock("small", _hoisted_40, _toDisplayString(row.action), 1))
                              : _createCommentVNode("", true)
                          ]),
                          _createElementVNode("td", _hoisted_41, [
                            _createElementVNode("span", null, _toDisplayString([row.title, row.episode].filter(Boolean).join(' · ') || '—'), 1),
                            (row.target)
                              ? (_openBlock(), _createElementBlock("small", _hoisted_42, _toDisplayString(row.target), 1))
                              : _createCommentVNode("", true),
                            (row.words.length)
                              ? (_openBlock(), _createElementBlock("small", _hoisted_43, "识别词 " + _toDisplayString(row.words.join(' · ')), 1))
                              : _createCommentVNode("", true)
                          ])
                        ]),
                        (editingPath.value === row.path && !running.value)
                          ? (_openBlock(), _createElementBlock("tr", _hoisted_44, [
                              _createElementVNode("td", _hoisted_45, [
                                _createVNode(WordsTest, {
                                  api: props.api,
                                  route: endpoint('test-words'),
                                  "report-id": report.value.id,
                                  path: row.path,
                                  labels: options.value.labels,
                                  onClose: _cache[12] || (_cache[12] = $event => (editingPath.value = '')),
                                  onRescan: $event => (rescanTested(row.path))
                                }, null, 8, ["api", "route", "report-id", "path", "labels", "onRescan"])
                              ])
                            ]))
                          : _createCommentVNode("", true)
                      ], 64))
                    }), 128))
                  ])
                ])
              ]))
            : (_openBlock(), _createElementBlock("p", _hoisted_46, _toDisplayString(running.value ? '等待符合筛选条件的结果。' : '当前筛选下没有结果。'), 1)),
          (pages.value > 1)
            ? (_openBlock(), _createElementBlock("div", _hoisted_47, [
                _createElementVNode("button", {
                  disabled: page.value === 1,
                  onClick: _cache[13] || (_cache[13] = $event => {page.value--; refresh();})
                }, "上一页", 8, _hoisted_48),
                _createElementVNode("span", null, _toDisplayString(page.value) + " / " + _toDisplayString(pages.value) + " 页，共 " + _toDisplayString(matches.value) + " 项", 1),
                _createElementVNode("button", {
                  disabled: page.value >= pages.value,
                  onClick: _cache[14] || (_cache[14] = $event => {page.value++; refresh();})
                }, "下一页", 8, _hoisted_49)
              ]))
            : _createCommentVNode("", true)
        ], 64))
      : (_openBlock(), _createElementBlock("p", _hoisted_50, "选择一个包含影视文件的目录，预检其所有子目录。"))
  ]))
}
}

};
const Page = /*#__PURE__*/_export_sfc(_sfc_main, [['__scopeId',"data-v-5c5aa1be"]]);

export { Page as default };
