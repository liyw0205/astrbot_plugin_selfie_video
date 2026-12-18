async (page, options = {}) => {
  const ui = options.ui || page;
  const screenshotPrefix = options.screenshotPrefix || 'unified';
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  const measure = () => ui.locator('body').evaluate(body => {
    const style = getComputedStyle(body);
    const shell = document.querySelector('main.app-shell');
    const grid = document.querySelector('#generation-form .video-generation-options .dashboard-filter-grid');
    const nav = document.querySelector('#pageNav button.active');
    const menu = document.querySelector('#bentoMobileMenu');
    const fallback = document.querySelector('#sidebarLogoMenu');
    return {
      primary: style.getPropertyValue('--primary').trim(),
      sidebar: document.querySelector('#dashboardSidebar').getBoundingClientRect().width,
      mainLeft: shell.getBoundingClientRect().left,
      overflow: document.documentElement.scrollWidth > innerWidth,
      columns: getComputedStyle(grid).gridTemplateColumns.split(' ').length,
      navHeight: nav.getBoundingClientRect().height,
      labelSize: getComputedStyle(grid.querySelector('label')).fontSize,
      inputWeight: getComputedStyle(grid.querySelector('input')).fontWeight,
      menuOverlap: menu.getBoundingClientRect().height > 0 && !fallback.hidden,
    };
  });
  const navigate = async tab => {
    if (await ui.locator('#bentoMobileMenu').isVisible()) await ui.locator('#bentoMobileMenu').click();
    await ui.locator(`[data-tab="${tab}"]`).click();
    await ui.locator(`#panel-${tab}`).waitFor({state: 'visible'});
    await ui.locator('body').evaluate(async () => {
      while (matchMedia('(max-width: 1180px)').matches && document.querySelector('header.app-shell').getBoundingClientRect().right > 1) {
        await new Promise(resolve => requestAnimationFrame(resolve));
      }
      scrollTo(0, 0);
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    });
  };
  const viewports = [];
  for (const width of [1440, 1180, 900, 640, 390, 320]) {
    await page.setViewportSize({width, height: width <= 390 ? 720 : 900});
    await navigate('test');
    const layout = await measure();
    check(layout.primary === '#5964f2', 'dashboard did not load the shared theme');
    check(layout.sidebar === 224 && layout.navHeight >= 40, `shared sidebar differs at ${width}`);
    check(layout.labelSize === '12px' && layout.inputWeight === '400', 'form typography differs from the shared dashboard');
    const expectedOptionColumns = width <= 640 ? 2 : 1;
    check(layout.columns === expectedOptionColumns && !layout.overflow, `video generation options overflowed at ${width}`);
    check(!layout.menuOverlap, `mobile navigation buttons overlap at ${width}`);
    check(width > 1180 ? layout.mainLeft === 224 : layout.mainLeft === 0, `main content did not follow the sidebar at ${width}`);
    if (options.screenshotRoot) await page.screenshot({path: `${options.screenshotRoot}/${screenshotPrefix}-generation-${width}.png`, fullPage: ui === page});
    await navigate('settings');
    const settings = await ui.locator('#panel-settings').evaluate(element => ({width: element.clientWidth, scroll: element.scrollWidth}));
    check(settings.scroll <= settings.width + 1, `settings overflowed at ${width}`);
    await navigate('channels');
    await ui.getByRole('button', {name: '编辑渠道', exact: true}).first().click();
    const dialog = await ui.locator('#channel-form').evaluate(form => {
      const footer = form.querySelector('.modal-footer').getBoundingClientRect();
      const box = form.getBoundingClientRect();
      return {width: form.clientWidth, scroll: form.scrollWidth, footerVisible: footer.top >= Math.max(0, box.top) && footer.bottom <= Math.min(innerHeight, box.bottom) + 1};
    });
    check(dialog.scroll <= dialog.width + 1 && dialog.footerVisible, `channel modal footer or width failed at ${width}`);
    if (options.screenshotRoot) await page.screenshot({path: `${options.screenshotRoot}/${screenshotPrefix}-editor-${width}.png`});
    await ui.locator('#channel-overlay [data-close]').first().click();
    viewports.push({width, columns: layout.columns, footerVisible: dialog.footerVisible});
  }
  await page.setViewportSize({width: 1440, height: 900});
  await navigate('channels');
  return {sharedTheme: true, viewports};
}
