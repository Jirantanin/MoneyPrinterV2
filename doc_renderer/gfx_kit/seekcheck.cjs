// Seek-determinism check: is every frame of a page a pure function of t? Run it on each world before recording.
// Seeks ONE page load out of order through the given times and screenshots each, then shoots each time again on a
// fresh load, and writes both sets as PNGs. Diff them with seekdiff.py; any frame that differs beyond grain leaks
// state across seeks, so a recording (one long sequential seek) can differ from the stills that were reviewed.
//   node doc_renderer/gfx_kit/seekcheck.cjs <page.html> <name> <t,t,...> [--out <dir>] [--size 1920x1080]
//   python doc_renderer/gfx_kit/seekdiff.py <dir>
// Pick times that jump backwards across shots (late, early, middle, early again) and include every seam and iris.
// Causes found so far (megalodon 2026-11-25): a canvas cleared and left empty in a frame still shows its old pixels
// in Chrome (hide every canvas that has nothing drawn this frame); an element appended outside its shot's groups stays
// on after the seek leaves the shot (put it in the groups the shot toggles). Waiting animation frames after the seek
// did not change the result.
// Same page contract as record.cjs / peek.cjs: loads with ?g=<name>, exposes window.__ready and window.__seek(t).
const fs = require('fs');
const path = require('path');

const arg = (k, d) => { const i = process.argv.indexOf(k); return i > 0 ? process.argv[i + 1] : d; };

async function main() {
  const [page_, name, times] = process.argv.slice(2);
  if (!page_ || !name || !times) throw new Error('usage: seekcheck.cjs <page.html> <name> <t,t,...> [--out <dir>] [--size WxH]');
  const seq = times.split(',').map(s => Number(s.trim()));
  if (seq.some(t => !Number.isFinite(t))) throw new Error(`times must be comma-separated seconds (got "${times}")`);
  const [width, height] = arg('--size', '1920x1080').split('x').map(Number);
  const out = path.resolve(arg('--out', path.join(path.dirname(page_), '_seekcheck', name)));
  fs.mkdirSync(out, { recursive: true });
  for (const f of fs.readdirSync(out)) if (/^(seq|fresh)_.*\.png$/.test(f)) fs.unlinkSync(path.join(out, f));
  const url = 'file:///' + path.resolve(page_).split(path.sep).join('/') + '?g=' + name;
  const { launch } = require('./chrome.cjs');
  const { browser, cleanup } = await launch();
  let errors = 0;
  const open = async () => {
    const p = await browser.newPage();
    await p.setViewport({ width, height });
    p.on('pageerror', e => { errors++; console.error('pageerror', e.message); });
    await p.goto(url, { waitUntil: 'networkidle0' });
    await p.evaluate(() => window.__ready);
    return p;
  };
  try {
    const page = await open();
    for (let i = 0; i < seq.length; i++) {
      await page.evaluate(v => window.__seek(v), seq[i]);
      await page.screenshot({ path: path.join(out, `seq_${String(i).padStart(2, '0')}_${seq[i]}.png`) });
    }
    await page.close();
    for (const t of [...new Set(seq)]) {
      const p = await open();
      await p.evaluate(v => window.__seek(v), t);
      await p.screenshot({ path: path.join(out, `fresh_${t}.png`) });
      await p.close();
    }
  } finally {
    await browser.close();
    cleanup();
  }
  console.log(`${seq.length} sequential + ${new Set(seq).size} fresh frames -> ${out}`);
  if (errors) process.exit(1);
}

if (require.main === module) main().catch(e => { console.error(e.message || e); process.exit(1); });
