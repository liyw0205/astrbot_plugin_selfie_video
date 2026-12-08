async (page, options = {}) => {
  const base = options.base || 'http://127.0.0.1:14516';
  const errors = [];
  const onError = error => errors.push(error.message);
  page.on('pageerror', onError);
  const contentUrl = `${base}/api/plugin/page/content/astrbot_plugin_selfie_video/dashboard`;
  const hostUrl = `${base}/__embedded_smoke__`;
  const sdkUrl = `${base}/api/plugin/page/bridge-sdk.js?page_token=offline-page`;
  const html = await (await page.request.get(base)).text();
  let scenario = 'success';
  let sdkLoads = 0;
  const sdk = `(() => {
    let sequence = 0;
    const pending = new Map();
    window.addEventListener('message', event => {
      if (event.source !== window.parent || event.data?.type !== 'fixture-response') return;
      const waiter = pending.get(event.data.id);
      if (!waiter) return;
      pending.delete(event.data.id);
      if (event.data.error) waiter.reject(new Error(event.data.error));
      else waiter.resolve(event.data.result);
    });
    const call = (action, endpoint, payload) => new Promise((resolve, reject) => {
      const id = ++sequence;
      pending.set(id, {resolve, reject});
      window.parent.postMessage({type: 'fixture-request', id, action, endpoint, payload}, '*');
    });
    window.AstrBotPluginPage = {
      ready: () => call('ready'),
      apiGet: (endpoint, query = {}) => call('get', endpoint, query),
      apiPost: (endpoint, body) => call('post', endpoint, body),
      download: (endpoint, query, name) => call('download', endpoint, {query, name}),
    };
  })();`;
  const hostMarkup = () => `<!doctype html><html><head><meta charset="utf-8"><link rel="icon" href="data:,"></head>
    <body style="margin:0"><iframe title="plugin" sandbox="allow-scripts allow-forms allow-downloads" src="${contentUrl}" style="width:100%;height:100vh;border:0"></iframe><script>
    window.__bridgeCalls = [];
    window.__readyFailure = ${scenario === 'ready-failure'};
    window.__backupsFailure = ${scenario === 'backups-failure'};
    const headers = {'Authorization': 'Bearer offline-dashboard', 'Content-Type': 'application/json'};
    window.addEventListener('message', async event => {
      const frame = document.querySelector('iframe');
      const message = event.data;
      if (event.source !== frame.contentWindow || message?.type !== 'fixture-request') return;
      const {id, action, endpoint, payload} = message;
      window.__bridgeCalls.push({action, endpoint});
      try {
        let result;
        if (action === 'ready') {
          if (window.__readyFailure) throw new Error('宿主连接暂不可用');
          result = {};
        } else if (action === 'download') result = {};
        else if (window.__backupsFailure && endpoint === 'backups') throw new Error('备份接口暂不可用');
        else if (action === 'get' && endpoint.endsWith('/chunk')) {
          const response = await fetch('/api/' + endpoint.replace(/\\/chunk$/, ''), {headers});
          if (!response.ok) throw new Error('fixture media missing');
          const bytes = new Uint8Array(await response.arrayBuffer());
          const chunk = bytes.subarray(Number(payload.offset), Number(payload.offset) + Number(payload.limit));
          let binary = ''; for (const byte of chunk) binary += String.fromCharCode(byte);
          result = {success: true, data: {offset: Number(payload.offset), total: bytes.length, base64: btoa(binary)}};
        } else {
          const method = action === 'get' ? 'GET' : endpoint === 'config' ? 'PUT' : endpoint.endsWith('/delete') ? 'DELETE' : 'POST';
          const url = '/api/' + endpoint.replace(/\\/delete$/, '') + (action === 'get' ? '?' + new URLSearchParams(payload) : '');
          const response = await fetch(url, {method, headers, ...(method === 'GET' ? {} : {body: JSON.stringify(payload)})});
          const body = await response.json();
          if (!response.ok) throw new Error(body.error || 'fixture request failed');
          result = {data: {success: true, data: body}};
        }
        event.source.postMessage({type: 'fixture-response', id, result}, '*');
      } catch (error) { event.source.postMessage({type: 'fixture-response', id, error: error.message}, '*'); }
    });
    <\/script></body></html>`;
  const hostHandler = route => route.fulfill({contentType: 'text/html', body: hostMarkup()});
  const contentHandler = route => route.fulfill({contentType: 'text/html', body: html.replace('src="/api/plugin/page/bridge-sdk.js"', `src="${sdkUrl}"`)});
  const sdkHandler = async route => {
    sdkLoads += 1;
    await page.waitForTimeout(300);
    await route.fulfill({contentType: 'application/javascript', body: scenario === 'sdk-missing' ? '/* unavailable SDK fixture */' : sdk});
  };
  await page.route(hostUrl, hostHandler);
  await page.route(contentUrl, contentHandler);
  await page.route(sdkUrl, sdkHandler);
  const ui = page.frameLocator('iframe');
  const connect = async () => {
    await page.goto(hostUrl);
    await ui.locator('#app-view').waitFor({state: 'visible', timeout: 18000}).catch(error => {
      throw new Error(`Embedded startup failed: ${errors.join('; ') || error.message}`);
    });
    await ui.locator('.header-brand img.header-logo').evaluate(async logo => {
      await logo.decode();
      const box = logo.getBoundingClientRect();
      if (!logo.src.startsWith('data:image/png;base64,') || !logo.naturalWidth || box.width !== 34 || box.height !== 34) throw new Error('sandbox logo did not render at stable dimensions');
    });
    if (await ui.locator('#login-view').isVisible()) throw new Error('embedded mode exposed standalone login');
    if (await ui.locator('#token-input').inputValue()) throw new Error('embedded mode populated Web Token');
  };
  try {
    await page.setViewportSize({width: 1280, height: 800});
    await connect();
    const frame = page.frames().find(frame => frame.url() === contentUrl);
    if (!await frame.evaluate(() => { try { window.sessionStorage.getItem('probe'); return false; } catch (_) { return true; } })) throw new Error('fixture did not restrict storage');
    await ui.locator('#status-version').filter({hasText: /\d+\.\d+/}).waitFor();
    await ui.locator('#status-models').filter({hasText: /^[1-9]/}).waitFor();
    await ui.locator('#test-prompt').fill('A slow camera move through a quiet scene.');
    await ui.locator('#test-button').click();
    await ui.locator('#confirm-cancel').click();
    if (await page.evaluate(() => window.__bridgeCalls.some(item => item.endpoint === 'test'))) throw new Error('cancelled confirmation submitted generation');
    await ui.locator('#test-button').click();
    await ui.locator('#confirm-accept').click();
    await ui.locator('#latest-task-status').filter({hasText: '已完成'}).waitFor({timeout: 25000});
    const id = await ui.locator('#latest-task-id').textContent();
    await ui.locator('[data-tab="jobs"]').click();
    const row = ui.locator('#jobs-body tr').filter({hasText: id});
    await row.getByRole('button', {name: '播放视频', exact: true}).click();
    await frame.waitForFunction(() => document.querySelector('#video-player').readyState >= 2);
    const media = await ui.locator('#video-player').evaluate(async video => {
      await video.play(); await new Promise(resolve => setTimeout(resolve, 300));
      return {width: video.videoWidth, height: video.videoHeight, time: video.currentTime};
    });
    if (!media.width || !media.height || !media.time) throw new Error('embedded playback failed');
    await ui.locator('#player-overlay [data-close]').click();
    await row.getByRole('button', {name: '下载视频', exact: true}).click();
    await page.waitForFunction(() => window.__bridgeCalls.some(item => item.action === 'download'));
    const calls = await page.evaluate(() => window.__bridgeCalls);
    if (!calls.some(item => item.endpoint === 'test' && item.action === 'post')) throw new Error('generation bypassed parent bridge');
    if (!calls.some(item => item.endpoint?.endsWith('/chunk'))) throw new Error('playback bypassed protected chunks');
    if (options.screenshotRoot) await page.screenshot({path: `${options.screenshotRoot}/embedded-jobs.png`});

    scenario = 'ready-failure';
    await page.goto(hostUrl);
    await ui.locator('#embedded-message').filter({hasText: '宿主连接暂不可用'}).waitFor();
    await page.evaluate(() => { window.__readyFailure = false; });
    await ui.locator('#embedded-retry').click();
    await ui.locator('#app-view').waitFor({state: 'visible'});

    scenario = 'sdk-missing';
    await page.goto(hostUrl);
    await ui.locator('#embedded-retry').waitFor({state: 'visible', timeout: 18000});
    if (await ui.locator('#login-view').isVisible()) throw new Error('SDK failure fell back to login');
    scenario = 'success';
    await ui.locator('#embedded-retry').click();
    await ui.locator('#app-view').waitFor({state: 'visible', timeout: 18000});

    scenario = 'backups-failure';
    await page.setViewportSize({width: 390, height: 844});
    await connect();
    await ui.locator('#dashboard-message').filter({hasText: '备份接口暂不可用'}).waitFor();
    const mobile = page.frames().find(frame => frame.url() === contentUrl);
    if (await mobile.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)) throw new Error('embedded mobile page overflowed');
    if (options.screenshotRoot) await page.screenshot({path: `${options.screenshotRoot}/embedded-mobile.png`});
    await page.evaluate(() => { window.__backupsFailure = false; });
    await ui.locator('#bentoMobileMenu').click();
    await ui.locator('#reload-all').click();
    await ui.locator('#dashboard-message').filter({hasText: /^$/}).waitFor({state: 'attached'});
    const models = options.modelsSmoke ? await options.modelsSmoke(page, {base, ui, screenshotRoot: options.screenshotRoot}) : null;
    if (models && !await page.evaluate(() => window.__bridgeCalls.some(item => item.endpoint === 'refresh-video-models'))) throw new Error('model inventory bypassed parent bridge');
    const styles = options.styleSmoke ? await options.styleSmoke(page, {ui, screenshotRoot: options.screenshotRoot, screenshotPrefix: 'sandbox-unified'}) : null;
    if (errors.length) throw new Error(errors.join('\n'));
    return {media, calls: calls.length, sdkLoads, storageRestricted: true, retry: true, partialDataFailure: true, models, styles, pageErrors: errors.length};
  } finally {
    await page.unroute(hostUrl, hostHandler);
    await page.unroute(contentUrl, contentHandler);
    await page.unroute(sdkUrl, sdkHandler);
    page.off('pageerror', onError);
  }
}
