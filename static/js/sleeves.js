// Visual effects only. Django owns the data, Sortable owns shelf order.
const ShelfMotion = (() => {
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const dialog = document.getElementById('shelf-modal');
    const picked = dialog?.querySelector('.picked');
    const backdrop = dialog?.querySelector('#shelf-modal-backdrop');
    const liner = dialog?.querySelector('.liner');
    const vinyl = dialog?.querySelector('.vinyl');
    const moving = new Set();
    const ease = 'cubic-bezier(.18,.76,.23,1)';
    let origin, returning = false;
    const canMove = () => !reduced.matches && typeof Element.prototype.animate === 'function';

    function play(el, frames, duration, delay = 0) {
        if (!canMove()) return;
        const animation = el.animate(frames, { duration, delay, easing: ease, fill: 'backwards' });
        moving.add(animation);
        const done = () => moving.delete(animation);
        animation.finished.then(done, done);
        return animation;
    }
    function stop() {
        moving.forEach(animation => animation.cancel());
        moving.clear();
    }
    reduced.addEventListener('change', stop);
    window.addEventListener('resize', stop);
    function offset(from, to) {
        return 'translate(' + (from.x - to.x) + 'px,' + (from.y - to.y) +
            'px) scale(' + (from.width / to.width) + ')';
    }
    function inspect(button) {
        if (dialog.open) return;
        stop();
        origin = button;
        const start = origin.firstElementChild.getBoundingClientRect();
        dialog.showModal();
        dialog.scrollTop = 0;
        origin.classList.add('held');
        const end = picked.getBoundingClientRect();
        if (!canMove() || !start.width || !end.width) return;
        play(backdrop, [{opacity:0},{opacity:1}], 200);
        play(picked, [{transform:offset(start,end)},{transform:'none'}], 350);
        play(liner, [{opacity:0,transform:'translateY(9px)'},{opacity:1,transform:'none'}], 200,105);
        play(vinyl, [
            {opacity:0,transform:'translateX(0) rotate(-28deg)'},
            {opacity:1,offset:.4},
            {opacity:1,transform:'translateX(23%) rotate(0deg)'}
        ], 355,235);
    }
    function dismiss() {
        if (!dialog.open || returning) return;
        returning = true;
        function finish() {
            origin.classList.remove('held');
            dialog.close();
            if (origin.isConnected) origin.focus({preventScroll:true});
            else (document.querySelector('#collection-view .card-cover') || document.querySelector('#collection')).focus();
            returning = false;
        }
        const current = picked.getBoundingClientRect();
        const discStyle = getComputedStyle(vinyl);
        const disc = {opacity:discStyle.opacity,transform:discStyle.transform};
        const linerStyle = getComputedStyle(liner);
        const text = {opacity:linerStyle.opacity, transform:linerStyle.transform};
        const shade = getComputedStyle(backdrop).opacity;
        const target = origin.firstElementChild.getBoundingClientRect();
        stop();
        if (!canMove() || !target.width || target.bottom < 0 || target.top > innerHeight) {
            finish();
            return;
        }
        const box = picked.getBoundingClientRect();
        play(vinyl, [disc,{opacity:0,transform:'translateX(0)',offset:.45},
            {opacity:0,transform:'translateX(0)'}], 240);
        play(liner, [text,{opacity:0,offset:.65},{opacity:0}], 240);
        play(backdrop, [{opacity:shade},{opacity:0}], 240);
        const flight = play(picked, [
            {transform:offset(current,box)}, {transform:offset(target,box)}
        ], 240);
        flight.finished.then(finish, finish);
    }
    dialog?.addEventListener('cancel', event => {
        event.preventDefault();
        dismiss();
    });
    function layout(apply, button) {
        if (button.getAttribute('aria-pressed') === 'true') return;
        const art = [...document.querySelectorAll('#collection-view .card-img')];
        const old = art.map(el => el.getBoundingClientRect());
        stop();
        apply();
        for (const control of document.querySelectorAll('#btn-grid,#btn-list')) {
            control.setAttribute('aria-pressed', String(control === button));
        }
        if (!canMove()) return;
        const next = art.map(el => el.getBoundingClientRect());
        art.forEach((el, i) => {
            const a = old[i], b = next[i];
            if (a.width && b.width && Math.max(a.bottom,b.bottom)>0 && Math.min(a.y,b.y)<innerHeight) {
                if (Math.abs(a.y - b.y) < innerHeight * .6) {
                    play(el,[{transform:offset(a,b)}, {transform:'none'}],240);
                } else {
                    play(el,[{opacity:.25},{opacity:1}],160);
                }
            }
        });
    }
    return {inspect, dismiss, layout};
})();

// Preserve jacket geometry and avatar initials even if an external image fails.
function imageFallback(image) {
    if (!(image instanceof HTMLImageElement) || image.hasAttribute('data-share-src')) return;
    if (image.closest('[data-artist-photo]')) {
        image.closest('[data-artist-photo]').remove();
    } else if (image.closest('.avatar')) {
        image.remove();
    } else if (image.matches('.card-img,.jacket img,.release-art img,.catalog-entry img,[data-share-record-art] img,[data-share-current-image]')) {
        const paper = document.createElement('span');
        paper.className = 'paper card-img';
        paper.role = 'img';
        paper.setAttribute('aria-label', 'Artwork unavailable');
        image.replaceWith(paper);
    }
}
document.addEventListener('error', e => imageFallback(e.target), true);
for (const image of [...document.images]) {
    if (image.complete && !image.naturalWidth) imageFallback(image);
}

// Restore ordinary detail links on long browsing pages. Profile cards and
// the moving sleeves have their own record-aware restoration in catalog.js.
(() => {
    const list = document.querySelector('.browse, .artist-releases, .journal, .people, .identity .spin');
    if (!list) return;
    const key = list.matches('.artist-releases') ? 'release-return' : 'browse-return';
    const page = () => {
        const url = new URL(location.href);
        url.searchParams.delete('from');
        url.searchParams.delete('catalog');
        return url.pathname + url.search;
    };
    const matches = path => [...list.querySelectorAll('a[href*="?from="]')].filter(a => a.pathname === path);
    list.addEventListener('click', e => {
        const link = e.target.closest('a[href*="?from="]');
        if (!link || e.defaultPrevented || link.target || e.button !== 0 ||
            e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        const data = {page:page(), path:link.pathname, index:matches(link.pathname).indexOf(link),
            top:link.getBoundingClientRect().top};
        try { sessionStorage.setItem(key, JSON.stringify(data)); } catch {}
    });
    window.addEventListener('pageshow', e => {
        let data;
        try {
            data = JSON.parse(sessionStorage.getItem(key));
            if (data?.page !== page()) return;
            sessionStorage.removeItem(key);
        } catch { return; }
        if (e.persisted || performance.getEntriesByType('navigation')[0]?.type === 'back_forward') return;
        const link = matches(data.path)[data.index];
        if (link) {
            scrollBy(0, link.getBoundingClientRect().top - data.top);
            link.focus({preventScroll:true});
        }
    });
})();
