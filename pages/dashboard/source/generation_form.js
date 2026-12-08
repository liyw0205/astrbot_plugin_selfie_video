(() => {
  const $ = selector => document.querySelector(selector);
  let capabilities = [];
  let enabled = true;
  let mode = 'text';
  const current = () => {
    const [channel, model] = $('#test-target').value.split('\n');
    return capabilities.find(item => item.channel_name === channel && item.model === model);
  };
  const setMode = value => {
    const cap = current();
    mode = (cap?.modes || ['text']).includes(value) ? value : 'text';
    document.querySelectorAll('[data-mode]').forEach(button => {
      button.disabled = !(cap?.modes || ['text']).includes(button.dataset.mode);
      button.setAttribute('aria-pressed', String(button.dataset.mode === mode));
      button.classList.toggle('active', button.dataset.mode === mode);
    });
    $('#keyframe-fields').hidden = mode !== 'keyframe';
    $('#reference-fields').hidden = mode !== 'reference';
    $('#test-first-frame').required = mode === 'keyframe';
    $('#audio-reference-field').hidden = !cap?.reference_audio;
    $('#video-reference-field').hidden = !cap?.reference_video;
    for (const group of ['#keyframe-fields', '#reference-fields']) {
      $(group).querySelectorAll('input, textarea').forEach(input => {
        input.disabled = $(group).hidden || input.closest('label').hidden;
      });
    }
  };
  const refresh = () => {
    const cap = current();
    const labels = {v20: 'Agnes 2.0', v25: 'Agnes 2.5', v25_flash: 'Agnes 2.5 Flash', compatible: 'OpenAI 兼容'};
    $('#model-family').textContent = cap ? labels[cap.family] : '未选择模型';
    $('#test-button').disabled = !cap || !enabled;
    $('#probe-button').disabled = !cap;
    $('#test-duration').min = cap?.min_duration || 1;
    $('#test-duration').max = cap?.max_duration || 60;
    const duration = Number($('#test-duration').value) || 5;
    $('#test-duration').value = Math.max(cap?.min_duration || 1, Math.min(cap?.max_duration || 60, duration));
    $('#quality-field').hidden = !cap?.qualities?.length;
    const prior = $('#test-quality').value;
    $('#test-quality').replaceChildren();
    for (const quality of cap?.qualities || []) $('#test-quality').add(new Option(quality, quality));
    if (cap?.qualities?.includes(prior)) $('#test-quality').value = prior;
    $('#v20-options').hidden = cap?.family !== 'v20';
    setMode(mode);
  };
  const lines = selector => $(selector).value.split(/[\r\n]+/).map(value => value.trim()).filter(Boolean);
  const integer = (selector, min, max) => {
    const raw = $(selector).value.trim();
    if (!raw) return undefined;
    const number = Number(raw);
    if (!Number.isInteger(number) || number < min || number > max) throw new Error('数值参数超出范围。');
    return number;
  };
  document.querySelectorAll('[data-mode]').forEach(button => button.addEventListener('click', () => setMode(button.dataset.mode)));
  $('#test-target').addEventListener('change', refresh);
  $('#latest-task-view').addEventListener('click', () => document.querySelector('[data-tab="jobs"]').click());
  window.videoGenerationForm = {
    update(values, available = true) { capabilities = values || []; enabled = available; refresh(); },
    request() {
      if (!$('#generation-form').reportValidity()) throw new Error('请检查生成参数。');
      const cap = current();
      if (!enabled) throw new Error('视频生成已停用或正在等待恢复。');
      if (!cap) throw new Error('请先配置并选择视频模型。');
      const extra = {};
      if (cap.provider_type === 'agnes') extra.mode = mode;
      if (cap.qualities?.length) extra.quality = $('#test-quality').value;
      const seed = integer('#test-seed', 0, 2147483647);
      if (seed !== undefined) extra.seed = seed;
      const negative = $('#test-negative').value.trim();
      if (negative) extra.negative_prompt = negative;
      if (cap.family === 'v20') {
        extra.frame_rate = integer('#test-fps', 1, 60) || 24;
        const steps = integer('#test-steps', 1, 200);
        if (steps !== undefined) extra.num_inference_steps = steps;
      }
      if (mode === 'keyframe' && $('#test-last-frame').value.trim()) extra.last_frame = $('#test-last-frame').value.trim();
      if (mode === 'reference') {
        const images = lines('#test-images'), audios = cap.reference_audio ? lines('#test-audios') : [], videos = cap.reference_video ? lines('#test-videos') : [];
        if (!images.length && !audios.length && !videos.length) throw new Error('请填写至少一项参考媒体 URL。');
        if (cap.max_reference_images && images.length > cap.max_reference_images) throw new Error(`最多 ${cap.max_reference_images} 张参考图片。`);
        if (cap.max_reference_audios && audios.length > cap.max_reference_audios) throw new Error(`最多 ${cap.max_reference_audios} 段参考音频。`);
        for (const value of [...images, ...audios, ...videos]) {
          let url;
          try { url = new URL(value); } catch (_) { throw new Error('参考媒体必须为 HTTP(S) URL。'); }
          if (!['http:', 'https:'].includes(url.protocol)) throw new Error('参考媒体必须为 HTTP(S) URL。');
        }
        if (images.length) extra.images = images;
        if (audios.length) extra.audios = audios;
        if (videos.length) extra.videos = videos;
      }
      return {
        channel_name: cap.channel_name, model: cap.model,
        prompt: $('#test-prompt').value.trim(),
        duration: integer('#test-duration', cap.min_duration, cap.max_duration),
        size: $('#test-size').value,
        first_frame: mode === 'keyframe' ? $('#test-first-frame').value.trim() : '', extra,
      };
    },
    submitted(id) {
      $('#latest-task').hidden = false;
      $('#latest-task-id').textContent = id;
      $('#latest-task-status').textContent = '排队中';
      $('#latest-task-status').className = 'job-status queued';
    },
    jobs(rows) {
      const row = rows.find(item => item.id === $('#latest-task-id').textContent);
      if (!row) return;
      const labels = {queued: '排队中', running: '生成中', succeeded: '已完成', failed: '失败', cancelled: '已取消'};
      $('#latest-task-status').textContent = labels[row.status] || row.status;
      $('#latest-task-status').className = `job-status ${row.status}`;
    },
  };
})();
