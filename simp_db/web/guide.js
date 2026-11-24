'use strict';
/* Подсветка текущего раздела в оглавлении руководства. Работает и без этого файла. */
(() => {
  const links = [...document.querySelectorAll('.toc a')];
  const sections = links.map(a => document.querySelector(a.getAttribute('href'))).filter(Boolean);
  if (!('IntersectionObserver' in window) || !sections.length) return;
  const mark = id => links.forEach(a => a.classList.toggle('on', a.getAttribute('href') === '#' + id));
  const seen = new Map();
  const observer = new IntersectionObserver(entries => {
    entries.forEach(e => seen.set(e.target.id, e.isIntersecting ? e.boundingClientRect.top : null));
    const visible = [...seen.entries()].filter(([, top]) => top !== null).sort((a, b) => a[1] - b[1]);
    if (visible.length) mark(visible[0][0]);
  }, {rootMargin: '0px 0px -60% 0px'});
  sections.forEach(s => observer.observe(s));
})();
