/* AstrBot parent bridge conventions shared with Selfie Image. */
(() => {
  const embedded = () => Boolean(window.AstrBotPluginPage) || window.parent !== window || window.location.pathname.startsWith('/api/plugin/page/content/');
  const bounded = (operation, timeout, message) => new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(message)), timeout);
    Promise.resolve().then(operation).then(resolve, reject).finally(() => clearTimeout(timer));
  });
  let readiness = null;
  const bridge = () => {
    if (!readiness) readiness = bounded(async () => {
      const deadline = Date.now() + 12000;
      while (!window.AstrBotPluginPage && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve, 25));
      const value = window.AstrBotPluginPage;
      if (!value) throw new Error('AstrBot 管理页连接未就绪。');
      if (typeof value.ready === 'function') await value.ready();
      if (typeof value.apiGet !== 'function' || typeof value.apiPost !== 'function') throw new Error('AstrBot 管理通道不可用。');
      return value;
    }, 12000, 'AstrBot 管理页连接超时，请重新连接或刷新框架页面。').catch(error => { readiness = null; throw error; });
    return readiness;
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
    retry() {
      readiness = null;
      if (!window.AstrBotPluginPage) {
        const script = document.getElementById('astrbot-bridge-sdk');
        if (script) {
          const replacement = document.createElement('script');
          replacement.id = script.id; replacement.src = script.src;
          script.replaceWith(replacement);
        }
      }
    },
    async api(path, options = {}) {
      const client = await bridge();
      const method = String(options.method || 'GET').toUpperCase();
      const query = Object.fromEntries(new URLSearchParams(String(path).split('?')[1] || ''));
      if (method === 'GET') return unwrap(await bounded(() => client.apiGet(endpoint(path), query), 20000, '管理接口响应超时。'));
      const body = options.body ? JSON.parse(options.body) : {};
      return unwrap(await bounded(() => client.apiPost(`${endpoint(path)}${method === 'DELETE' ? '/delete' : ''}`, body), 20000, '管理接口响应超时。'));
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
