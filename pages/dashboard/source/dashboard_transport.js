/* AstrBot parent bridge conventions shared with Selfie Image. */
(() => {
  const embedded = () => Boolean(window.AstrBotPluginPage) || window.parent !== window || window.location.pathname.startsWith('/api/plugin/page/content/');
  const bridge = async () => {
    const started = Date.now();
    while (!window.AstrBotPluginPage && Date.now() - started < 12000) await new Promise(resolve => setTimeout(resolve, 25));
    const value = window.AstrBotPluginPage;
    if (!value) throw new Error('AstrBot 管理页连接未就绪。');
    if (typeof value.ready === 'function') await value.ready();
    return value;
  };
  const unwrap = raw => {
    let value = raw;
    for (let depth = 0; depth < 5; depth++) {
      if (!value || typeof value !== 'object') return value;
      if (value.success === false || value.ok === false || value.status === 'error' || value.error) throw new Error(value.error || value.message || '管理操作失败。');
      if ('data' in value) value = value.data;
      else return value;
    }
    throw new Error('AstrBot 管理接口响应格式无效。');
  };
  const endpoint = path => String(path).split('?')[0].replace(/^\/api\//, '').replace(/^\/+/, '');
  window.videoDashboardTransport = {
    embedded,
    async api(path, options = {}) {
      const client = await bridge();
      const method = String(options.method || 'GET').toUpperCase();
      const query = Object.fromEntries(new URLSearchParams(String(path).split('?')[1] || ''));
      if (method === 'GET') return unwrap(await client.apiGet(endpoint(path), query));
      const body = options.body ? JSON.parse(options.body) : {};
      return unwrap(await client.apiPost(`${endpoint(path)}${method === 'DELETE' ? '/delete' : ''}`, body));
    },
    async media(jobId, active = () => true) {
      const client = await bridge();
      const chunks = []; let offset = 0, total = null;
      do {
        if (!active()) throw new Error('视频读取已取消。');
        const data = unwrap(await client.apiGet(`media/${encodeURIComponent(jobId)}/chunk`, {offset, limit: 1024 * 1024}));
        if (!Number.isSafeInteger(data.total) || data.total <= 0 || data.total > 2 * 1024 * 1024 * 1024 || data.offset !== offset || (total !== null && total !== data.total)) throw new Error('视频分块响应无效。');
        total = data.total;
        const bytes = Uint8Array.from(atob(data.base64), character => character.charCodeAt(0));
        if (!bytes.length || bytes.length > 1024 * 1024 || offset + bytes.length > total) throw new Error('视频分块长度无效。');
        chunks.push(bytes); offset += bytes.length;
      } while (offset < total);
      return new Blob(chunks, {type: 'video/mp4'});
    },
    async download(path, filename) {
      const client = await bridge();
      return client.download(endpoint(path), Object.fromEntries(new URLSearchParams(String(path).split('?')[1] || '')), filename);
    },
    async upload(file) {
      const client = await bridge();
      return unwrap(await client.upload('backups/upload/restore', file));
    },
  };
})();
