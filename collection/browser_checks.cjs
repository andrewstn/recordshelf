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
    await page.locator('[data-page]').scrollIntoViewIfNeeded();
    const pageY = await page.evaluate(() => scrollY);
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
    assert.equal(await page.evaluate(() => scrollY), pageY);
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

async function verifyTabs(browser, width) {
    const url = process.env.PROFILE_URL;
    const context = await browser.newContext({viewport:{width, height:844}, isMobile:width < 500, hasTouch:width < 500});
    await context.addCookies([{name:process.env.COOKIE_NAME, value:process.env.TEST_SESSION, url:new URL(url).origin}]);
    const page = await context.newPage();
    page.setDefaultTimeout(5000);
    const documents = [], errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', r => { if (r.isNavigationRequest()) documents.push(r.url()); });
    await page.route('**/*', r => r.request().url().startsWith(new URL(url).origin + '/') ? r.continue() : r.abort());
    // A slow CDN must not block keyboard controls or catalog navigation.
    let releaseScript;
    const script = new Promise(resolve => { releaseScript = resolve; });
    await page.route('**/Sortable.min.js', async r => { await script; await r.abort(); });
    await page.goto(url + '?view=list', {waitUntil:'domcontentloaded'});
    await page.evaluate(() => document.fonts.ready);
    const collection = page.locator('[data-catalog-tab="collection"]');
    const wishlist = page.locator('[data-catalog-tab="wishlist"]');
    const search = page.locator('#collection-search');
    const top = () => wishlist.evaluate(el => el.getBoundingClientRect().top);
    await wishlist.evaluate(el => scrollBy(0, el.getBoundingClientRect().top - 12));
    let initial = await top();
    const stable = async () => assert(Math.abs(await top() - initial) < 1, 'Tab position changed at ' + width);
    const tab = async name => {
        await page.waitForSelector('[data-catalog-tab="' + name + '"][aria-current="page"]');
        assert.equal(await search.getAttribute('aria-label'), 'Search ' + name);
        assert.equal(new URL(page.url()).searchParams.get('tab') || 'collection', name);
        assert.equal(new URL(page.url()).hash, '');
        assert.equal(await page.getAttribute('#btn-list','aria-pressed'), 'true');
    };
    // Deliberately leave the first request pending and immediately switch back.
    let release;
    const held = new Promise(resolve => { release = resolve; });
    await page.route('**/*tab=wishlist*', async r => { await held; await r.abort(); }, {times:1});
    const pending = page.waitForRequest('**/*tab=wishlist*');
    await wishlist.click();
    await pending;
    releaseScript();
    await collection.click();
    release();
    assert.equal(await page.locator('#collection-view[aria-busy]').count(), 0);
    await tab('collection');
    await stable();

    await page.route('**/*tab=wishlist*', r => r.fulfill({status:503}), {times:1});
    await wishlist.click();
    await page.waitForSelector('#catalog-status:not(:empty)');
    assert.equal(await page.locator('.record-card').count(), 16);
    await tab('collection');
    await stable();
    await wishlist.press('Enter');
    await tab('wishlist');
    await page.getByText('Your wishlist is empty.').waitFor();
    assert(await wishlist.evaluate(el => document.activeElement === el));
    await stable();
    await page.goBack();
    await tab('collection');
    await stable();
    await page.goForward();
    await tab('wishlist');
    await stable();

    await collection.click();
    await tab('collection');
    // On mobile the search field sits above the tabs. Focus may reveal it.
    await search.focus();
    initial = await top();
    await search.fill('No matches & more');
    await search.press('Enter');
    await page.waitForSelector('[data-clear-search]');
    const filtered = page.url();
    await stable();
    await wishlist.click();
    await tab('wishlist');
    assert.equal(await search.inputValue(), '');
    await page.goBack();
    await tab('collection');
    assert.equal(page.url(), filtered);
    assert.equal(await search.inputValue(), 'No matches & more');
    await page.click('[data-clear-search]');
    await page.waitForSelector('.record-card.flex-row');
    assert(await search.evaluate(el => el === document.activeElement));
    await stable();
    assert.equal(documents.length, 1);

    // A failed history fetch must fall back to a full GET for the restored URL.
    await page.route('**/*q=No*', r => r.fulfill({status:503}), {times:1});
    await page.goBack();
    await page.waitForSelector('[data-clear-search]');
    assert.equal(page.url(), filtered);
    assert.equal(documents.length, 2);

    await page.goto(process.env.EMPTY_URL);
    await page.getByText('@empty’s collection is empty.').waitFor();
    await wishlist.click();
    await page.waitForSelector('.record-card');
    assert.equal(await page.locator('.record-card form').count(), 0);
    await collection.click();
    await page.getByText('@empty’s collection is empty.').waitFor();
    assert.equal(documents.length, 3);
    assert.deepEqual(errors, []);
    await context.close();
}

async function verifyReturnAndRemoval(browser) {
    const url = process.env.PROFILE_URL;
    const page = await browser.newPage({viewport:{width:390,height:844}, reducedMotion:'reduce'});
    page.setDefaultTimeout(5000);
    const login = value => page.context().addCookies([{name:process.env.COOKIE_NAME, value, url:new URL(url).origin}]);
    await login(process.env.TEST_SESSION);
    await page.route('**/*', r => r.request().url().startsWith(new URL(url).origin + '/') ? r.continue() : r.abort());
    const profile = url + '?tab=collection&q=Album&view=list';
    await page.goto(profile);
    await page.evaluate(() => document.fonts.ready);
    const title = page.locator('.card-text a').nth(14);
    await title.evaluate(el => el.scrollIntoView({block:'center'}));
    const y = await page.evaluate(() => scrollY);
    await title.press('Enter');
    await page.click('.release a[href*="/artist/"]');
    await page.click('.artist>.catalog-link');
    await page.click('.release>.catalog-link');
    await page.waitForURL(profile);
    await page.waitForSelector('.card-text a:focus');
    assert(await title.evaluate(el => el === document.activeElement));
    assert(Math.abs(await page.evaluate(() => scrollY) - y) < 2);

    await login(process.env.WISH_SESSION);
    await page.goto(process.env.WISH_URL + '?tab=wishlist&q=Album&view=list&page=2');
    let documents = 0;
    page.on('request', r => { if (r.isNavigationRequest()) documents++; });
    await page.click('[data-remove-wish] button');
    await page.waitForSelector('.card-cover:focus');
    assert.equal(documents, 0);
    assert.equal(await page.locator('.record-card.flex-row').count(), 16);
    assert.equal(new URL(page.url()).searchParams.get('page'), '1');
    assert.equal(await page.inputValue('#collection-search'), 'Album');
    assert.match(await page.innerText('#catalog-status'), /Removed .* from your wishlist/);

    // A failed refresh falls back to a GET without replaying the toggle.
    await page.route('**/wishes/?*', r => r.fulfill({status:503}), {times:1});
    await page.locator('[data-remove-wish] button').first().click();
    await page.waitForSelector('.responses');
    assert.equal(await page.locator('.record-card').count(), 15);
    await page.close();
}

async function verifyFallback(browser) {
    const page = await browser.newPage({javaScriptEnabled:false});
    await page.goto(process.env.EMPTY_URL + '?view=list');
    await page.click('[data-catalog-tab="wishlist"]');
    await page.waitForSelector('.record-card.flex-row');
    assert.match(page.url(), /#collection$/);
    await page.fill('#collection-search', 'missing');
    await page.press('#collection-search', 'Enter');
    await page.click('[data-clear-search]');
    await page.waitForSelector('.record-card.flex-row');
    await page.close();
}

(async () => {
    const browser = await chromium.launch({channel:'chrome'});
    try {
        await verify(browser);
        for (const width of [390, 1440]) await verifyTabs(browser, width);
        await verifyFallback(browser);
        await verifyReturnAndRemoval(browser);
    } finally { await browser.close(); }
})();
