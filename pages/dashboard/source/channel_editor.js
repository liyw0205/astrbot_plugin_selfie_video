/* Selfie Image's model inventory and ordered editor, adapted to video protocols. */
(() => {
  const $ = selector => document.querySelector(selector);
  const strings = value => [...new Set((Array.isArray(value) ? value : String(value || '').split(/[\n,;]+/)).map(item => String(item).trim()).filter(Boolean))];
  const button = (icon, label, action, danger = false) => {
    const node = document.createElement('button'); node.type = 'button'; node.className = `icon-button ${danger ? 'danger' : 'secondary'}`;
    node.title = label; node.setAttribute('aria-label', label); node.innerHTML = window.selfieIcons[icon] || '';
    node.addEventListener('click', action); return node;
  };
  let cache = [], updatedAt = 0, cachePage = 0, epoch = 0, refreshing = false;
  const connection = () => JSON.stringify(['#channel-index', '#channel-base', '#channel-provider', '#channel-proxy', '#channel-key'].map(id => $(id).value));
  const rows = () => [...$('#channel-model-rows').children];
  const sync = () => {
    const enabled = [], overrides = {};
    const list = rows();
    list.forEach((row, index) => {
      const name = row.querySelector('[data-model-name]').value.trim();
      if (name && row.querySelector('[data-model-enabled]').checked) enabled.push(name);
      if (name && row.querySelector('select').value) overrides[name] = row.querySelector('select').value;
      row.querySelector('[data-up]').disabled = index === 0;
      row.querySelector('[data-down]').disabled = index === list.length - 1;
    });
    $('#channel-models').value = enabled.join('\n');
    $('#channel-model-providers').value = JSON.stringify(overrides);
    $('#enabled-model-count').textContent = `启用 ${enabled.length}`;
    $('#cache-model-count').textContent = cache.length;
    $('#cache-updated-at').textContent = updatedAt ? `缓存更新 ${new Date(updatedAt * 1000).toLocaleString('zh-CN')}` : '暂无缓存更新记录';
    $('#channel-model-empty').hidden = list.length > 0;
    if (!$('#cache-models-overlay').hidden) renderCache();
  };
  const move = (row, delta) => {
    const list = rows(), index = list.indexOf(row), sibling = list[index + delta];
    if (sibling) $('#channel-model-rows').insertBefore(delta < 0 ? row : sibling, delta < 0 ? sibling : row);
    sync();
  };
  const add = (name = '', provider = '', enabled = true) => {
    const row = document.createElement('div'); row.className = 'model-row editor-model-row';
    const check = document.createElement('input'); check.type = 'checkbox'; check.checked = enabled; check.dataset.modelEnabled = ''; check.setAttribute('aria-label', '启用模型');
    const input = document.createElement('input'); input.value = name; input.placeholder = 'agnes-video-2.5'; input.required = true; input.maxLength = 256; input.dataset.modelName = ''; input.setAttribute('aria-label', '模型名');
    const select = document.createElement('select'); select.setAttribute('aria-label', '模型协议');
    for (const [value, label] of [['', '跟随渠道'], ['agnes', 'Agnes'], ['openai_video', 'OpenAI 兼容']]) select.add(new Option(label, value));
    select.value = provider;
    const actions = document.createElement('div'); actions.className = 'actions';
    const up = button('arrow-up', '上移模型', () => move(row, -1)); up.dataset.up = '';
    const down = button('arrow-down', '下移模型', () => move(row, 1)); down.dataset.down = '';
    actions.append(up, down, button('trash-2', '移除模型', () => { row.remove(); sync(); }, true));
    row.append(check, input, select, actions);
    row.addEventListener('input', sync); row.addEventListener('change', sync);
    $('#channel-model-rows').append(row);
    sync();
    return input;
  };
  const renderCache = () => {
    const search = $('#cache-search').value.trim().toLowerCase();
    const configured = new Map(rows().map(row => [row.querySelector('[data-model-name]').value.trim(), row]));
    const filtered = cache.filter(model => model.toLowerCase().includes(search)).sort((a, b) => Number(configured.has(b)) - Number(configured.has(a)));
    const pages = Math.max(1, Math.ceil(filtered.length / 50)); cachePage = Math.min(cachePage, pages - 1);
    const box = $('#cache-model-rows'); box.replaceChildren();
    for (const model of filtered.slice(cachePage * 50, cachePage * 50 + 50)) {
      const row = document.createElement('div'); row.className = 'model-row catalog-model-row';
      const name = document.createElement('span'); name.className = 'name'; name.textContent = model; name.title = model;
      const existing = configured.get(model), active = existing?.querySelector('[data-model-enabled]').checked;
      const toggle = button(active ? 'x' : 'plus', active ? '停用模型' : '启用模型', () => {
        if (existing) existing.querySelector('[data-model-enabled]').checked = !active;
        else add(model);
        sync();
      });
      row.append(name, toggle); box.append(row);
    }
    if (!filtered.length) { const empty = document.createElement('div'); empty.className = 'empty'; empty.textContent = cache.length ? '没有匹配的缓存模型' : '暂无缓存模型'; box.append(empty); }
    $('#cache-models-summary').textContent = `匹配 ${filtered.length} / 缓存 ${cache.length}`;
    $('#cache-page').textContent = `${cachePage + 1} / ${pages}`;
    $('#cache-prev').disabled = cachePage === 0; $('#cache-next').disabled = cachePage === pages - 1;
  };
  const closeCache = () => {
    const open = !$('#cache-models-overlay').hidden;
    $('#cache-models-overlay').hidden = true; $('#channel-form').inert = false;
    if (open) $('#open-cache-models').focus();
  };
  $('#add-model-row').addEventListener('click', () => add().focus());
  $('#open-cache-models').addEventListener('click', () => {
    cachePage = 0; $('#cache-search').value = ''; $('#cache-models-overlay').hidden = false;
    $('#channel-form').inert = true; renderCache(); $('#cache-search').focus();
  });
  $('#close-cache-models').addEventListener('click', closeCache);
  $('#cache-models-overlay').addEventListener('click', event => { if (event.target.id === 'cache-models-overlay') closeCache(); });
  $('#cache-search').addEventListener('input', () => { cachePage = 0; renderCache(); });
  $('#cache-prev').addEventListener('click', () => { cachePage--; renderCache(); });
  $('#cache-next').addEventListener('click', () => { cachePage++; renderCache(); });
  document.addEventListener('keydown', event => {
    if ($('#cache-models-overlay').hidden) return;
    if (event.key === 'Escape') { event.preventDefault(); event.stopImmediatePropagation(); closeCache(); }
    if (event.key === 'Tab') {
      const nodes = [...$('#cache-models-overlay').querySelectorAll('button:not(:disabled), input')];
      const index = nodes.indexOf(document.activeElement); event.preventDefault();
      nodes[(index + (event.shiftKey ? nodes.length - 1 : 1)) % nodes.length].focus();
    }
  });
  for (const id of ['#channel-base', '#channel-provider', '#channel-proxy', '#channel-key']) $(id).addEventListener('input', () => {
    epoch++; cache = []; updatedAt = 0; sync();
  });
  window.videoChannelEditor = {
    open(channel) {
      epoch++; closeCache(); cache = strings(channel.models_cache || []); updatedAt = channel.models_cache_updated_at || 0;
      $('#channel-model-rows').replaceChildren();
      const all = strings(channel.models || channel.enabled_models || channel.model);
      const enabled = channel.enabled_models !== undefined ? strings(channel.enabled_models) : all;
      for (const model of all) add(model, channel.model_provider_types?.[model] || '', enabled.includes(model));
      $('#channel-timeout').value = channel.timeout || 600;
      $('#channel-model-extra').value = channel.model_extra ? JSON.stringify(channel.model_extra, null, 2) : '';
      $('#channel-key-state').textContent = channel.has_api_key ? '已配置，留空保留' : '未配置'; sync();
    },
    values() {
      sync();
      const models = [...$('#channel-model-rows').querySelectorAll('[data-model-name]')].map(input => input.value.trim()).filter(Boolean);
      if (new Set(models).size !== models.length) throw new Error('模型名不能重复。');
      const model_extra = JSON.parse($('#channel-model-extra').value || '{}');
      if (!model_extra || Array.isArray(model_extra) || typeof model_extra !== 'object') throw new Error('扩展参数必须为 JSON 对象。');
      return {models, timeout: Number($('#channel-timeout').value) || 600, model_extra, models_cache: cache.slice(), models_cache_updated_at: updatedAt};
    },
    async refresh(api, channel) {
      if (refreshing) return;
      const identity = connection(), current = epoch; refreshing = true; $('#refresh-channel-models').disabled = true;
      $('#channel-form button[type="submit"]').disabled = true;
      $('#channel-message').classList.remove('error'); $('#channel-message').textContent = '正在拉取模型...';
      try {
        const data = await api('/api/refresh-video-models', {method: 'POST', body: JSON.stringify({channel})});
        if (current !== epoch || identity !== connection() || $('#channel-overlay').hidden) return;
        cache = strings(data.models); updatedAt = data.updated_at || 0; cachePage = 0; sync();
        $('#channel-message').textContent = `已拉取 ${cache.length} 个模型，尚未保存`;
      } catch (error) {
        if (current === epoch && identity === connection() && !$('#channel-overlay').hidden) {
          $('#channel-message').classList.add('error'); $('#channel-message').textContent = error.message;
        }
      } finally { refreshing = false; $('#refresh-channel-models').disabled = false; $('#channel-form button[type="submit"]').disabled = false; }
    },
  };
})();
