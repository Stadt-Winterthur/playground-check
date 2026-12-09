/* Actual browser interaction; no database or server required. */
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
(async () => {
  const browser = await chromium.launch({executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined,
    headless: true, args: ['--no-sandbox']});
  try {
    const page = await browser.newPage();
    const root = path.resolve(__dirname, '../../src/playground_check/static/js');
    await page.route('http://127.0.0.1:8765/**', route => route.fulfill({contentType:'text/html', body:`
      <div class="app-form-error" data-ui-outcome="error" tabindex="-1"><p>Validation error</p><p class="app-error-guidance">Check values</p></div>
      <form action="/save" method="post" data-async-renovation><input name="fid" value="42"><input name="year" value="2027"><button type="submit">Save</button><p id="renovation-save-status" hidden>Saved</p></form>
      <dialog id="app-error-dialog" aria-labelledby="title"><h2 id="title">Error</h2><p id="app-error-message"></p><p id="app-error-guidance"></p><button data-error-close autofocus>Close</button></dialog>`}));
    await page.goto('http://127.0.0.1:8765/');
    for (const name of ['error-dialog.js','form-safety.js','device-renovation.js']) await page.addScriptTag({path:path.join(root,name)});
    const dialog = page.locator('#app-error-dialog');
    const message = page.locator('#app-error-message');
    const close = page.locator('[data-error-close]');
    const year = page.locator('[name=year]');
    const save = page.getByRole('button',{name:'Save'});
    assert.equal(await dialog.isVisible(), true);
    assert.equal(await message.textContent(), 'Validation error');
    assert.equal(await page.locator('.app-form-error').isVisible(), false);
    await close.click();
    assert.equal(await dialog.isVisible(), false);
    assert.equal(await page.locator('.app-form-error').isVisible(), false);
    await page.evaluate(() => document.dispatchEvent(new CustomEvent('htmx:sendError')));
    assert.equal(await dialog.isVisible(), true);
    await page.evaluate(() => document.dispatchEvent(new CustomEvent('htmx:timeout')));
    assert.match(await message.textContent(), /Verbindung/); // concurrent error cannot replace it
    await page.keyboard.press('Escape');
    assert.equal(await dialog.isVisible(), false);
    await year.fill('2028');
    let writes = 0;
    await page.route('http://127.0.0.1:8765/save', route => { writes++; return route.abort(); });
    await save.click();
    await dialog.waitFor({state:'visible'});
    assert.equal(await year.inputValue(), '2028');
    assert.equal(page.url(), 'http://127.0.0.1:8765/');
    assert.match(await page.locator('#app-error-guidance').textContent(), /unklar/);
    await close.click();
    await page.unroute('http://127.0.0.1:8765/save');
    await page.route('http://127.0.0.1:8765/save', route => { writes++; return route.fulfill({status:200,contentType:'text/html',body:'<div class="app-form-error" data-ui-outcome="error"><p>Invalid year</p></div>'}); });
    await save.click();
    await dialog.waitFor({state:'visible'});
    assert.equal(await message.textContent(), 'Invalid year');
    assert.equal(await year.inputValue(), '2028');
    await close.click();
    await page.unroute('http://127.0.0.1:8765/save');
    await page.route('http://127.0.0.1:8765/save', route => { writes++; return route.fulfill({status:502,contentType:'text/html',body:'<h1>Internal proxy details</h1>'}); });
    await save.click();
    await dialog.waitFor({state:'visible'});
    assert.doesNotMatch(await message.textContent(), /proxy details/);
    await close.click();
    await page.unroute('http://127.0.0.1:8765/save');
    await page.route('http://127.0.0.1:8765/save', route => { writes++; return route.fulfill({status:200,contentType:'text/html',headers:{'X-UI-Outcome':'error','X-UI-Original-Status':'403'},body:'<h1>Denied</h1>'}); });
    await save.click();
    await dialog.waitFor({state:'visible'});
    assert.match(await message.textContent(), /Keine Berechtigung/);
    assert.equal(await year.inputValue(), '2028');
    assert.equal(await page.locator('#renovation-save-status').isVisible(), false);
    await close.click();
    await page.unroute('http://127.0.0.1:8765/save');
    await page.route('http://127.0.0.1:8765/save', route => { writes++; return route.fulfill({contentType:'text/html',body:'<p data-renovation-saved>Saved</p>'}); });
    await save.click();
    await page.locator('#renovation-save-status').waitFor({state:'visible'});
    assert.equal(await dialog.isVisible(), false);
    assert.equal(writes, 5);
    assert.equal(page.url(), 'http://127.0.0.1:8765/');
    // HTMX must never nest a whole app layout inside an existing results list.
    const fragmentPage = await browser.newPage();
    await fragmentPage.route('http://127.0.0.1:8765/fragment-page', route => route.fulfill({
      contentType:'text/html', body:'<nav id="app-nav">Navigation</nav><main id="content"><button hx-get="/fragment-error" hx-target="#results">Load</button><div id="results">Previous results</div></main>'
    }));
    await fragmentPage.route('http://127.0.0.1:8765/fragment-error', route => route.fulfill({
      status:200, contentType:'text/html', headers:{'HX-Retarget':'#content','HX-Reselect':'#content','HX-Reswap':'outerHTML','X-UI-Original-Status':'403','X-UI-Outcome':'error'},
      body:'<!doctype html><html><body><nav id="app-nav">Navigation</nav><main id="content"><h1>Account pending</h1></main></body></html>'
    }));
    await fragmentPage.goto('http://127.0.0.1:8765/fragment-page');
    await fragmentPage.addScriptTag({path:path.join(root, '../vendor/htmx.min.js')});
    await fragmentPage.evaluate(() => window.htmx.process(document.body));
    await fragmentPage.getByRole('button',{name:'Load'}).click();
    await fragmentPage.getByRole('heading',{name:'Account pending'}).waitFor();
    assert.equal(await fragmentPage.locator('#app-nav').count(), 1);
    assert.equal(await fragmentPage.locator('#content').count(), 1);
    assert.equal(await fragmentPage.locator('#results').count(), 0);
    await fragmentPage.close();
    console.log('Central modal, network/proxy/validation failures, preserved values and success passed.');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
