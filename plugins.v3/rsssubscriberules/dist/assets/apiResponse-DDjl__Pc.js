import { importShared } from './__federation_fn_import-JrT3xvdd.js';

const {h,resolveComponent} = await importShared('vue');


// Render the plugin's existing MoviePilot form definitions with the current instance API.
function evaluate(expression, model) {
  return new Function('model', `with (model) { return (${expression}); }`)(model)
}

function renderNode(node, model, pluginApi, key) {
  const props = { key, ...node.props };
  if (model) bindFormProps(props, node.props ?? {}, model, pluginApi);
  const component = /^[A-Z]/.test(node.component) ? resolveComponent(node.component) : node.component;
  const children = node.text ?? node.content?.map((child, index) => renderNode(child, model, pluginApi, index));
  if (typeof component === 'string' || children == null) return h(component, props, children)
  return h(component, props, { default: () => children })
}

function bindFormProps(props, definition, model, pluginApi) {
  for (const [name, value] of Object.entries(definition)) {
    const expression = typeof value === 'string' && value.startsWith('{{') && value.endsWith('}}')
      ? value.slice(2, -2).trim()
      : null;
    if (name === 'model') {
      delete props.model;
      props.modelValue = model[value];
      props['onUpdate:modelValue'] = next => { model[value] = next; };
    } else if (name === 'show') {
      delete props.show;
      props.style = { ...props.style, display: evaluate(expression ?? value, model) ? undefined : 'none' };
    } else if (name.startsWith('on') && typeof value === 'string') {
      const handler = new Function('model', 'pluginApi', 'event', `with (model) { return (${value})(event); }`);
      props[name] = event => handler(model, pluginApi, event);
    } else {
      props[name] = expression === null ? value : evaluate(expression, model);
    }
  }
}

const RenderNode = {
  props: ['nodes', 'model', 'api'],
  setup: props => () => props.nodes.map((node, index) => renderNode(node, props.model, props.api, index)),
};

// MoviePilot’s plugin client can return either the host envelope or a raw plugin payload.
function unwrapResponse(response) {
  if (typeof response?.success === 'boolean' && typeof response.message === 'string' && 'data' in response) {
    if (!response.success) throw new Error(response.message)
    return response.data
  }
  return response
}

export { RenderNode as R, unwrapResponse as u };
