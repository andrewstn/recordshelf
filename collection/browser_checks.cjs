// Launch through collection.browser_checks so all writes go to the Django test database.
const assert = require('node:assert/strict');
const {chromium} = require('playwright-core');

async function verify(browser) {
    const url = process.env.PROFILE_URL;
    const context = await browser.newContext({viewport:{width:390,height:844}, reducedMotion:'reduce'});
    await context.addCookies([{name:process.env.COOKIE_NAME, value:process.env.TEST_SESSION, url:new URL(url).origin}]);
    const page = await context.newPage();
    page.on("pageerror", error => console.error(error.message));
    page.setDefaultTimeout(5000);
    // Keyboard reordering and fallback links must work even without the drag library.
    await page.route('**/*', r => r.request().url().startsWith(new URL(url).origin + '/') ? r.continue() : r.abort());
    await page.goto(url);
    await page.click('#btn-list');
    await page.click('[data-page]');
    await page.waitForURL(/page=2/);
    const rows = page.locator('.record-card.flex-row');
    assert.equal(await rows.count(), 1);
    const cover = rows.locator('[data-inspect]');
    await cover.press('Space');
    await page.waitForSelector('dialog[open]');
    assert.equal(await page.innerText('#modal-title'), await cover.getAttribute('data-title'));
    await page.click('#ask-remove');
    assert(await page.isVisible('#modal-remove button:focus'));
    await page.keyboard.press('Escape');
    assert(await cover.evaluate(el => el === document.activeElement));
    await page.goBack();
    await page.waitForFunction(() => document.querySelectorAll('.record-card.flex-row').length === 16);
    await page.route('**/*q=broken*', r => r.fulfill({status:503}));
    await page.fill('#collection-search', 'broken');
    await page.waitForSelector('text=Couldn’t load records. Try again.');
    assert.equal(await rows.count(), 16);

    const ids = selector => page.locator(selector + ' > [data-id]').evaluateAll(nodes => nodes.map(n => n.dataset.id));
    const rail = '#shelf-container';
    const original = await ids(rail);
    await page.click('#arrange');
    const later = page.locator('[data-step="1"]').first();
    await page.route('**/update-shelf-order/', r => r.fulfill({status:503}), {times:1});
    await later.press('Enter');
    await page.waitForSelector('text=Couldn’t save shelf order. Try again.');
    assert.deepEqual(await ids(rail), original);
    await later.press('Enter');
    await page.waitForSelector('text=Shelf order saved.');
    const saved = await ids(rail);
    assert.deepEqual(saved, [original[1], original[0], original[2]]);
    await page.click('#share-shelf-toggle');
    assert.deepEqual(await ids('[data-share-grid]'), saved);
    await page.keyboard.press('Escape');
    assert(await page.isVisible('#share-shelf-toggle:focus'));
    await page.reload();
    assert.deepEqual(await ids(rail), saved);
}

(async () => {
    const browser = await chromium.launch({channel:'chrome'});
    try { await verify(browser); } finally { await browser.close(); }
})();
