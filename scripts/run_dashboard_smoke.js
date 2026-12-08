const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {spawn} = require('node:child_process');
const {chromium} = require('playwright');

async function main() {
  const root = path.resolve(__dirname, '..');
  const screenshots = path.join(root, 'test-results');
  fs.mkdirSync(screenshots, {recursive: true});
  const args = ['scripts/dev_dashboard.py', '--port', '0'];
  if (process.env.SELFIE_VIDEO_TEST_CLIP) args.push('--clip', process.env.SELFIE_VIDEO_TEST_CLIP);
  const server = spawn(process.env.PYTHON || 'python', args, {cwd: root, stdio: ['ignore', 'pipe', 'pipe']});
  let output = '';
  server.stderr.on('data', buffer => { output += buffer.toString(); });
  const exited = new Promise(resolve => server.once('exit', resolve));
  let browser;
  try {
    const base = await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error(`Dashboard start timeout: ${output}`)), 30000);
      server.once('error', error => { clearTimeout(timeout); reject(error); });
      server.once('exit', code => { clearTimeout(timeout); reject(new Error(`Dashboard exited (${code}): ${output}`)); });
      server.stdout.on('data', buffer => {
        output += buffer.toString();
        const match = output.match(/Offline dashboard: (http:\/\/127\.0\.0\.1:\d+)/);
        if (match) { clearTimeout(timeout); resolve(match[1]); }
      });
    });
    browser = await chromium.launch({headless: true});
    const page = await browser.newPage();
    const smoke = vm.runInNewContext(fs.readFileSync(path.join(__dirname, 'dashboard_smoke.js'), 'utf8'));
    const result = await smoke(page, {base, screenshotRoot: screenshots});
    console.log(JSON.stringify(result));
    await page.setViewportSize({width: 1440, height: 900});
    await page.locator('#token-input').fill('offline-dashboard');
    await page.locator('#login-form button').click();
    await page.locator('#app-view').waitFor({state: 'visible'});
    const modelsSmoke = vm.runInNewContext(fs.readFileSync(path.join(__dirname, 'dashboard_models_smoke.js'), 'utf8'));
    console.log(JSON.stringify(await modelsSmoke(page, {base, screenshotRoot: screenshots})));
    const styleSmoke = vm.runInNewContext(fs.readFileSync(path.join(__dirname, 'dashboard_style_smoke.js'), 'utf8'));
    console.log(JSON.stringify(await styleSmoke(page, {screenshotRoot: screenshots})));
    const embeddedPage = await browser.newPage();
    const bridgeSmoke = vm.runInNewContext(fs.readFileSync(path.join(__dirname, 'dashboard_bridge_smoke.js'), 'utf8'));
    console.log(JSON.stringify(await bridgeSmoke(embeddedPage, {base, screenshotRoot: screenshots})));
    const sandboxedPage = await browser.newPage();
    const embedSmoke = vm.runInNewContext(fs.readFileSync(path.join(__dirname, 'dashboard_embed_smoke.js'), 'utf8'));
    console.log(JSON.stringify(await embedSmoke(sandboxedPage, {base, modelsSmoke, styleSmoke, screenshotRoot: screenshots})));
  } finally {
    if (browser) await browser.close();
    if (server.exitCode === null) server.kill('SIGTERM');
    await exited;
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
