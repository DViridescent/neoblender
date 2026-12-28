// Run with two local builds of npm/. Times exclude initialization, scene
// evaluation and validation. No network, browser or extra packages required.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const [base, candidate, ...flags] = process.argv.slice(2);
assert(base && candidate && resolve(base) !== resolve(candidate) &&
  flags.every(f => f === '--quick' || f === '--identical'),
  'node bench/wasm_preview_ab.mjs OLD_NPM NEW_NPM [--identical] [--quick]');
const quick = flags.includes('--quick');
const identical = flags.includes('--identical');
const lut = process.env.NB_AGX_LUT ? readFileSync(process.env.NB_AGX_LUT) : null;
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const kits = [];
for (const path of [base, candidate]) {
  const kit = await import(pathToFileURL(resolve(path, 'index.js')));
  assert(!kits.includes(kit), 'Pass two independent npm directories');
  await kit.init();
  const profile = kit.setAgxLut(lut);
  const bytes = readFileSync(resolve(path, 'pkg/neoblender_wasm_bg.wasm'));
  console.error(process.version, kits.length ? 'after' : 'before', profile, bytes.length, digest(bytes));
  kits.push(kit);
}
assert.equal(kits[0].agxProfile(), kits[1].agxProfile());
const inputs = [['zephyr', 20], ['amber', 20], ['relay', 30]].map(([scene, frame]) => ({
  scene, frame, src: readFileSync(new URL('../examples/optics/' + scene + '-motion.nb', import.meta.url), 'utf8'),
}));
const measured = { width: quick ? 192 : 800, height: quick ? 144 : 600 };
const history = new Map();
// Interleave at sample boundaries to reduce the effect of competing jobs
// and V8 tiering. Reverse the order at each sample and again on each round.
function pair({ scene, frame, src }, round, first) {
  const warm = round < 0;
  const size = warm ? { width: 176, height: 132 } : measured;
  const display = { look: 'agx', exposure: 0 };
  const models = [], views = [], elapsed = [0, 0];
  try {
    for (const kit of kits) {
      const model = new kit.Scene();
      models.push(model);
      model.eval(src);
      const view = model.createPreview({ ...size, frame, seed: 120, maxBounces: 5, denoise: 'guided' });
      views.push(view);
      view.setDenoise(false);
    }
    for (let sample = 0; sample < 12; ++sample) {
      for (let place = 0; place < 2; ++place) {
        const k = (first + sample + place) % 2;
        const start = performance.now();
        views[k].advance(1);
        elapsed[k] += performance.now() - start;
      }
    }
    const outputs = [];
    for (let place = 0; place < 2; ++place) {
      const k = (first + place) % 2;
      const view = views[k];
      assert.equal(view.samples, 12);
      const start = performance.now();
      view.setDenoise('guided');
      const result = view.rgba(display);
      const ms = performance.now() - start;
      outputs.push({ k, place, ms, result });
    }
    if (warm) return;
    for (const { k, place, ms, result } of outputs) {
      assert.equal(result.byteLength, size.width * size.height * 4);
      const guided = digest(result);
      views[k].setDenoise(false);
      const raw = digest(views[k].rgba(display));
      const key = identical ? scene : scene + '-' + k;
      const hashes = [raw, guided];
      if (history.has(key)) assert.deepEqual(hashes, history.get(key), 'Preview mismatch for ' + key);
      history.set(key, hashes);
      console.log([round, place, scene, frame, k ? 'after' : 'before', 12,
        elapsed[k].toFixed(4), ms.toFixed(4), guided, raw].join(','));
    }
  } finally {
    for (const view of views) view.free();
    for (const model of models) model.free();
  }
}

console.log('round,place,scene,frame,version,samples,trace_ms,display_ms,rgba_sha256,raw_sha256');
for (const input of inputs) pair(input, -1, 0);
for (let round = 0; round < (quick ? 2 : 4); ++round) {
  const shots = round % 2 ? inputs.slice().reverse() : inputs;
  for (const [i, shot] of shots.entries()) pair(shot, round, (round + i) % 2);
}
