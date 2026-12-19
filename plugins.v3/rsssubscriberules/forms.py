"""MoviePilot 原生配置表单。"""

import json

from .feeds import FEED_DEFAULTS, FEED_PREVIEW_LIMIT, RULE_DEFAULTS


def _node(component, **props):
    return {"component": component, "props": props}


def _expr(code):
    return "{{ " + code + " }}"


def _stack(contents, **props):
    stack = {"component": "div", "props": {"class": "d-flex flex-column ga-3"}, "content": contents}
    # Vuetify's d-flex uses !important and overrides FormRender's inline display rule.
    return {"component": "div", "props": props, "content": [stack]} if props else stack


def _grid(*fields, minimum=240):
    return {"component": "div", "props": {"style": {
        "display": "grid",
        "gridTemplateColumns": f"repeat(auto-fit, minmax(min(100%, {minimum}px), 1fr))",
        "gap": "12px 16px",
        "alignItems": "center",
    }}, "content": list(fields)}


def _options(*pairs):
    return [{"title": title, "value": value} for title, value in pairs]


def _field(component, model, label, **props):
    return _node(component, model=model, label=label, density="compact", hideDetails="auto", **props)


def _nested(array, index, key, component, label, **props):
    path = f"model.{array}[model.{index}]"
    return _node(component, label=label, density="compact", hideDetails="auto", **{
        "modelValue": _expr(f"{path}?.{key}"),
        "onUpdate:modelValue": f"value => {{ if ({path}) {path}.{key} = value; }}",
    }, **props)


def _button(label, code, **props):
    return {"component": "VBtn", "text": label, "props": {
        "type": "button", "size": "small", "variant": "tonal", "onClick": "() => { " + code + " }", **props,
    }}


def _card(title, contents):
    return {"component": "VCard", "props": {"variant": "flat", "border": True}, "content": [
        {"component": "VCardTitle", "props": {"tag": "h2", "class": "text-subtitle-1 font-weight-medium"}, "text": title},
        {"component": "VCardText", "props": {"class": "pt-2"}, "content": [_stack(contents)]},
    ]}


def _panel(title, contents):
    return {"component": "VExpansionPanel", "props": {"elevation": 0, "class": "border rounded-lg"}, "content": [
        {"component": "VExpansionPanelTitle", "props": {"class": "text-subtitle-1"}, "text": title},
        {"component": "VExpansionPanelText", "content": [_stack(contents)]},
    ]}


def _rule_editor(array, index):
    def field(key, component, label, **props):
        return _nested(array, index, key, component, label, **props)
    return [
        _grid(field("include", "VTextField", "包含正则"), field("exclude", "VTextField", "排除正则")),
        _grid(field("size", "VTextField", "种子大小（GiB）", placeholder="如 3 或 3-20"),
              field("exclude_title_only", "VSwitch", "排除规则仅匹配标题")),
    ]


def _selector(array, index, title, defaults, item_name, empty_text):
    path = f"model.{array}"
    selected = f"model.{index}"
    new_row = json.dumps(defaults, ensure_ascii=False)
    action_name = f" {item_name}" if item_name.isascii() else item_name
    select = {
        "component": "div",
        "props": {"style": {"flex": "1 1 240px", "minWidth": 0}, "show": _expr(f"{path}.length > 0")},
        "content": [
            _field("VSelect", index, title, items=_expr(
                f"{path}.map((item, i) => ({{title: item.name || '{item_name} ' + (i + 1), value: i}}))"
            )),
        ],
    }
    empty = {"component": "div", "props": {
        "class": "text-body-2 text-medium-emphasis",
        "style": {"flex": "1 1 240px", "minWidth": 0},
        "show": _expr(f"{path}.length === 0"),
    }, "text": empty_text}
    actions = {"component": "div", "props": {"class": "d-flex align-center flex-wrap ga-2"}, "content": [
        _button(f"新增{action_name}", f"const id = Date.now() + '-' + Math.random().toString(36).slice(2); "
                f"{path}.push({{...{new_row}, id}}); {selected} = {path}.length - 1;", color="primary"),
        _button(f"删除{action_name}", f"if ({path}[{selected}]) {{ {path}.splice({selected}, 1); "
                f"{selected} = {path}.length ? Math.min({selected}, {path}.length - 1) : null; }}",
                color="error", variant="text", show=_expr(f"Boolean({path}[{selected}])")),
    ]}
    return [{"component": "div", "props": {"class": "d-flex align-center flex-wrap ga-3"},
             "content": [select, empty, actions]}]


def _feed_preview(source, plugin_id):
    endpoint = json.dumps(f"plugin/{plugin_id}/preview-feed")
    inputs = f'''(() => {{
        const source = {source};
        if (!source) return null;
        const rule = source.template ? model.rule_templates.find(t => t.id === source.template) : source;
        return {{
            id: source.id, template: source.template, legacy: Boolean(source.legacy_rules), missing: !rule,
            url: (source.url || '').trim(), proxy: Boolean(model.proxy),
            include: rule?.include || '', exclude: rule?.exclude || '', size: rule?.size || '',
            exclude_title_only: Boolean(rule?.exclude_title_only),
        }};
    }})()'''
    state = "model.ui_feed_preview"
    current = f"({state}?.key === JSON.stringify({inputs}))"
    run = f'''
        const request = {inputs};
        if (!request?.url || {state}?.loading) return;
        const key = JSON.stringify(request);
        // Store preview state on the reactive model without including it in the host's config save.
        if (!Object.hasOwn(model, 'ui_feed_preview')) {{
            Object.defineProperty(model, 'ui_feed_preview', {{ writable: true, configurable: true }});
        }}
        if (request.legacy || request.missing) {{
            const message = request.legacy ? '请先修正并确认迁移的旧规则' : '引用的规则模板已删除，请重新选择';
            {state} = {{ key, message }};
            return;
        }}
        {state} = {{ key, loading: true, message: '正在读取 RSS 并测试规则…' }};
        const {{ id, template, legacy, missing, ...payload }} = request;
        pluginApi.post({endpoint}, payload).then(result => {{
            if (result.message) {{
                {state} = {{ key, message: result.message }};
                return;
            }}
            const {{ items, total, matched }} = result;
            const message = !total ? '当前 RSS 没有条目' :
                `已测试 ${{items.length}} / ${{total}} 条，通过 ${{matched}} 条，过滤 ${{items.length - matched}} 条`;
            {state} = {{ key, message, items }};
        }}).catch(() => {{
            {state} = {{ key, message: '预测试请求失败，请重试' }};
        }});
    '''
    return [
        {"component": "div", "content": [_button(
            "预测试当前 RSS", run, color="primary", loading=_expr(f"Boolean({state}?.loading)"),
            disabled=_expr(f"!{source}?.url?.trim()"),
        )]},
        {"component": "div", "props": {"class": "text-body-2 text-medium-emphasis"},
         "text": f"使用表单中的规则检查 RSS 条目，每次最多检查前 {FEED_PREVIEW_LIMIT} 条。"},
        _stack([
            _node("VAlert", text=_expr(f"{state}?.message || ''"), type="info", variant="tonal", density="compact"),
            # FormRender always supplies a default slot. The virtual table uses its own body.
            _node("VDataTableVirtual", headers=[
                {"title": "种子标题", "key": "title", "cellProps": {"style": {"overflowWrap": "anywhere"}}},
                {"title": "大小", "key": "size", "nowrap": True, "sortable": False},
                {"title": "规则结果", "key": "reason", "nowrap": True, "sortable": False},
            ], items=_expr(f"{state}?.items || []"), height=370, fixedHeader=True,
                  density="compact", mobileBreakpoint="sm", itemValue="id",
                  show=_expr(f"Boolean({state}?.items?.length)")),
        ], show=_expr(current)),
    ]


def form(downloads, plugin_id):
    source = "model.rss_sources[model.ui_source]"
    template = "model.rule_templates[model.ui_template]"
    source_items = _selector("rss_sources", "ui_source", "选择 RSS", FEED_DEFAULTS, "RSS", "还没有 RSS 地址")
    source_items.append(_stack([
        _grid(_nested("rss_sources", "ui_source", "name", "VTextField", "RSS 名称"),
              _nested("rss_sources", "ui_source", "enabled", "VSwitch", "启用此 RSS")),
        _nested("rss_sources", "ui_source", "url", "VTextField", "RSS 地址", autocomplete="off"),
        _grid(_nested("rss_sources", "ui_source", "interval", "VTextField", "刷新间隔（分钟）",
                      placeholder="留空使用全局 Cron"),
              _nested("rss_sources", "ui_source", "initial", "VSelect", "首次读取", items=_options(
                  ("处理当前条目", "all"), ("只处理此后新增的条目", "new_only"),
              ))),
        _nested("rss_sources", "ui_source", "template", "VSelect", "规则来源", items=_expr(
            "[{title: '此 RSS 的独立规则', value: ''}, ...model.rule_templates.map("
            "t => ({title: t.name || '未命名模板', value: t.id}))]"
        )),
        _stack(_rule_editor("rss_sources", "ui_source"), show=_expr(f"!{source}?.template")),
        _node("VAlert", type="warning", variant="tonal", text=_expr(f"{source}?.legacy_rules || ''"),
              show=_expr(f"Boolean({source}?.legacy_rules)")),
        _button("确认已修正旧规则", f"delete {source}.legacy_rules;",
                show=_expr(f"Boolean({source}?.legacy_rules)")),
        *_feed_preview(source, plugin_id),
    ], show=_expr(f"Boolean({source})")))
    template_items = _selector("rule_templates", "ui_template", "选择模板", {"name": "", **RULE_DEFAULTS},
                               "模板", "还没有规则模板")
    template_items.append(_stack([
        _nested("rule_templates", "ui_template", "name", "VTextField", "模板名称"),
        *_rule_editor("rule_templates", "ui_template"),
    ], show=_expr(f"Boolean({template})")))
    api = json.dumps(f"plugin/{plugin_id}/preview")
    preview = _button("测试当前 RSS 规则",
        f"const source = {source}; if (!source) return; "
        "const rule = source.template ? model.rule_templates.find(t => t.id === source.template) : source; "
        "if (!rule) { model.ui_preview_result = '引用的规则模板已删除，请重新选择'; return; } "
        "if (source.legacy_rules) { model.ui_preview_result = '请先修正并确认迁移的旧规则'; return; } "
        "model.ui_preview_result = '正在测试规则…'; "
        f"pluginApi.post({api}, {{include: rule.include || '', exclude: rule.exclude || '', "
        "size: rule.size || '', exclude_title_only: Boolean(rule.exclude_title_only), "
        "title: model.ui_preview_title || '', description: model.ui_preview_description || '', "
        "size_gib: model.ui_preview_size || ''}).then(result => { "
        "model.ui_preview_result = result.message; model.ui_preview_pass = result.matched; "
        "}).catch(() => { model.ui_preview_result = '规则预览请求失败'; model.ui_preview_pass = false; });",
        color="primary", disabled=_expr(f"!{source}"))
    preview_items = [
        _grid(_field("VTextField", "ui_preview_title", "样本标题"),
              _field("VTextField", "ui_preview_size", "样本大小（GiB）")),
        _field("VTextarea", "ui_preview_description", "样本描述", rows=2),
        {"component": "div", "content": [preview]},
        _node("VAlert", text=_expr("model.ui_preview_result"), variant="tonal", density="compact", **{
            "type": _expr("model.ui_preview_pass ? 'success' : 'info'"),
            "show": _expr("Boolean(model.ui_preview_result)"),
        }),
    ]
    return [{"component": "VForm", "content": [_stack([
        _card("运行设置", [
            _grid(_field("VSwitch", "enabled", "启用插件"), _field("VSwitch", "onlyonce", "立即运行一次")),
            _grid(_field("VSelect", "action", "动作", items=_options(("订阅", "subscribe"), ("下载", "download"))),
                  _field("VCronField", "cron", "全局 Cron")),
            _stack([
                _grid(_field("VSelect", "downloader", "下载器", items=downloads),
                      _field("VTextField", "save_path", "保存目录", placeholder="留空自动"),
                      _field("VTextField", "daily_download_limit", "每日自动下载上限（个种子）",
                             type="number", min=0, step=1, hint="所有 RSS 共用，0 为不限", persistentHint=True)),
            ], show="action === 'download'"),
            _grid(
                _field("VSwitch", "proxy", "使用代理服务器"),
                _field("VSwitch", "filter", "使用订阅优先级规则"),
                _field("VSwitch", "by_quality", "按画质分档去重", show="action === 'download'"),
                _field("VSwitch", "notify", "发送订阅通知", show="action === 'subscribe'"),
                _field("VSwitch", "clear", "清理历史列表"),
                _field("VSwitch", "reset_download_dedup", "重置下载去重记录",
                       hint="仅在需要重新下载已提交资源时使用", persistentHint=True,
                       show="action === 'download'"),
                minimum=180,
            ),
        ]),
        _card("RSS 地址与规则", source_items),
        {"component": "VExpansionPanels", "props": {"multiple": True, "class": "ga-2"}, "content": [
            _panel("规则模板", template_items),
            _panel("离线规则预览", preview_items),
        ]},
    ])]}]
