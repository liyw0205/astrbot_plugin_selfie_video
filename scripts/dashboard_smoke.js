async (page, options = {}) => {
  const base = options.base || 'http://127.0.0.1:14516';
  const errors = [], submitted = [];
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => {
    if (request.method() === 'POST' && request.url().endsWith('/api/test')) submitted.push(request.postDataJSON());
  });
  await page.setViewportSize({width: 1440, height: 900});
  await page.addInitScript(() => {
    sessionStorage.removeItem('selfie-video-token');
    sessionStorage.removeItem('selfie-video-api-base');
  });
  await page.goto(base);
  check(await page.locator('img.header-logo').count() === 3, 'brand logos missing');
  await page.locator('#login-view img.header-logo').evaluate(async logo => {
    await logo.decode();
    const box = logo.getBoundingClientRect();
    if (!logo.src.startsWith('data:image/png;base64,') || !logo.naturalWidth || box.width !== 36 || box.height !== 36) throw new Error('login logo did not render at stable dimensions');
  });
  await page.locator('#token-input').fill('offline-dashboard');
  await page.locator('#login-form button').click();
  await page.locator('#app-view').waitFor({state: 'visible'});
  const select = async (id, label) => {
    await page.locator(id).click();
    await page.locator('#selectPickerModal').waitFor({state: 'visible'});
    await page.locator('#selectPickerOptions button').filter({hasText: label}).first().click();
    await page.locator('#selectPickerModal').waitFor({state: 'hidden'});
  };
  const settleNavigation = () => page.waitForFunction(() =>
    !matchMedia('(max-width: 1180px)').matches || document.querySelector('header.app-shell').getBoundingClientRect().right <= 1
  );
  const nav = async tab => {
    if (await page.locator('#bentoMobileMenu').isVisible()) await page.locator('#bentoMobileMenu').click();
    await page.locator(`[data-tab="${tab}"]`).click();
    await page.locator(`#panel-${tab}`).waitFor({state: 'visible'});
    await settleNavigation();
  };
  const generate = async () => {
    const prior = await page.locator('#latest-task-id').textContent();
    await page.locator('#test-button').click();
    await page.locator('#confirm-accept').click();
    await page.waitForFunction(previous => {
      const id = document.querySelector('#latest-task-id').textContent;
      return id && id !== previous;
    }, prior);
    await page.locator('#latest-task-status').filter({hasText: '已完成'}).waitFor({timeout: 25000});
    return page.locator('#latest-task-id').textContent();
  };
  await page.locator('#test-prompt').fill('A steady camera moves past flowers.');
  const first = await generate();
  check(submitted[0].extra.mode === 'text', 'text mode not submitted');
  await page.locator('[data-mode="keyframe"]').click();
  await page.locator('#test-first-frame').fill(`${base}/first.png`);
  await page.locator('#test-last-frame').fill(`${base}/last.png`);
  await select('#test-quality', '1080P');
  await page.locator('#test-duration').fill('6');
  await page.locator('#test-seed').fill('0');
  await generate();
  check(submitted[1].extra.mode === 'keyframe' && submitted[1].extra.last_frame.endsWith('/last.png'), 'keyframes lost');
  check(submitted[1].extra.seed === 0 && submitted[1].extra.quality === '1080P', 'numeric/quality options lost');
  await page.locator('[data-mode="reference"]').click();
  await page.locator('#test-images').fill(`${base}/image.png`);
  await page.locator('#test-audios').fill(`${base}/audio.mp3`);
  await page.locator('#test-videos').fill(`${base}/video.mp4`);
  await generate();
  check(submitted[2].extra.mode === 'reference' && submitted[2].extra.videos.length === 1, 'reference options lost');
  await select('#test-target', 'agnes-video-2.5-flash');
  check(!(await page.locator('#video-reference-field').isVisible()), 'Flash exposes unsupported video reference');
  check((await page.locator('#test-quality option').allTextContents()).join() === '720P', 'Flash quality not restricted');
  await select('#test-target', 'agnes-video-v2.0');
  check(!(await page.locator('[data-mode="reference"]').isVisible()), '2.0 exposes unsupported reference mode');
  await page.locator('[data-mode="keyframe"]').click();
  await page.locator('#v20-options summary').click();
  await page.locator('#test-fps').fill('24');
  await page.locator('#test-steps').fill('30');
  await generate();
  check(submitted[3].extra.num_inference_steps === 30, '2.0 inference steps lost');
  await nav('channels');
  await page.getByRole('button', {name: '编辑渠道', exact: true}).click();
  check(await page.locator('#channel-key').inputValue() === '', 'saved key leaked to editor');
  await page.locator('#channel-name').fill('Agnes Renamed');
  await page.locator('#channel-model-extra').locator('..').locator('..').locator('summary').click();
  await page.locator('#channel-model-extra').fill('{"quality":"1080P"}');
  const rows = page.locator('#channel-model-rows .model-row');
  await rows.nth(2).locator('[data-model-enabled]').uncheck();
  await page.locator('#channel-form button[type="submit"]').click();
  await page.locator('#channel-overlay').waitFor({state: 'hidden'});
  check((await page.locator('#test-target option').allTextContents()).length === 2, 'disabled model remains selectable');
  check((await page.locator('#channelList').innerText()).includes('Agnes Renamed'), 'channel rename failed');
  await page.getByRole('button', {name: '编辑渠道', exact: true}).click();
  check((await page.locator('#channel-model-extra').inputValue()).includes('1080P'), 'channel defaults not persisted');
  check(await page.locator('#channel-key').inputValue() === '', 'key reappeared after save');
  await page.locator('#channel-overlay [data-close]').first().click();
  await nav('jobs');
  const completed = page.locator('#jobs-body tr').filter({hasText: first});
  const play = async () => {
    await completed.getByRole('button', {name: '播放视频', exact: true}).click();
    await page.waitForFunction(() => document.querySelector('#video-player').readyState >= 2);
    const result = await page.locator('#video-player').evaluate(async video => {
      await video.play();
      await new Promise(resolve => setTimeout(resolve, 350));
      const canvas = document.createElement('canvas'); canvas.width = video.videoWidth; canvas.height = video.videoHeight;
      const context = canvas.getContext('2d'); context.drawImage(video, 0, 0);
      const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
      let lit = 0; for (let i = 0; i < pixels.length; i += 4) if (pixels[i] + pixels[i + 1] + pixels[i + 2] > 30) lit++;
      return {width: video.videoWidth, height: video.videoHeight, time: video.currentTime, lit};
    });
    check(result.width > 0 && result.height > 0 && result.time > 0 && result.lit > 100, 'video blank or not moving');
    return result;
  };
  const desktopVideo = await play();
  if (options.screenshotRoot) await page.screenshot({path: `${options.screenshotRoot}/playback-desktop.png`});
  await page.locator('#player-overlay [data-close]').click();
  check((await page.locator('#video-player').getAttribute('src')) === null, 'player URL not cleared');
  await nav('test');
  await page.locator('[data-mode="text"]').click();
  for (const viewport of [{width: 1440, height: 900}, {width: 390, height: 844}, {width: 320, height: 720}]) {
    await page.setViewportSize(viewport);
    await settleNavigation();
    const layout = await page.evaluate(() => ({width: innerWidth, scrollWidth: document.documentElement.scrollWidth}));
    check(layout.scrollWidth <= layout.width + 1, `horizontal page overflow at ${viewport.width}`);
    if (options.screenshotRoot) await page.screenshot({path: `${options.screenshotRoot}/generation-${viewport.width}.png`, fullPage: true});
    await select('#test-size', '9:16');
    await nav('settings');
    await nav('test');
  }
  await page.setViewportSize({width: 390, height: 844});
  await nav('jobs');
  check(await page.locator('#panel-jobs table').evaluate(table => table.getBoundingClientRect().width >= 680), 'mobile job columns compressed');
  const mobileVideo = await play();
  if (options.screenshotRoot) await page.screenshot({path: `${options.screenshotRoot}/playback-mobile.png`});
  await page.locator('#player-overlay [data-close]').click();
  await nav('backups');
  await page.locator('#create-backup').click();
  await page.locator('#confirm-accept').click();
  await page.locator('#backups-body tr').waitFor();
  check((await page.locator('#backups-body tr').count()) >= 1, 'backup not created');
  await nav('test');
  await page.locator('#bentoMobileMenu').click();
  await page.locator('#logout-button').click();
  await page.locator('#login-view').waitFor({state: 'visible'});
  check(await page.locator('#token-input').inputValue() === '', 'token left in login field after logout');
  check((await page.locator('#video-player').getAttribute('src')) === null, 'video survived logout');
  check(errors.length === 0, errors.join('\n'));
  return {submitted: submitted.length, desktopVideo, mobileVideo, pageErrors: errors.length};
}
