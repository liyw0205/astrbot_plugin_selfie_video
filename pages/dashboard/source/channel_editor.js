/* Video adapter for the Selfie channel/model editor conventions. */
(() => {
  const $ = selector => document.querySelector(selector);
  const strings = value => Array.isArray(value) ? value : String(value || '').split(/[\n,;]+/).map(item => item.trim()).filter(Boolean);
  const sync = () => {
    const enabled = [], overrides = {};
    $('#channel-model-rows').querySelectorAll('.model-row').forEach(row => {
      const name = row.querySelector('[data-model-name]').value.trim();
      if (name && row.querySelector('[data-model-enabled]').checked) enabled.push(name);
      if (name && row.querySelector('select').value) overrides[name] = row.querySelector('select').value;
    });
    $('#channel-models').value = enabled.join('\n');
    $('#channel-model-providers').value = JSON.stringify(overrides);
  };
  const add = (name = '', provider = '', enabled = true) => {
    const row = document.createElement('div'); row.className = 'model-row';
    const check = document.createElement('input'); check.type = 'checkbox'; check.checked = enabled; check.dataset.modelEnabled = ''; check.setAttribute('aria-label', '启用模型');
    const input = document.createElement('input'); input.value = name; input.placeholder = 'agnes-video-2.5'; input.required = true; input.dataset.modelName = ''; input.setAttribute('aria-label', '模型名');
    const select = document.createElement('select'); select.setAttribute('aria-label', '模型协议');
    for (const [value, label] of [['', '跟随渠道'], ['agnes', 'Agnes'], ['openai_video', 'OpenAI 兼容']]) select.add(new Option(label, value));
    select.value = provider;
    const remove = document.createElement('button'); remove.type = 'button'; remove.className = 'icon-button danger'; remove.title = '移除模型'; remove.setAttribute('aria-label', '移除模型'); remove.innerHTML = window.selfieIcons['trash-2'];
    remove.addEventListener('click', () => { row.remove(); sync(); });
    row.append(check, input, select, remove);
    row.addEventListener('input', sync); row.addEventListener('change', sync);
    $('#channel-model-rows').append(row);
    sync();
    return input;
  };
  $('#add-model-row').addEventListener('click', () => add().focus());
  window.videoChannelEditor = {
    open(channel) {
      $('#channel-model-rows').replaceChildren();
      const all = strings(channel.models || channel.enabled_models || channel.model);
      const enabled = channel.enabled_models !== undefined ? strings(channel.enabled_models) : all;
      for (const model of all) add(model, channel.model_provider_types?.[model] || '', enabled.includes(model));
      if (!all.length) add();
      $('#channel-timeout').value = channel.timeout || 600;
      $('#channel-model-extra').value = channel.model_extra ? JSON.stringify(channel.model_extra, null, 2) : '';
      $('#channel-key-state').textContent = channel.has_api_key ? '已配置，留空保留' : '未配置';
    },
    values() {
      sync();
      const models = [...$('#channel-model-rows').querySelectorAll('[data-model-name]')].map(input => input.value.trim()).filter(Boolean);
      if (!models.length) throw new Error('至少需要配置一个模型。');
      if (new Set(models).size !== models.length) throw new Error('模型名不能重复。');
      const model_extra = JSON.parse($('#channel-model-extra').value || '{}');
      if (!model_extra || Array.isArray(model_extra) || typeof model_extra !== 'object') throw new Error('扩展参数必须为 JSON 对象。');
      return {models, timeout: Number($('#channel-timeout').value) || 600, model_extra};
    },
  };
})();
