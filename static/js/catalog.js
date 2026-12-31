// Both the rail and paginated catalog use server-rendered cover links.
(() => {
    const root = document.querySelector('#profile-page');
    const catalog = root.querySelector('#collection');
    const results = root.querySelector('#collection-view');
    const search = root.querySelector('#collection-search');
    const tabs = catalog.querySelectorAll('[data-catalog-tab]');
    const status = root.querySelector('#catalog-status');
    const dialog = root.querySelector('#shelf-modal');
    const field = selector => dialog.querySelector(selector);
    const owner = root.dataset.isOwner === 'true';
    const shelf = root.querySelector('#shelf-container');
    const share = root.querySelector('#share-shelf-toggle');
    let origin, loading, debounce, dragging = false, saving = false;
    const current = () => location.pathname + location.search;
    let displayed = current();
    function detailOrigin() {
        const url = new URL(location.href);
        url.searchParams.delete('from');
        url.searchParams.delete('catalog');
        return url.pathname + url.search;
    }
    const plainClick = e => !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey;

    function remember(cover, source = cover) {
        const rail = cover.matches('.sleeve');
        const cards = [...root.querySelectorAll(rail ? '.sleeve' : '.card-cover')];
        const card = cover.closest('.record-card') || cover;
        const data = {
            path: detailOrigin(), rail, index: cards.indexOf(cover),
            id: cover.closest('[data-record]').dataset.record,
            offset: cover.getBoundingClientRect().top,
            link: [...card.querySelectorAll('a')].indexOf(source),
        };
        try { sessionStorage.setItem('catalog-return', JSON.stringify(data)); } catch {}
    }
    function restore() {
        let data;
        try {
            data = JSON.parse(sessionStorage.getItem('catalog-return'));
            sessionStorage.removeItem('catalog-return');
        } catch { return; }
        if (data?.path !== detailOrigin() || !Number.isFinite(data.offset)) return;
        if (performance.getEntriesByType('navigation')[0]?.type === 'back_forward') return;
        const cards = [...root.querySelectorAll(data.rail ? '.sleeve' : '.card-cover')];
        const cover = cards.find(c => c.closest('[data-record]').dataset.record === data.id)
            || cards[Math.min(data.index, cards.length - 1)];
        if (!cover) {
            catalog.focus({preventScroll:true});
            return;
        }
        const source = cover.closest('.record-card')?.querySelectorAll('a')[data.link] || cover;
        document.fonts.ready.then(() => {
            if (!cover.isConnected || data.path !== detailOrigin()) return;
            scrollBy(0, cover.getBoundingClientRect().top - data.offset);
            source.focus({preventScroll:true});
        });
    }
    // A bfcache return keeps the original document and its native scroll position.
    window.addEventListener('pageshow', e => {
        if (e.persisted) {
            try { sessionStorage.removeItem('catalog-return'); } catch {}
        }
    });
    root.addEventListener('click', e => {
        const link = e.target.closest('a');
        if (!link || e.defaultPrevented || e.button !== 0 || !plainClick(e) || link.target) return;
        if (link.matches('#modal-edit, #modal-title, #modal-artist, #modal-details-link')) {
            remember(origin);
        } else if (!link.matches('[data-inspect]')) {
            const cover = link.closest('.record-card')?.querySelector('.card-cover');
            if (cover) remember(cover, link);
        }
    });
    function syncTab(url) {
        const tab = url.searchParams.get('tab') === 'wishlist' ? 'wishlist' : 'collection';
        for (const link of tabs) {
            if (link.dataset.catalogTab === tab) link.setAttribute('aria-current', 'page');
            else link.removeAttribute('aria-current');
        }
        search.form.elements.tab.value = tab;
        search.setAttribute('aria-label', 'Search ' + tab);
        search.placeholder = 'Search ' + tab + '…';
        search.value = url.searchParams.get('q') || '';
    }
    function applyLayout(url) {
        if (dialog.showModal && typeof ShelfMotion !== 'undefined') {
            for (const cover of root.querySelectorAll('[data-inspect]')) cover.setAttribute('aria-haspopup', 'dialog');
        }
        const list = url.searchParams.get('view') === 'list';
        search.form.elements.view.value = list ? 'list' : 'grid';
        results.className = list ? 'flex flex-col gap-4' : 'grid grid-cols-2 md:grid-cols-4 gap-6';
        for (const card of results.querySelectorAll('.record-card')) {
            card.classList.toggle('flex-row', list);
            card.classList.toggle('flex-col', !list);
        }
        for (const button of root.querySelectorAll('#layouts button')) {
            button.setAttribute('aria-pressed', String((button.id === 'btn-list') === list));
        }
        // A layout switch doesn't re-render the detail links supplied by Django.
        for (const link of root.querySelectorAll('a[href*="?from="]')) {
            const target = new URL(link.href);
            target.searchParams.set('from', detailOrigin());
            link.href = target;
        }
        for (const link of root.querySelectorAll('[data-inspect][href*="?next="]')) {
            const target = new URL(link.href);
            target.searchParams.set('next', current());
            link.href = target;
        }
        for (const link of catalog.querySelectorAll('[data-page],.catalog-tools a')) {
            const target = new URL(link.href);
            target.searchParams.set('view', list ? 'list' : 'grid');
            link.href = target;
        }
    }
    // Let a shorter result set shrink without pushing visible controls down the screen.
    function keepControlsInPlace() {
        const rect = catalog.querySelector('.catalog-tools').getBoundingClientRect();
        catalog.style.minHeight = rect.bottom > 0 && rect.top < innerHeight
            ? 'calc(100dvh - ' + Math.floor(rect.top) + 'px)' : '';
    }
    root.querySelector('#layouts').hidden = false;
    for (const button of root.querySelectorAll('#layouts button')) {
        button.addEventListener('click', () => ShelfMotion.layout(() => {
            const url = new URL(location.href);
            url.searchParams.set('view', button.id === 'btn-list' ? 'list' : 'grid');
            keepControlsInPlace();
            const inSync = current() === displayed;
            history.replaceState(history.state, '', url);
            if (inSync) displayed = current();
            applyLayout(url);
        }, button));
    }
    function cancelLoad() {
        clearTimeout(debounce);
        loading?.abort();
        loading = null;
        results.removeAttribute('aria-busy');
        status.textContent = '';
    }
    async function load(url, mode, removedCover) {
        cancelLoad();
        const controller = loading = new AbortController();
        results.setAttribute('aria-busy', 'true');
        if (mode !== 'back') url.hash = '';
        try {
            const response = await fetch(url, {signal:controller.signal, headers:{'X-Requested-With':'XMLHttpRequest'}});
            if (!response.ok) throw new Error();
            if (response.redirected) {
                // Removing the last wish on a page can clamp its page number.
                const destination = new URL(response.url);
                if (mode !== 'remove' || destination.origin !== location.origin ||
                    destination.pathname !== location.pathname || destination.searchParams.get('tab') !== 'wishlist') {
                    throw new Error();
                }
                url = destination;
            }
            const fragment = document.createElement('template');
            fragment.innerHTML = await response.text();
            if (controller.signal.aborted) return;
            if (!fragment.content.firstElementChild?.matches('.record-card, [data-catalog-empty]')) throw new Error();

            if (mode === 'remove') {
                url.searchParams.set('view', search.form.elements.view.value);
                history.replaceState(history.state, '', url);
            } else if (mode === 'back') {
                // The layout can change while a history request is in flight.
                url = new URL(location.href);
            } else {
                url.searchParams.set('view', search.form.elements.view.value);
                if (url.href !== location.href) {
                    history.replaceState({...history.state, catalogY:scrollY}, '');
                    history.pushState(null, '', url);
                }
            }
            const index = [...results.querySelectorAll('.card-cover')].indexOf(removedCover);
            const feedback = fragment.content.querySelector('[data-wish-feedback]');
            if (feedback) {
                status.textContent = feedback.textContent;
                feedback.remove();
            }
            keepControlsInPlace();
            results.replaceChildren(fragment.content);
            displayed = current();
            syncTab(url);
            applyLayout(url);
            if (mode === 'remove') {
                const covers = results.querySelectorAll('.card-cover');
                const next = covers[Math.min(index, covers.length - 1)] || catalog;
                next.focus({preventScroll:true});
                const rect = next.getBoundingClientRect();
                if (rect.bottom <= 0 || rect.top >= innerHeight) next.scrollIntoView({block:'nearest'});
            }
            if (mode === 'clear') search.focus({preventScroll:true});
            if (mode === 'page') {
                catalog.focus({preventScroll:true});
                if (catalog.getBoundingClientRect().top < 0) catalog.scrollIntoView();
            }
        } catch (error) {
            if (controller.signal.aborted) return;
            if (mode === 'remove') {
                remember(removedCover);
                return location.replace(current());
            }
            // History has already changed. Fall back to the full page for this entry.
            if (mode === 'back') return location.reload();
            status.textContent = 'Couldn’t load records. Try again.';
        } finally {
            if (loading === controller) {
                loading = null;
                results.removeAttribute('aria-busy');
            }
        }
    }
    for (const link of tabs) {
        link.addEventListener('click', e => {
            if (e.defaultPrevented || e.button !== 0 || !plainClick(e)) return;
            e.preventDefault();
            if (link.hasAttribute('aria-current') && displayed === current()) {
                // Also cancel an in-flight switch if the user immediately switches back.
                cancelLoad();
                syncTab(new URL(location.href));
                return;
            }
            load(new URL(link.href), 'tab');
        });
    }
    function filter() {
        const url = new URL(location.href);
        url.search = new URLSearchParams(new FormData(search.form));
        url.hash = '';
        load(url, 'filter');
    }
    search.addEventListener('input', () => {
        cancelLoad();
        debounce = setTimeout(filter, 300);
    });
    search.form.addEventListener('submit', e => { e.preventDefault(); filter(); });
    results.addEventListener('click', e => {
        const link = e.target.closest('[data-page]');
        if (!link || e.defaultPrevented || e.button !== 0 || !plainClick(e)) return;
        e.preventDefault();
        load(new URL(link.href), link.hasAttribute('data-clear-search') ? 'clear' : 'page');
    });
    window.addEventListener('popstate', event => {
        const url = new URL(location.href);
        if (current() === displayed) {
            cancelLoad();
            syncTab(url);
            return;
        }
        // Native scroll restoration runs before fetch completes. Leave room for
        // the previous position, even when the current page has just one record.
        if (event.state?.catalogY > scrollY) {
            const top = catalog.getBoundingClientRect().top + scrollY;
            catalog.style.minHeight = Math.max(0, event.state.catalogY + innerHeight - top) + 'px';
        }
        load(url, 'back');
    });
    applyLayout(new URL(location.href));
    restore();

    function confirmRemoval(show) {
        field('#owner-actions').hidden = show;
        field('#modal-remove').hidden = !show;
    }
    if (owner) {
        field('#ask-remove').onclick = () => {
            confirmRemoval(true);
            field('#modal-remove button').focus();
        };
        field('#modal-remove button').onclick = () => {
            confirmRemoval(false);
            field('#ask-remove').focus();
        };
    }
    function inspect(link) {
        origin = link;
        const data = link.dataset;
        field('.picked').replaceChildren(link.firstElementChild.cloneNode(true));
        field('#modal-title').textContent = data.title;
        const album = new URL(data.album, location.href);
        const artist = new URL(data.artistUrl, location.href);
        album.searchParams.set('from', detailOrigin());
        artist.searchParams.set('from', detailOrigin());
        field('#modal-title').href = field('#modal-details-link').href = album;
        field('#modal-artist').textContent = data.artist;
        field('#modal-artist').href = artist;
        field('#modal-variant').textContent = [data.variant, data.rating && '★ ' + data.rating + '/5'].filter(Boolean).join(' · ');
        field('[role=alert]').textContent = '';
        if (owner) {
            const shelved = data.shelved === 'true';
            const full = !shelved && !!root.dataset.full;
            field('#modal-shelf').action = data.shelf;
            field('#modal-shelf button').textContent = shelved ? 'Remove from shelf' : 'Add to shelf';
            field('#modal-shelf button').disabled = full;
            field('#modal-shelf button').classList.toggle('active', shelved);
            field('#modal-spin button').classList.toggle('active', data.spinning === 'true');
            field('#shelf-limit').hidden = !full;
            field('#modal-spin').action = data.spin;
            field('#modal-spin button').textContent = data.spinning === 'true' ? 'Stop spinning' : 'Set as currently spinning';
            const edit = new URL(link.href);
            edit.searchParams.set('next', current());
            field('#modal-edit').href = edit;
            field('#modal-remove').action = data.remove;
            field('#modal-remove strong').textContent = data.title;
            confirmRemoval(false);
        } else if (field('#modal-login')) {
            const login = new URL(data.login, location.href);
            login.searchParams.set('next', album.pathname + album.search);
            field('#modal-login').href = login;
        } else {
            field('#already-owned').hidden = !data.owned;
            field('#modal-add').hidden = !!data.owned;
            for (const input of dialog.querySelectorAll('[name=discogs_id]')) input.value = data.discogs;
            field('#modal-wishlist button').textContent = data.wanted ? 'Remove from wishlist' : 'Add to wishlist';
        }
        ShelfMotion.inspect(link);
    }
    root.addEventListener('click', e => {
        const link = e.target.closest('[data-inspect]');
        if (!link || !plainClick(e) || !dialog.showModal || typeof ShelfMotion === 'undefined') return;
        e.preventDefault();
        if (!dragging) {
            cancelLoad();
            inspect(link);
        }
    });
    root.addEventListener('keydown', e => {
        if (e.key === ' ' && e.target.matches('[data-inspect]')) {
            e.preventDefault();
            if (!e.repeat) e.target.click();
        }
    });
    for (const control of dialog.querySelectorAll('#shelf-modal-content > button, #shelf-modal-backdrop')) {
        control.addEventListener('click', () => ShelfMotion.dismiss());
    }
    root.addEventListener('submit', async e => {
        const form = e.target;
        const card = form.closest('.record-card');
        if (!dialog.contains(form) && !card) return;
        e.preventDefault();
        const alert = card ? status : field('[role=alert]');
        if (saving || dragging) {
            alert.textContent = 'Wait for the shelf order to save.';
            return;
        }
        const cover = card ? card.querySelector('.card-cover') : origin;
        const body = new FormData(form);
        body.set('next', current());
        if (root.hasAttribute('aria-busy')) return;
        root.setAttribute('aria-busy','true');
        try {
            // Never replay the POST if refreshing the result fails.
            const response = await fetch(form.action, {
                method:'POST', body, headers:{'X-Requested-With':'XMLHttpRequest'}, redirect:'manual',
            });
            if (response.type === 'opaqueredirect') {
                alert.textContent = 'Your session expired. Log in again to save.';
                return;
            }
            const result = await response.json();
            if (!response.ok || result.status !== 'success') {
                alert.textContent = result.message || 'Couldn’t save that change. Try again.';
                return;
            }
            if (form.hasAttribute('data-remove-wish')) {
                if (cover.isConnected && current() === displayed && !loading) {
                    await load(new URL(location.href), 'remove', cover);
                }
                return;
            }
            remember(cover);
            location.replace(current());
        } catch {
            alert.textContent = 'Couldn’t save that change. Try again.';
        } finally {
            root.removeAttribute('aria-busy');
        }
    });

    const arrange = root.querySelector('#arrange');
    if (!arrange) return;
    const feedback = root.querySelector('#order-status');
    const preview = root.querySelector('[data-share-grid]');
    const order = () => [...shelf.children].map(el => Number(el.dataset.id));
    let saved = order();
    function align(container) {
        const focused = document.activeElement;
        for (const id of saved) container.append(container.querySelector('[data-id="' + id + '"]'));
        if (container.contains(focused)) focused.focus({preventScroll:true});
    }
    function updateMoves() {
        for (const slot of shelf.children) {
            slot.querySelector('[data-step="-1"]').setAttribute('aria-disabled', !slot.previousElementSibling);
            slot.querySelector('[data-step="1"]').setAttribute('aria-disabled', !slot.nextElementSibling);
        }
    }
    // Send one snapshot at a time. Any additional moves collapse into the next snapshot.
    async function persist() {
        updateMoves();
        if (saving) return;
        saving = share.disabled = true;
        feedback.textContent = 'Saving…';
        try {
            while (String(order()) !== String(saved)) {
                const pending = order();
                const response = await fetch(shelf.dataset.updateUrl, {
                    method:'POST',
                    headers:{'Content-Type':'application/json', 'X-CSRFToken':field('[name=csrfmiddlewaretoken]').value},
                    body:JSON.stringify({order:pending}),
                });
                if (!response.ok || (await response.json()).status !== 'success') throw new Error();
                saved = pending;
                align(preview);
            }
            feedback.textContent = 'Shelf order saved.';
        } catch {
            align(shelf);
            updateMoves();
            feedback.textContent = 'Couldn’t save shelf order. Try again.';
        } finally {
            saving = false;
            share.disabled = dragging;
        }
    }
    arrange.hidden = false;
    arrange.onclick = () => {
        const active = arrange.getAttribute('aria-pressed') !== 'true';
        arrange.setAttribute('aria-pressed', active);
        arrange.textContent = active ? 'Done' : 'Arrange';
        for (const moves of shelf.querySelectorAll('.moves')) moves.hidden = !active;
        updateMoves();
    };
    shelf.addEventListener('click', e => {
        const button = e.target.closest('[data-step]');
        if (!button || button.getAttribute('aria-disabled') === 'true') return;
        const slot = button.closest('.shelf-slot');
        if (button.dataset.step === '-1') slot.after(slot.previousElementSibling);
        else slot.before(slot.nextElementSibling);
        persist();
    });
    function enableDrag() {
        const reduced = matchMedia('(prefers-reduced-motion: reduce)');
        const sorter = Sortable.create(shelf, {
            animation:reduced.matches ? 0 : 180, handle:'.sleeve', ghostClass:'opacity-0',
            fallbackOnBody:true, forceFallback:true, fallbackTolerance:6,
            delayOnTouchOnly:true, delay:170,
            onStart() {
                dragging = share.disabled = true;
                shelf.classList.add('sorting');
            },
            onEnd() {
                shelf.classList.remove('sorting');
                setTimeout(() => {
                    dragging = false;
                    share.disabled = saving;
                }, 0);
                persist();
            }
        });
        reduced.addEventListener('change', e => sorter.option('animation', e.matches ? 0 : 180));
    }
    // A slow drag library must not delay the catalog or keyboard controls.
    if (window.Sortable) enableDrag();
    else document.querySelector('#shelf-sortable')?.addEventListener('load', enableDrag, {once:true});
})();
