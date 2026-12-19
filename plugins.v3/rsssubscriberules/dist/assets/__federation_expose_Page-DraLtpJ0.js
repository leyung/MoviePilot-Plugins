import { importShared } from './__federation_fn_import-JrT3xvdd.js';
import { R as RenderNode, u as unwrapResponse } from './apiResponse-DDjl__Pc.js';

const _export_sfc = (sfc, props) => {
  const target = sfc.__vccOpts || sfc;
  for (const [key, val] of props) {
    target[key] = val;
  }
  return target;
};

const {createElementVNode:_createElementVNode,createTextVNode:_createTextVNode,resolveComponent:_resolveComponent,withCtx:_withCtx,openBlock:_openBlock,createBlock:_createBlock,createCommentVNode:_createCommentVNode,createVNode:_createVNode,unref:_unref,toDisplayString:_toDisplayString,Fragment:_Fragment,createElementBlock:_createElementBlock} = await importShared('vue');


const _hoisted_1 = { class: "pa-4" };
const _hoisted_2 = { class: "d-flex align-center justify-space-between flex-wrap ga-2 mb-4" };
const _hoisted_3 = { class: "d-flex align-center ga-2" };
const _hoisted_4 = {
  class: "mt-4",
  "aria-labelledby": "rss-history-title"
};
const _hoisted_5 = { class: "d-flex align-center justify-space-between flex-wrap ga-2 mb-3" };
const _hoisted_6 = { class: "history-filters" };
const _hoisted_7 = { class: "d-flex align-center justify-space-between ga-2 my-2" };
const _hoisted_8 = {
  class: "text-body-2 text-medium-emphasis",
  role: "status"
};
const _hoisted_9 = { class: "history-title" };

const {computed,onMounted,ref,watch} = await importShared('vue');


const _sfc_main = {
  __name: 'Page',
  props: {
  pluginId: { type: String, required: true },
  api: { type: Object, required: true },
  show_switch: { type: Boolean, default: true },
},
  emits: ['switch', 'close'],
  setup(__props, { emit: __emit }) {

const props = __props;
const emit = __emit;
const nodes = ref([]);
const records = ref([]);
const query = ref('');
const action = ref('');
const fromDate = ref('');
const toDate = ref('');
const page = ref(1);
const size = ref(20);
const loading = ref(true);
const error = ref(false);
const actions = [
  { title: '全部动作', value: '' },
  { title: '订阅', value: '订阅' },
  { title: '下载', value: '下载' },
];
const headers = [
  { title: '标题', key: 'title', sortable: false },
  { title: '种子大小', key: 'size', sortable: false, nowrap: true },
  { title: '动作', key: 'action', sortable: false, nowrap: true },
  { title: '提交时间', key: 'time', sortable: false, nowrap: true },
];
const invalidRange = computed(() => fromDate.value && toDate.value && fromDate.value > toDate.value);
const filtered = computed(() => {
  if (invalidRange.value) return []
  const keyword = (query.value ?? '').trim().toLowerCase();
  return records.value.filter(record => {
    const date = record.time.slice(0, 10);
    return (!keyword || record.title.toLowerCase().includes(keyword))
      && (!action.value || record.action === action.value)
      && (!fromDate.value || date >= fromDate.value)
      && (!toDate.value || date <= toDate.value)
  })
});

watch([query, action, fromDate, toDate, size], () => { page.value = 1; }, { flush: 'sync' });

function formatTorrentSize(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return '—'
  let amount = bytes;
  for (const unit of ['B', 'KiB', 'MiB', 'GiB', 'TiB']) {
    if (amount < 1024 || unit === 'TiB') {
      return `${amount.toFixed(unit === 'B' ? 0 : 2)} ${unit}`
    }
    amount /= 1024;
  }
}

function clearFilters() {
  query.value = '';
  action.value = '';
  fromDate.value = '';
  toDate.value = '';
}

async function load() {
  loading.value = true;
  error.value = false;
  try {
    const result = unwrapResponse(await props.api.get(`plugin/${props.pluginId}/history`));
    if (!Array.isArray(result?.status) || !Array.isArray(result.items)) {
      throw new Error('无效的历史记录响应')
    }
    nodes.value = result.status;
    records.value = result.items.map((record, id) => ({ ...record, id }));
    page.value = 1;
  } catch {
    error.value = true;
  } finally {
    loading.value = false;
  }
}

onMounted(load);

return (_ctx, _cache) => {
  const _component_VBtn = _resolveComponent("VBtn");
  const _component_VProgressLinear = _resolveComponent("VProgressLinear");
  const _component_VAlert = _resolveComponent("VAlert");
  const _component_VTextField = _resolveComponent("VTextField");
  const _component_VSelect = _resolveComponent("VSelect");
  const _component_VChip = _resolveComponent("VChip");
  const _component_VDataTable = _resolveComponent("VDataTable");

  return (_openBlock(), _createElementBlock("div", _hoisted_1, [
    _createElementVNode("header", _hoisted_2, [
      _cache[9] || (_cache[9] = _createElementVNode("h2", { class: "text-h6" }, "自定义 RSS 订阅增强", -1)),
      _createElementVNode("div", _hoisted_3, [
        (__props.show_switch)
          ? (_openBlock(), _createBlock(_component_VBtn, {
              key: 0,
              variant: "tonal",
              "prepend-icon": "mdi-cog-outline",
              onClick: _cache[0] || (_cache[0] = $event => (emit('switch')))
            }, {
              default: _withCtx(() => [...(_cache[8] || (_cache[8] = [
                _createTextVNode("配置", -1)
              ]))]),
              _: 1
            }))
          : _createCommentVNode("", true),
        _createVNode(_component_VBtn, {
          icon: "mdi-close",
          "aria-label": "关闭",
          variant: "text",
          onClick: _cache[1] || (_cache[1] = $event => (emit('close')))
        })
      ])
    ]),
    (loading.value)
      ? (_openBlock(), _createBlock(_component_VProgressLinear, {
          key: 0,
          indeterminate: ""
        }))
      : (error.value)
        ? (_openBlock(), _createBlock(_component_VAlert, {
            key: 1,
            type: "error",
            variant: "tonal"
          }, {
            default: _withCtx(() => [
              _cache[11] || (_cache[11] = _createTextVNode(" 历史记录加载失败。 ", -1)),
              _createVNode(_component_VBtn, {
                class: "ml-2",
                size: "small",
                variant: "text",
                onClick: load
              }, {
                default: _withCtx(() => [...(_cache[10] || (_cache[10] = [
                  _createTextVNode("重试", -1)
                ]))]),
                _: 1
              })
            ]),
            _: 1
          }))
        : (_openBlock(), _createElementBlock(_Fragment, { key: 2 }, [
            _createVNode(_unref(RenderNode), { nodes: nodes.value }, null, 8, ["nodes"]),
            _createElementVNode("section", _hoisted_4, [
              _createElementVNode("div", _hoisted_5, [
                _cache[13] || (_cache[13] = _createElementVNode("h3", {
                  id: "rss-history-title",
                  class: "text-subtitle-1 font-weight-medium"
                }, "历史记录", -1)),
                _createVNode(_component_VBtn, {
                  size: "small",
                  variant: "text",
                  "prepend-icon": "mdi-refresh",
                  onClick: load
                }, {
                  default: _withCtx(() => [...(_cache[12] || (_cache[12] = [
                    _createTextVNode("刷新记录", -1)
                  ]))]),
                  _: 1
                })
              ]),
              _createElementVNode("div", _hoisted_6, [
                _createVNode(_component_VTextField, {
                  modelValue: query.value,
                  "onUpdate:modelValue": _cache[2] || (_cache[2] = $event => ((query).value = $event)),
                  label: "搜索标题",
                  "prepend-inner-icon": "mdi-magnify",
                  clearable: "",
                  density: "compact",
                  "hide-details": ""
                }, null, 8, ["modelValue"]),
                _createVNode(_component_VSelect, {
                  modelValue: action.value,
                  "onUpdate:modelValue": _cache[3] || (_cache[3] = $event => ((action).value = $event)),
                  label: "动作",
                  items: actions,
                  density: "compact",
                  "hide-details": ""
                }, null, 8, ["modelValue"]),
                _createVNode(_component_VTextField, {
                  modelValue: fromDate.value,
                  "onUpdate:modelValue": _cache[4] || (_cache[4] = $event => ((fromDate).value = $event)),
                  type: "date",
                  label: "开始日期",
                  density: "compact",
                  "hide-details": "",
                  "persistent-placeholder": ""
                }, null, 8, ["modelValue"]),
                _createVNode(_component_VTextField, {
                  modelValue: toDate.value,
                  "onUpdate:modelValue": _cache[5] || (_cache[5] = $event => ((toDate).value = $event)),
                  type: "date",
                  label: "结束日期",
                  density: "compact",
                  "hide-details": "",
                  "persistent-placeholder": ""
                }, null, 8, ["modelValue"])
              ]),
              _createElementVNode("div", _hoisted_7, [
                _createElementVNode("span", _hoisted_8, "找到 " + _toDisplayString(filtered.value.length) + " 条，共 " + _toDisplayString(records.value.length) + " 条", 1),
                _createVNode(_component_VBtn, {
                  size: "small",
                  variant: "text",
                  disabled: !(query.value || action.value || fromDate.value || toDate.value),
                  onClick: clearFilters
                }, {
                  default: _withCtx(() => [...(_cache[14] || (_cache[14] = [
                    _createTextVNode("清除筛选", -1)
                  ]))]),
                  _: 1
                }, 8, ["disabled"])
              ]),
              (invalidRange.value)
                ? (_openBlock(), _createBlock(_component_VAlert, {
                    key: 0,
                    type: "warning",
                    variant: "tonal",
                    density: "compact",
                    text: "结束日期须在开始日期当天或之后。"
                  }))
                : (_openBlock(), _createBlock(_component_VDataTable, {
                    key: 1,
                    page: page.value,
                    "onUpdate:page": _cache[6] || (_cache[6] = $event => ((page).value = $event)),
                    "items-per-page": size.value,
                    "onUpdate:itemsPerPage": _cache[7] || (_cache[7] = $event => ((size).value = $event)),
                    class: "history-table",
                    "items-per-page-options": [10, 20, 50],
                    headers: headers,
                    items: filtered.value,
                    "no-data-text": records.value.length ? '没有符合筛选条件的记录' : '暂无订阅或下载记录',
                    "items-per-page-text": "每页条数",
                    "mobile-breakpoint": "sm",
                    density: "compact"
                  }, {
                    [`item.title`]: _withCtx(({ item }) => [
                      _createElementVNode("span", _hoisted_9, _toDisplayString(item.title), 1)
                    ]),
                    [`item.size`]: _withCtx(({ item }) => [
                      _createTextVNode(_toDisplayString(formatTorrentSize(item.size)), 1)
                    ]),
                    [`item.action`]: _withCtx(({ item }) => [
                      _createVNode(_component_VChip, {
                        size: "small",
                        variant: "tonal",
                        color: item.action === '下载' ? 'primary' : 'secondary'
                      }, {
                        default: _withCtx(() => [
                          _createTextVNode(_toDisplayString(item.action), 1)
                        ]),
                        _: 2
                      }, 1032, ["color"])
                    ]),
                    _: 2
                  }, 1032, ["page", "items-per-page", "items", "no-data-text"]))
            ])
          ], 64))
  ]))
}
}

};
const Page = /*#__PURE__*/_export_sfc(_sfc_main, [['__scopeId',"data-v-b7e9ea55"]]);

export { Page as default };
