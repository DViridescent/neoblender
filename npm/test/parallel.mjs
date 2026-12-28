// The parallel API owns its workers. It can be called before init() and
// must not pick up unrelated caller display settings or miss image rows.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { init, features, createPreviewPool, NeoBlenderError, renderPreviewParallel, Scene, setAgxLut } from '../index.js';

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');
const source = read('../../examples/02_studio_product_turntable.nb') + '\nlook("cinema")';
const width = 81, height = 57;
const film = { width, height, frame: 26.125, seed: 27, maxBounces: 4, samples: 3 };
for (const invalid of [
  { workers: 0 }, { workers: 2.1 }, { workers: 9 }, { samples: 0 }, { samples: 2 ** 32 },
  { width: 0 }, { height: Infinity }, { width: 2 ** 24 }, { module: {} }, { onProgress: true },
]) {
  await assert.rejects(renderPreviewParallel(source, { ...film, ...invalid }), e =>
    e instanceof TypeError || e instanceof RangeError);
}
const stopped = new AbortController();
stopped.abort();
await assert.rejects(renderPreviewParallel(source, { signal: stopped.signal }), { name: 'AbortError' });

const cold = await renderPreviewParallel(source, film).then(image => image, error => error);
await init();
if (!features().includes('pathtrace')) {
  assert.match(cold.message, /does not include path tracing/);
  console.log('Parallel feature gating passed');
  process.exit(0);
}
const module = await WebAssembly.compile(readFileSync(new URL('../pkg/neoblender_wasm_bg.wasm', import.meta.url)));
function serial(script, options) {
  const scene = new Scene();
  try {
    scene.eval(script);
    const view = scene.createPreview(options);
    try {
      view.advance(options.samples);
      return view.rgba(options);
    } finally { view.free(); }
  } finally { scene.free(); }
}
if (cold instanceof Error) throw cold;
assert.deepEqual(cold, serial(source, film));

const relay = read('../../examples/optics/relay-motion.nb');
const cases = [
  [source, { workers: 3, denoise: 'guided' }],
  [source, { workers: 2, denoise: true, look: 'agx', exposure: -1.5 }],
  [relay, { workers: 3, denoise: 'guided', frame: 46 }],
  [relay, { workers: 1, frame: 0, denoise: false }],
  ['env("solid",strength=.3)', { workers: 4, width: 13, height: 2, samples: 9 }],
];
for (const [script, settings] of cases) {
  const opts = { ...film, ...settings, module };
  let done = -1;
  const result = await renderPreviewParallel(script, {
    ...opts,
    onProgress(rows, total) {
      assert.equal(total, opts.height);
      assert(rows > done && rows <= total);
      done = rows;
    },
  });
  assert.equal(done, opts.height);
  assert.deepEqual(result, serial(script, opts));
}

const small = { width: 12, height: 9, module };
await assert.rejects(renderPreviewParallel('this_is_not_a_command()', small),
  error => error instanceof NeoBlenderError && error.kind === 'eval');
await assert.rejects(renderPreviewParallel(source, { ...small, frame: NaN }), /frame/);
await assert.rejects(renderPreviewParallel(source, { ...small, denoise: 1 }), /denoise/);
await assert.rejects(renderPreviewParallel(source, { ...small, agxLut: 'invalid' }));
await assert.rejects(renderPreviewParallel(source, { ...small, look: 'invalid' }));
const controller = new AbortController();
let delivered = 0;
await assert.rejects(renderPreviewParallel(source, {
  ...small, signal: controller.signal,
  onProgress(rows) { if (rows > 0) { ++delivered; controller.abort(); } },
}), { name: 'AbortError' });
assert.equal(delivered, 1);
const reason = new Error('display was removed');
await assert.rejects(renderPreviewParallel(source, {
  ...small, onProgress() { throw reason; },
}), e => e === reason);
assert.deepEqual(await renderPreviewParallel(source, small), serial(source, { ...small, samples: 1 }));
console.log('Parallel preview, progress, cancellation and worker failure checks passed');

const pool = await createPreviewPool({ workers: 3, module });
try {
  const first = pool.render(source, { ...film, denoise: 'guided' });
  await assert.rejects(pool.render(source), /busy/);
  assert.deepEqual(await first, serial(source, { ...film, denoise: 'guided' }));
  for (const [script, settings] of cases.slice(0, 4).reverse()) {
    const opts = { ...film, ...settings };
    assert.deepEqual(await pool.render(script, opts), serial(script, opts));
  }
  // The collector must reset a per-job cube on a subsequent ungraded
  // render. The calling session must also retain its own independent LUT.
  const grade = { ...film, look: 'agx', workers: 2 };
  const plain = serial(source, grade);
  const green = 'LUT_3D_SIZE 2\n' + '0 1 0\n'.repeat(8);
  try {
    setAgxLut(green);
    const expected = serial(source, grade);
    assert.notDeepEqual(expected, plain);
    const lut = new TextEncoder().encode(green);
    assert.deepEqual(await pool.render(source, { ...grade, agxLut: lut }), expected);
    assert.equal(lut.length, green.length);
    assert.deepEqual(await pool.render(source, { ...grade, workers: 1 }), plain);
    assert.deepEqual(serial(source, grade), expected);
  } finally {
    setAgxLut(null);
  }
  const passive = new AbortController();
  passive.abort();
  await assert.rejects(pool.render(source, { signal: passive.signal }), { name: 'AbortError' });
  await assert.rejects(pool.render(source, { workers: 4 }), /workers/);
  await assert.rejects(pool.render(source, { module }), /module/);
  const stop = new AbortController();
  await assert.rejects(pool.render(source, {
    ...film, signal: stop.signal, onProgress(n) { if (n) stop.abort(); },
  }), { name: 'AbortError' });
  await assert.rejects(pool.render(source, film), /closed/);
} finally {
  await pool.close();
}
await pool.close();
const closing = await createPreviewPool({ module, workers: 2 });
const interrupted = closing.render(relay, film);
const rejection = assert.rejects(interrupted, /closed/);
await closing.close();
await rejection;
console.log('Worker pool reuse, in-flight abort and teardown checks passed');
