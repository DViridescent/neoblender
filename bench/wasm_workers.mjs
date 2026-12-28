// Node >=18. Build npm/scripts/build-wasm.sh first. Each row is a cold
// worker group with a compiled module. Worker script loading, tracing,
// filtering and shutdown are timed. Pass a single count as the sixth
// argument in a fresh process for that invocation's peak RSS in KiB.
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import assert from 'node:assert/strict';
import { renderPreviewParallel } from '../npm/index.js';

const scenes = { zephyr: 20, amber: 20, relay: 30 };
const [selected = 'all', rounds = '3', size = '800', count = '12', offset = '0', only] = process.argv.slice(2);
assert(selected === 'all' || Object.hasOwn(scenes, selected));
if (only) assert(selected !== 'all' && rounds === '1' && ['1','2','4'].includes(only));
const width = Number(size), height = Math.round(width * 0.75), samples = Number(count);
const profile = new URL('../npm/pkg/neoblender_wasm_bg.wasm', import.meta.url);
const bytes = readFileSync(profile);
const module = await WebAssembly.compile(bytes);
const sha = data => createHash('sha256').update(data).digest('hex');
console.error(process.version, bytes.length, sha(bytes));
console.log('scene,frame,width,height,spp,round,place,workers,prepare_ms,trace_ms,finish_ms,total_ms,rgba_sha256');
for (const [scene, frame] of Object.entries(scenes)) {
  if (selected !== 'all' && selected !== scene) continue;
  const source = readFileSync(new URL('../examples/optics/' + scene + '-motion.nb', import.meta.url), 'utf8');
  const opts = { width, height, samples, module, frame, look: 'agx', exposure: 0,
    maxBounces: 5, seed: 120, denoise: 'guided' };
  let reference;
  for (let r = 0; r < Number(rounds); ++r) {
    const round = Number(offset) + r;
    const order = only ? [Number(only)] : [[1, 2, 4], [4, 1, 2], [2, 4, 1], [4, 2, 1], [2, 1, 4], [1, 4, 2]][round % 6];
    for (const [place, workers] of order.entries()) {
      let setup, last;
      const start = performance.now();
      const rgba = await renderPreviewParallel(source, {
        ...opts, workers,
        onProgress(n, h) {
          if (!n) setup = performance.now();
          if (n === h) last = performance.now();
        },
      });
      const end = performance.now();
      assert(setup >= start && last >= setup && end >= last);
      assert.equal(rgba.byteLength, width * height * 4);
      const hash = sha(rgba);
      reference ??= hash;
      assert.equal(hash, reference, scene + ' frame differs');
      const timings = [setup - start, last - setup, end - last, end - start].map(x => x.toFixed(3));
      if (only) console.error('maxRSS_KiB', process.resourceUsage().maxRSS);
      console.log([scene, frame, width, height, samples, round, place, workers, ...timings, hash].join(','));
    }
  }
}
