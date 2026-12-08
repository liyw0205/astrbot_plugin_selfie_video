async (page, options = {}) => {
  const base = options.base || 'http://127.0.0.1:14516';
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.setViewportSize({width: 1280, height: 800});
  await page.addInitScript(({base}) => {
    const calls = [];
    window.__bridgeCalls = calls;
    const headers = {'Authorization': 'Bearer offline-dashboard', 'Content-Type': 'application/json'};
    const unwrapHttp = async response => {
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || 'fixture request failed');
      return {data: {success: true, data: body}};
    };
    window.AstrBotPluginPage = {
      ready: async () => ({}),
      async apiGet(endpoint, query = {}) {
        calls.push({action: 'get', endpoint});
        if (endpoint.endsWith('/chunk')) {
          const response = await fetch(`${base}/api/${endpoint.replace(/\/chunk$/, '')}`, {headers});
          if (!response.ok) throw new Error('fixture media missing');
          const bytes = new Uint8Array(await response.arrayBuffer());
          const chunk = bytes.subarray(Number(query.offset), Number(query.offset) + Number(query.limit));
          let binary = ''; for (const byte of chunk) binary += String.fromCharCode(byte);
          return {success: true, data: {offset: Number(query.offset), total: bytes.length, base64: btoa(binary)}};
        }
        return unwrapHttp(await fetch(`${base}/api/${endpoint}?${new URLSearchParams(query)}`, {headers}));
      },
      async apiPost(endpoint, body) {
        calls.push({action: 'post', endpoint});
        const method = endpoint === 'config' ? 'PUT' : endpoint.endsWith('/delete') ? 'DELETE' : 'POST';
        const route = endpoint.replace(/\/delete$/, '');
        return unwrapHttp(await fetch(`${base}/api/${route}`, {method, headers, body: JSON.stringify(body)}));
      },
      async download(endpoint, query, name) { calls.push({action: 'download', endpoint, name}); },
    };
  }, {base});
  await page.goto(base);
  await page.locator('#app-view').waitFor({state: 'visible'});
  if (await page.locator('#token-input').inputValue()) throw new Error('embedded mode populated Web Token');
  await page.locator('#test-prompt').fill('A slow camera move through a quiet scene.');
  await page.locator('#test-button').click();
  await page.locator('#confirm-accept').click();
  await page.locator('#latest-task-status').filter({hasText: '已完成'}).waitFor({timeout: 25000});
  const id = await page.locator('#latest-task-id').textContent();
  await page.locator('[data-tab="jobs"]').click();
  const row = page.locator('#jobs-body tr').filter({hasText: id});
  await row.getByRole('button', {name: '播放视频', exact: true}).click();
  await page.waitForFunction(() => document.querySelector('#video-player').readyState >= 2);
  const media = await page.locator('#video-player').evaluate(async video => {
    await video.play(); await new Promise(resolve => setTimeout(resolve, 300));
    return {width: video.videoWidth, height: video.videoHeight, time: video.currentTime};
  });
  if (!media.width || !media.height || !media.time) throw new Error('embedded playback failed');
  await page.locator('#player-overlay [data-close]').click();
  await row.getByRole('button', {name: '下载视频', exact: true}).click();
  await page.waitForFunction(() => window.__bridgeCalls.some(item => item.action === 'download'));
  const calls = await page.evaluate(() => window.__bridgeCalls);
  if (!calls.some(item => item.endpoint === 'test' && item.action === 'post')) throw new Error('generation bypassed parent bridge');
  if (!calls.some(item => item.endpoint.endsWith('/chunk'))) throw new Error('playback bypassed protected chunks');
  if (errors.length) throw new Error(errors.join('\n'));
  if (options.screenshotRoot) await page.screenshot({path: `${options.screenshotRoot}/embedded-jobs.png`, fullPage: true});
  return {media, calls: calls.length, webTokenInForm: false, pageErrors: errors.length};
}
