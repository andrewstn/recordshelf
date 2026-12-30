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
            origin.focus({preventScroll:true});
            returning = false;
        }
        const current = picked.getBoundingClientRect();
        const discStyle = getComputedStyle(vinyl);
        const disc = {opacity:discStyle.opacity,transform:discStyle.transform};
        const linerStyle = getComputedStyle(liner);
        const text = {opacity:linerStyle.opacity, transform:linerStyle.transform};
        const shade = getComputedStyle(backdrop).opacity;
        const target = origin.getBoundingClientRect();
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
    function results(container) {
        play(container,[{opacity:.6,transform:'translateY(4px)'},{opacity:1,transform:'none'}],145);
    }
    return {inspect, dismiss, layout, results};
})();
