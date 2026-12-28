// Small interactions shared by every page. Each page works without the ones it doesn't use.
document.querySelectorAll('header a').forEach(a => { if (a.pathname === location.pathname) a.setAttribute('aria-current', 'page'); });

// Show or hide a password.
document.querySelectorAll('[data-show]').forEach(b => b.onclick = () => {
  const box = document.getElementById(b.dataset.show);
  box.type = box.type === 'password' ? 'text' : 'password';
  b.textContent = box.type === 'password' ? 'Show' : 'Hide';
});

// Type to filter a list or table.
document.querySelectorAll('[data-filter]').forEach(box => box.oninput = () => {
  const q = box.value.trim().toLowerCase();
  document.querySelectorAll(box.dataset.filter).forEach(el => el.hidden = !el.textContent.toLowerCase().includes(q)
    && ![...el.querySelectorAll('input')].some(i => i.value.toLowerCase().includes(q)));
});

// Step-by-step forms. Without JavaScript all the steps show on one page.
const form = document.querySelector('form[data-wizard]');
if (form) {
  const panes = [...form.querySelectorAll('[data-step]')];
  const dots = [...document.querySelectorAll('.steps li')];
  const next = form.querySelector('[data-next]'), back = form.querySelector('[data-back]'), done = form.querySelector('[type=submit]');
  let at = 0;
  const show = n => {
    at = n;
    panes.forEach((p, i) => p.hidden = i !== n);
    dots.forEach((d, i) => d.className = i === n ? 'on' : i < n ? 'done' : '');
    back.hidden = n === 0; next.hidden = n === panes.length - 1; done.hidden = n !== panes.length - 1;
  };
  const valid = () => [...panes[at].querySelectorAll('input')].every(i => i.reportValidity());
  next.onclick = () => { if (valid()) { show(at + 1); panes[at].querySelector('input')?.focus(); } };
  back.onclick = () => show(at - 1);
  form.addEventListener('keydown', e => {
    if (e.key === 'Enter' && e.target.tagName === 'INPUT' && !next.hidden) { e.preventDefault(); next.click(); }
  });
  show(0);
}
