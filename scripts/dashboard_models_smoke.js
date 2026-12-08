async (page, options = {}) => {
  const base = options.base || 'http://127.0.0.1:14516';
  const ui = options.ui || page;
  const check = (value, message) => { if (!value) throw new Error(message); };
  const select = async (id, label) => {
    await ui.locator(id).click();
    await ui.locator('#selectPickerModal').waitFor({state: 'visible'});
    await ui.locator('#selectPickerOptions button').filter({hasText: label}).first().click();
    await ui.locator('#selectPickerModal').waitFor({state: 'hidden'});
  };
  const nav = async () => {
    if (await ui.locator('#bentoMobileMenu').isVisible()) await ui.locator('#bentoMobileMenu').click();
    await ui.locator('[data-tab="channels"]').click();
    await ui.locator('#panel-channels').waitFor({state: 'visible'});
  };
  const edit = () => ui.getByRole('button', {name: '编辑渠道', exact: true}).first().click();
  const save = async () => {
    await ui.locator('#channel-form button[type="submit"]').click();
    await ui.locator('#channel-overlay').waitFor({state: 'hidden'});
  };
  const config = async () => (await page.request.get(`${base}/api/config`, {headers: {Authorization: 'Bearer offline-dashboard'}})).json();
  await page.setViewportSize({width: 1440, height: 900});
  const baseline = await config();
  const fixtureModels = ['agnes-video-2.5', 'agnes-video-v2.0', 'agnes-video-2.5-flash'];
  const reset = await page.request.put(`${base}/api/config`, {headers: {Authorization: 'Bearer offline-dashboard'}, data: {
    video_channels: [{...baseline.video_channels[0], models: fixtureModels, enabled_models: fixtureModels, models_cache: [], models_cache_updated_at: 0}],
    enabled_video_model_priority: [], video_model_call_mode: 'sequence',
  }});
  check(reset.ok(), 'offline fixture reset failed');
  await ui.locator('#reload-all').click();
  await ui.locator('#reload-all').evaluate(async button => { while (button.disabled) await new Promise(resolve => setTimeout(resolve, 25)); });
  await nav(); await edit();
  await ui.locator('#refresh-channel-models').click();
  await ui.locator('#channel-message').filter({hasText: '已拉取 3 个模型'}).waitFor();
  check(!(await config()).video_channels[0].models_cache?.length, 'refresh wrote config before explicit save');
  await ui.locator('#open-cache-models').click();
  check(await ui.locator('#cache-model-rows .model-row').count() === 3, 'catalog missing rows');
  await ui.locator('#cache-search').fill('flash');
  check(await ui.locator('#cache-model-rows .model-row').count() === 1, 'catalog search not applied');
  await ui.locator('#cache-model-rows button').click();
  await ui.locator('#close-cache-models').click();
  const modelRows = ui.locator('#channel-model-rows .model-row');
  await modelRows.last().getByRole('button', {name: '上移模型', exact: true}).click();
  await save(); await edit();
  check(await ui.locator('#cache-model-count').textContent() === '3', 'catalog not restored after reopening');
  check(await ui.locator('#channel-key').inputValue() === '', 'saved key leaked');
  check(await modelRows.nth(1).locator('[data-model-name]').inputValue() === 'agnes-video-2.5-flash', 'model order not saved');
  await ui.locator('#channel-overlay [data-close]').first().click();
  await ui.locator('#add-priority').click();
  await ui.locator('#add-priority').click();
  const priority = ui.locator('#priority-rows .model-row');
  check(await priority.count() === 2, 'priority picker did not add distinct models');
  const moved = await priority.last().locator('.name').textContent();
  await priority.last().getByRole('button', {name: '置顶优先级', exact: true}).click();
  await select('#model-call-mode', '固定');
  await ui.locator('#save-priority').click();
  await ui.locator('#priority-message').filter({hasText: '已保存'}).waitFor();
  const saved = await config();
  check(saved.video_model_call_mode === 'fixed' && saved.enabled_video_model_priority[0] === moved, 'priority order/mode not saved');
  check(saved.video_channels[0].models_cache.length === 3, 'priority save erased catalog');
  await edit();
  const name = await ui.locator('#channel-name').inputValue();
  await ui.locator('#channel-name').fill(`${name} Updated`); await save();
  check((await config()).enabled_video_model_priority.every(item => item.startsWith(`${name} Updated/`)), 'rename left stale priorities');
  const priorOrder = (await config()).enabled_video_model_priority;
  await priority.last().getByRole('button', {name: '置顶优先级', exact: true}).click();
  const saveFailure = route => route.request().method() === 'PUT'
    ? route.fulfill({status: 503, contentType: 'application/json', body: JSON.stringify({error: 'offline configuration unavailable'})}) : route.continue();
  await page.route(`${base}/api/config`, saveFailure);
  await ui.locator('#save-priority').click();
  await ui.locator('#priority-message').filter({hasText: 'offline configuration unavailable'}).waitFor();
  check(JSON.stringify((await config()).enabled_video_model_priority) === JSON.stringify(priorOrder), 'failed priority save changed configuration');
  check(await ui.locator('#save-priority').isEnabled(), 'failed priority save cannot be retried');
  await page.unroute(`${base}/api/config`, saveFailure);
  await ui.locator('#save-priority').click();
  await ui.locator('#priority-message').filter({hasText: '已保存'}).waitFor();
  const refreshUrl = `${base}/api/refresh-video-models`;
  const failure = route => route.fulfill({status: 502, contentType: 'application/json', body: JSON.stringify({error: 'offline inventory unavailable'})});
  await page.route(refreshUrl, failure);
  await edit(); await ui.locator('#refresh-channel-models').click();
  await ui.locator('#channel-message').filter({hasText: 'offline inventory unavailable'}).waitFor();
  check(await ui.locator('#cache-model-count').textContent() === '3', 'failed refresh erased catalog');
  await page.unroute(refreshUrl, failure);
  const catalog = Array.from({length: 123}, (_, index) => `vendor/custom-video-${index}`);
  catalog[122] = 'vendor/' + 'long-model-name-'.repeat(12);
  const large = route => route.fulfill({contentType: 'application/json', body: JSON.stringify({models: catalog, updated_at: 1700000000})});
  await page.route(refreshUrl, large);
  await ui.locator('#refresh-channel-models').click();
  await ui.locator('#channel-message').filter({hasText: '已拉取 123 个模型'}).waitFor();
  await ui.locator('#open-cache-models').click();
  check(await ui.locator('#cache-model-rows .model-row').count() === 50, 'catalog pagination is unbounded');
  await ui.locator('#cache-next').click();
  check(await ui.locator('#cache-page').textContent() === '2 / 3', 'catalog next page failed');
  await ui.locator('#cache-search').fill('long-model-name');
  check(await ui.locator('#cache-model-rows .model-row').count() === 1, 'large catalog search failed');
  for (const width of [390, 320]) {
    await page.setViewportSize({width, height: 844});
    const measure = element => ({width: element.clientWidth, scroll: element.scrollWidth});
    const layout = await ui.locator('.cache-dialog').evaluate(measure);
    check(layout.scroll <= layout.width + 1, `catalog overflowed at ${width}`);
    if (options.screenshotRoot) await page.screenshot({path: `${options.screenshotRoot}/models-cache-${width}.png`});
  }
  await ui.locator('#close-cache-models').click();
  await ui.locator('#channel-overlay [data-close]').first().click();
  await page.unroute(refreshUrl, large);
  check((await config()).video_channels[0].models_cache.length === 3, 'cancelled catalog draft was persisted');
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({width, height: 844});
    const layout = await ui.locator('#panel-channels').evaluate(element => ({width: element.clientWidth, scroll: element.scrollWidth}));
    check(layout.scroll <= layout.width + 1, `priority overflowed at ${width}`);
    if (options.screenshotRoot) await page.screenshot({path: `${options.screenshotRoot}/models-priority-${width}.png`, fullPage: ui === page});
  }
  await edit();
  const delayed = async route => {
    await page.waitForTimeout(300);
    await route.fulfill({contentType: 'application/json', body: JSON.stringify({models: ['stale-model'], updated_at: 1700000000})});
  };
  await page.route(refreshUrl, delayed);
  await ui.locator('#refresh-channel-models').click();
  await ui.locator('#channel-base').fill(`${base}/different-upstream`);
  await ui.locator('#refresh-channel-models').waitFor({state: 'visible'});
  await page.waitForTimeout(500);
  check(await ui.locator('#cache-model-count').textContent() === '0', 'stale refresh applied after connection changed');
  await ui.locator('#channel-overlay [data-close]').first().click();
  await page.unroute(refreshUrl, delayed);
  await ui.locator('#clear-priority').click();
  await select('#model-call-mode', '顺序');
  await ui.locator('#save-priority').click();
  await ui.locator('#priority-message').filter({hasText: '已保存'}).waitFor();
  await ui.getByRole('button', {name: '复制渠道', exact: true}).first().click();
  await ui.locator('#channelList .channel-card').nth(1).waitFor();
  const copied = (await config()).video_channels[1];
  check(copied.has_api_key && !copied.api_key && !copied.api_keys.length, 'channel copy lost key or exposed credentials');
  await ui.locator('#channelList .channel-card').nth(1).getByRole('button', {name: '删除渠道', exact: true}).click();
  await ui.locator('#confirm-accept').click();
  await ui.locator('#channelList .channel-card').nth(1).waitFor({state: 'detached'});
  return {cached: 3, pagination: 123, rename: true, copy: true, prioritySaveRetry: true, failurePreservesCache: true, staleResponseDiscarded: true, mobile: [390, 320]};
}
