import { importShared } from './__federation_fn_import-JrT3xvdd.js';
import { R as RenderNode, u as unwrapResponse } from './apiResponse-DDjl__Pc.js';

const {createElementVNode:_createElementVNode,resolveComponent:_resolveComponent,createVNode:_createVNode,openBlock:_openBlock,createBlock:_createBlock,createCommentVNode:_createCommentVNode,createTextVNode:_createTextVNode,withCtx:_withCtx,unref:_unref,createElementBlock:_createElementBlock} = await importShared('vue');


const _hoisted_1 = { class: "pa-4" };
const _hoisted_2 = { class: "d-flex align-center justify-space-between mb-4 ga-2" };
const _hoisted_3 = { class: "d-flex align-center justify-space-between flex-wrap ga-2 mt-4" };

const {onMounted,ref} = await importShared('vue');


const _sfc_main = {
  __name: 'Config',
  props: {
  pluginId: { type: String, required: true },
  initialConfig: { type: Object, required: true },
  api: { type: Object, required: true },
},
  emits: ['save', 'switch', 'close'],
  setup(__props, { emit: __emit }) {

const props = __props;
const emit = __emit;
const nodes = ref([]);
const model = ref({ ...props.initialConfig });
const loading = ref(true);
const error = ref(false);
const formApi = {
  async post(path, payload) {
    return unwrapResponse(await props.api.post(path, payload))
  },
};

async function load() {
  loading.value = true;
  error.value = false;
  try {
    const result = unwrapResponse(await props.api.get(`plugin/form/${props.pluginId}`));
    if (!Array.isArray(result?.conf) || !result.model || typeof result.model !== 'object' || Array.isArray(result.model)) {
      throw new Error('无效的配置表单响应')
    }
    nodes.value = result.conf;
    model.value = { ...props.initialConfig, ...result.model };
  } catch {
    error.value = true;
  } finally {
    loading.value = false;
  }
}

function save() {
  const config = Object.fromEntries(Object.entries(model.value).filter(([key]) => !key.startsWith('ui_')));
  emit('save', config);
}

onMounted(load);

return (_ctx, _cache) => {
  const _component_VBtn = _resolveComponent("VBtn");
  const _component_VProgressLinear = _resolveComponent("VProgressLinear");
  const _component_VAlert = _resolveComponent("VAlert");

  return (_openBlock(), _createElementBlock("div", _hoisted_1, [
    _createElementVNode("header", _hoisted_2, [
      _cache[2] || (_cache[2] = _createElementVNode("h2", { class: "text-h6" }, "自定义 RSS 订阅增强", -1)),
      _createVNode(_component_VBtn, {
        icon: "mdi-close",
        "aria-label": "关闭",
        variant: "text",
        onClick: _cache[0] || (_cache[0] = $event => (emit('close')))
      })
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
              _cache[4] || (_cache[4] = _createTextVNode(" 配置加载失败。 ", -1)),
              _createVNode(_component_VBtn, {
                class: "ml-2",
                size: "small",
                variant: "text",
                onClick: load
              }, {
                default: _withCtx(() => [...(_cache[3] || (_cache[3] = [
                  _createTextVNode("重试", -1)
                ]))]),
                _: 1
              })
            ]),
            _: 1
          }))
        : (_openBlock(), _createBlock(_unref(RenderNode), {
            key: 2,
            nodes: nodes.value,
            model: model.value,
            api: formApi
          }, null, 8, ["nodes", "model"])),
    _createElementVNode("footer", _hoisted_3, [
      _createVNode(_component_VBtn, {
        variant: "tonal",
        "prepend-icon": "mdi-history",
        onClick: _cache[1] || (_cache[1] = $event => (emit('switch')))
      }, {
        default: _withCtx(() => [...(_cache[5] || (_cache[5] = [
          _createTextVNode("查看详情", -1)
        ]))]),
        _: 1
      }),
      _createVNode(_component_VBtn, {
        color: "primary",
        disabled: loading.value || error.value || !nodes.value.length,
        onClick: save
      }, {
        default: _withCtx(() => [...(_cache[6] || (_cache[6] = [
          _createTextVNode("保存", -1)
        ]))]),
        _: 1
      }, 8, ["disabled"])
    ])
  ]))
}
}

};

export { _sfc_main as default };
