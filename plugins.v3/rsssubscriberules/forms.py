"""MoviePilot 原生配置表单。"""

import json

from .feeds import FEED_DEFAULTS, RULE_DEFAULTS


def _node(component, **props):
    return {"component": component, "props": props}


def _expr(code):
    return "{{ " + code + " }}"


def _row(*fields):
    return {"component": "VRow", "content": [
        {"component": "VCol", "props": {"cols": 12, "sm": 6}, "content": [field]} for field in fields
    ]}


def _options(*pairs):
    return [{"title": title, "value": value} for title, value in pairs]


def _field(component, model, label, **props):
    return _node(component, model=model, label=label, **props)


def _nested(array, index, key, component, label, **props):
    path = f"model.{array}[model.{index}]"
    return _node(component, label=label, **{
        "modelValue": _expr(f"{path}?.{key}"),
        "onUpdate:modelValue": f"value => {{ if ({path}) {path}.{key} = value; }}",
    }, **props)


def _button(label, code, **props):
    return {"component": "VBtn", "text": label, "props": {
        "type": "button", "variant": "tonal", "onClick": "() => { " + code + " }", **props,
    }}


def _card(title, contents, **props):
    return {"component": "VCard", "props": {"title": title, "variant": "outlined", "class": "mb-4", **props},
            "content": [{"component": "VCardText", "content": contents}]}


def _rule_editor(array, index):
    def field(key, component, label, **props):
        return _nested(array, index, key, component, label, **props)
    return [
        _row(field("include", "VTextField", "包含正则"), field("exclude", "VTextField", "排除正则")),
        _row(field("size", "VTextField", "种子大小（GiB）", placeholder="如 3 或 3-20"),
             field("exclude_title_only", "VSwitch", "排除规则仅匹配标题")),
    ]


def _selector(array, index, title, defaults, placeholder):
    path = f"model.{array}"
    selected = f"model.{index}"
    new_row = json.dumps(defaults, ensure_ascii=False)
    return [
        _field("VSelect", index, title, items=_expr(
            f"{path}.map((item, i) => ({{title: item.name || '{placeholder} ' + (i + 1), value: i}}))"
        )),
        _row(_button("新增", f"const id = Date.now() + '-' + Math.random().toString(36).slice(2); "
                     f"{path}.push({{...{new_row}, id}}); "
                     f"{selected} = {path}.length - 1;"),
             _button("删除当前项", f"if ({path}[{selected}]) {{ {path}.splice({selected}, 1); "
                     f"{selected} = Math.max(0, Math.min({selected}, {path}.length - 1)); }}",
                     disabled=_expr(f"!{path}[{selected}]"))),
    ]


def form(downloads, plugin_id):
    source = "model.rss_sources[model.ui_source]"
    template = "model.rule_templates[model.ui_template]"
    source_items = _selector("rss_sources", "ui_source", "选择 RSS", FEED_DEFAULTS, "RSS")
    source_items.append({"component": "div", "props": {"show": _expr(f"Boolean({source})")}, "content": [
        _row(_nested("rss_sources", "ui_source", "name", "VTextField", "RSS 名称"),
             _nested("rss_sources", "ui_source", "enabled", "VSwitch", "启用此 RSS")),
        _nested("rss_sources", "ui_source", "url", "VTextField", "RSS 地址", autocomplete="off"),
        _row(_nested("rss_sources", "ui_source", "interval", "VTextField", "刷新间隔（分钟）",
                     placeholder="留空使用全局 Cron"),
             _nested("rss_sources", "ui_source", "initial", "VSelect", "首次读取", items=_options(
                 ("处理当前条目", "all"), ("只处理此后新增的条目", "new_only"),
             ))),
        _nested("rss_sources", "ui_source", "template", "VSelect", "规则来源", items=_expr(
            "[{title: '此 RSS 的独立规则', value: ''}, ...model.rule_templates.map("
            "t => ({title: t.name || '未命名模板', value: t.id}))]"
        )),
        {"component": "div", "props": {"show": _expr(f"!{source}?.template")}, "content":
            _rule_editor("rss_sources", "ui_source")},
        _node("VAlert", type="warning", variant="tonal", text=_expr(f"{source}?.legacy_rules || ''"),
              show=_expr(f"Boolean({source}?.legacy_rules)")),
        _button("确认已修正旧规则", f"delete {source}.legacy_rules;",
                show=_expr(f"Boolean({source}?.legacy_rules)")),
    ]})
    template_items = _selector("rule_templates", "ui_template", "选择模板", {"name": "", **RULE_DEFAULTS}, "规则")
    template_items.append({"component": "div", "props": {"show": _expr(f"Boolean({template})")}, "content": [
        _nested("rule_templates", "ui_template", "name", "VTextField", "模板名称"),
        *_rule_editor("rule_templates", "ui_template"),
    ]})
    api = json.dumps(f"plugin/{plugin_id}/preview")
    preview = _button("测试当前 RSS 规则",
        f"const source = {source}; if (!source) return; "
        "const rule = source.template ? model.rule_templates.find(t => t.id === source.template) : source; "
        "if (!rule) { model.ui_preview_result = '引用的规则模板已删除，请重新选择'; return; } "
        "if (source.legacy_rules) { model.ui_preview_result = '请先修正并确认迁移的旧规则'; return; } "
        "model.ui_preview_result = '正在测试规则…'; "
        f"window.MoviePilotAPI.post({api}, {{include: rule.include || '', exclude: rule.exclude || '', "
        "size: rule.size || '', exclude_title_only: Boolean(rule.exclude_title_only), "
        "title: model.ui_preview_title || '', description: model.ui_preview_description || '', "
        "size_gib: model.ui_preview_size || ''}).then(result => { "
        "model.ui_preview_result = result.message; model.ui_preview_pass = result.matched; "
        "}).catch(() => { model.ui_preview_result = '规则预览请求失败'; model.ui_preview_pass = false; });",
        disabled=_expr(f"!{source}"))
    return [{"component": "VForm", "content": [
        _card("运行设置", [
            _row(_field("VSwitch", "enabled", "启用插件"), _field("VSwitch", "onlyonce", "立即运行一次")),
            _row(_field("VCronField", "cron", "全局 Cron"),
                 _field("VSelect", "action", "动作", items=_options(("订阅", "subscribe"), ("下载", "download")))),
            _row(_field("VSelect", "downloader", "下载器", items=downloads, show="action === 'download'"),
                 _field("VTextField", "save_path", "保存目录", placeholder="留空自动", show="action === 'download'")),
            _row(_field("VSwitch", "by_quality", "按画质分档去重", show="action === 'download'"),
                 _field("VSwitch", "proxy", "使用代理服务器")),
            _row(_field("VSwitch", "filter", "使用订阅优先级规则"),
                 _field("VSwitch", "notify", "发送订阅通知", show="action === 'subscribe'")),
            _field("VSwitch", "clear", "清理历史记录"),
        ]),
        _card("RSS 地址与规则", source_items),
        _card("规则模板", template_items),
        _card("离线规则预览", [
            _row(_field("VTextField", "ui_preview_title", "样本标题"),
                 _field("VTextField", "ui_preview_size", "样本大小（GiB）")),
            _field("VTextarea", "ui_preview_description", "样本描述", rows=2),
            preview,
            _node("VAlert", text=_expr("model.ui_preview_result"), variant="tonal", **{
                "class": "mt-3", "type": _expr("model.ui_preview_pass ? 'success' : 'info'"),
                "show": _expr("Boolean(model.ui_preview_result)"),
            }),
        ]),
    ]}]
