// SPDX-License-Identifier: MIT
// The srcdoc frames contain the renderer's HTML. The parent CSP forbids network access.
'use strict';
window.addEventListener('load', () => {
  const samples = [];
  for (const frame of document.querySelectorAll('iframe')) {
    const doc = frame.contentDocument, root = doc.documentElement;
    doc.querySelectorAll('details').forEach(d => { d.open = true; });
    for (const width of [320, 375, 1024]) {
      frame.style.width = width + 'px';
      const client = root.clientWidth;
      const sample = {
        page: frame.title, width, client, scroll: root.scrollWidth,
        visibleHeading: (doc.querySelector('h1')?.getBoundingClientRect().width || 0) > 0,
        offscreenFacts: [...doc.querySelectorAll('.facts dt, .facts dd')].some(el => {
          const box = el.getBoundingClientRect();
          return box.left < 0 || box.right > client + 1;
        }),
      };
      if (frame.title === 'plugins') {
        // Review the declared domains as visible text, without hover or title attributes.
        sample.visibleDomains = [...doc.querySelectorAll('.facts .chip-domain')]
          .filter(el => el.getClientRects().length).map(el => el.innerText);
      }
      if (frame.title === 'list') {
        const grid = [...doc.querySelectorAll('.grid')].find(g => g.children.length > 1);
        sample.sameRow = grid ? grid.children[0].offsetTop === grid.children[1].offsetTop : null;
      }
      if (frame.title === 'wide' && width === 320) {
        sample.scrollableBlocks = [...doc.querySelectorAll('pre.code, .table-wrap')].map(el => {
          el.scrollLeft = 16;
          return el.scrollLeft > 0 && root.scrollLeft === 0 && getComputedStyle(el).overflowX === 'auto';
        });
      }
      samples.push(sample);
    }
  }
  document.getElementById('measurements').textContent = JSON.stringify(samples);
});
