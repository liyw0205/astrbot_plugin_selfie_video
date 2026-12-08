/* Same channel/model picker and ordered priority rows as Selfie Image. */
(() => {
  const $ = selector => document.querySelector(selector);
  let items = [], channels = [], dirty = false, saving = false;
  const models = channel => {
    const value = channel.enabled_models ?? channel.models ?? channel.model ?? [];
    return (Array.isArray(value) ? value : String(value).split(/[\n,;]+/)).map(item => String(item).trim()).filter(Boolean);
  };
  const labels = () => channels.filter(channel => channel.enabled !== false).flatMap(channel =>
    models(channel).map(model => ({channel: channel.name, model, label: `${channel.name}/${model}`})));
  const picker = () => {
    const available = labels().filter(row => !items.includes(row.label));
    const channel = $('#priority-channel'), model = $('#priority-model');
    const priorChannel = channel.value, priorModel = model.value;
    channel.replaceChildren(); model.replaceChildren();
    for (const name of [...new Set(available.map(row => row.channel))]) channel.add(new Option(name, name));
    if ([...channel.options].some(option => option.value === priorChannel)) channel.value = priorChannel;
    for (const row of available.filter(row => row.channel === channel.value)) model.add(new Option(row.model, row.label));
    if ([...model.options].some(option => option.value === priorModel)) model.value = priorModel;
    if (!channel.options.length) channel.add(new Option('暂无可加入渠道', ''));
    if (!model.options.length) model.add(new Option('暂无可加入模型', ''));
    $('#add-priority').disabled = saving || !model.value; $('#clear-priority').disabled = saving || !items.length;
  };
  const markDirty = () => { dirty = true; $('#priority-message').classList.remove('error'); $('#priority-message').textContent = '有未保存的优先级更改'; render(); };
  const action = (icon, label, handler, disabled = false) => {
    const button = document.createElement('button'); button.type = 'button'; button.className = 'icon-button secondary';
    button.title = label; button.setAttribute('aria-label', label); button.innerHTML = window.selfieIcons[icon] || ''; button.disabled = disabled || saving;
    button.addEventListener('click', handler); return button;
  };
  const move = (index, next) => { const item = items.splice(index, 1)[0]; items.splice(next, 0, item); markDirty(); };
  const render = () => {
    $('#setting-priority').value = items.join('\n');
    const box = $('#priority-rows'); box.replaceChildren();
    const active = new Set(labels().map(row => row.label));
    items.forEach((item, index) => {
      const row = document.createElement('div'); row.className = 'model-row priority-model-row';
      const rank = document.createElement('span'); rank.className = 'priority-rank'; rank.textContent = index + 1;
      const name = document.createElement('span'); name.className = 'name'; name.textContent = item; name.title = item;
      if (!active.has(item)) { const status = document.createElement('small'); status.textContent = '已停用'; name.append(status); }
      const actions = document.createElement('div'); actions.className = 'actions';
      actions.append(action('arrow-up', '上移优先级', () => move(index, index - 1), index === 0),
        action('chevrons-up', '置顶优先级', () => move(index, 0), index === 0),
        action('arrow-down', '下移优先级', () => move(index, index + 1), index === items.length - 1),
        action('trash-2', '移除优先级', () => { items.splice(index, 1); markDirty(); }));
      row.append(rank, name, actions); box.append(row);
    });
    if (!items.length) { const empty = document.createElement('div'); empty.className = 'empty'; empty.textContent = '暂无模型优先级'; box.append(empty); }
    $('#save-priority').disabled = saving || !dirty; $('#model-call-mode').disabled = saving; picker();
  };
  $('#priority-channel').addEventListener('change', picker);
  $('#model-call-mode').addEventListener('change', markDirty);
  $('#add-priority').addEventListener('click', () => { const value = $('#priority-model').value; if (value && !items.includes(value)) { items.push(value); markDirty(); } });
  $('#clear-priority').addEventListener('click', () => { items = []; markDirty(); });
  window.videoModelPriority = {
    load(config, force = false) {
      const previous = channels;
      channels = config.video_channels || [];
      if (force || !dirty) {
        const configured = channels.flatMap(channel => models(channel).map(model => ({channel: channel.name, model, label: `${channel.name}/${model}`})));
        const entries = config.enabled_video_model_priority || [];
        items = [...new Set(entries.flatMap(entry => {
          const exact = configured.filter(row => [row.label, `${row.channel}:${row.model}`].includes(entry));
          const matches = (exact.length ? exact : configured.filter(row => row.model === entry)).map(row => row.label);
          return matches.length ? matches : [entry];
        }))];
        $('#model-call-mode').value = config.video_model_call_mode || 'sequence'; dirty = false;
        $('#priority-message').classList.remove('error'); $('#priority-message').textContent = '';
      } else {
        const allowed = new Set(channels.flatMap(channel => models(channel).map(model => `${channel.name}/${model}`)));
        items = [...new Set(items.map(item => {
          for (const old of previous) {
            const next = channels.find(channel => channel.channel_id === old.channel_id && channel.channel_id);
            if (next && item.startsWith(`${old.name}/`)) return `${next.name}/${item.slice(old.name.length + 1)}`;
          }
          return item;
        }).filter(item => allowed.has(item)))];
      }
      render();
    },
    values: () => ({enabled_video_model_priority: items.slice(), video_model_call_mode: $('#model-call-mode').value}),
    async save(api) {
      if (saving || !dirty) return null;
      saving = true; render();
      try {
        const result = await api('/api/config', {method: 'PUT', body: JSON.stringify(this.values())});
        this.load(result.config, true); $('#priority-message').classList.remove('error'); $('#priority-message').textContent = '已保存。';
        return result.config;
      } catch (error) { $('#priority-message').classList.add('error'); $('#priority-message').textContent = error.message; return null; }
      finally { saving = false; render(); }
    },
  };
})();
