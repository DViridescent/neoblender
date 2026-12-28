// Optional full-scene worker previews, without shared linear memory.
// The main thread schedules work and forwards transferable buffers. It
// never builds a scene, traces rays, copies film data or runs the filter.
import { NeoBlenderError } from './index.js';

const node = typeof process !== 'undefined' && !!process.versions?.node;

async function compile(signal) {
  const url = new URL('./pkg/neoblender_wasm_bg.wasm', import.meta.url);
  if (node) {
    const fs = await import(/* webpackIgnore: true */ /* @vite-ignore */ 'node:fs/promises');
    return WebAssembly.compile(await fs.readFile(url, { signal }));
  }
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error('Cannot load NeoBlender WASM (HTTP ' + response.status + ')');
  if (WebAssembly.compileStreaming && response.headers.get('content-type') === 'application/wasm') {
    return WebAssembly.compileStreaming(response);
  }
  return WebAssembly.compile(await response.arrayBuffer());
}

function failure({ name, message, kind }) {
  if (name === 'TypeError') return new TypeError(message);
  if (name === 'RangeError') return new RangeError(message);
  if (name === 'NeoBlenderError') return new NeoBlenderError(message, kind);
  return new Error(message || 'Preview worker failed');
}

// One in-flight request per pool. Abort or failure closes the whole pool
// so no late packet can ever be mistaken for part of a later image.
export async function create({ workers, module, signal }) {
  signal?.throwIfAborted();
  const compiled = module ?? await compile(signal);
  const NodeWorker = node
    ? (await import(/* webpackIgnore: true */ /* @vite-ignore */ 'node:worker_threads')).Worker
    : null;
  signal?.throwIfAborted();

  const pool = [];
  let closing, current;
  function close(error = new Error('Preview pool has been closed')) {
    if (!closing) {
      const job = current;
      current = null;
      closing = Promise.all(pool.map(worker => worker.terminate())).then(() => {});
      job?.reject(error);
    }
    return closing;
  }
  function receive(i, data) {
    if (closing) return;
    try {
      if (data.op === 'failed') close(failure(data));
      else current?.receive(i, data);
    } catch (error) {
      close(error);
    }
  }
  async function request(signal, begin) {
    if (closing) throw new Error('Preview pool has been closed');
    if (current) throw new Error('Preview pool is busy');
    signal?.throwIfAborted();
    const stop = () => close(signal.reason);
    signal?.addEventListener('abort', stop, { once: true });
    try {
      return await new Promise((resolve, reject) => {
        current = { reject };
        begin(resolve);
      });
    } catch (error) {
      await close(error);
      throw error;
    } finally {
      current = null;
      signal?.removeEventListener('abort', stop);
    }
  }

  await request(signal, resolve => {
    let loaded = 0;
    current.receive = (_, data) => {
      if (data.op === 'loaded' && ++loaded === workers) resolve();
    };
    for (let i = 0; i < workers; ++i) {
      // Keep the browser constructor statically discoverable by bundlers.
      const worker = node
        ? new NodeWorker(new URL('./preview-worker.js', import.meta.url), { execArgv: [] })
        : new Worker(new URL('./preview-worker.js', import.meta.url), { type: 'module' });
      pool.push(worker);
      if (node) {
        worker.on('message', data => receive(i, data));
        worker.on('error', close);
        worker.on('messageerror', close);
        worker.on('exit', code => close(new Error('Preview worker exited early (' + code + ')')));
      } else {
        worker.onmessage = event => receive(i, event.data);
        worker.onerror = event => close(event.error || new Error(event.message || 'Preview worker failed'));
        worker.onmessageerror = () => close(new Error('Could not decode preview worker response'));
      }
      worker.postMessage({ op: 'load', module: compiled });
    }
  });

  function render(source, settings) {
    const { workers: active, samples, signal, onProgress, agxLut, look, exposure, ...options } = settings;
    const { width, height } = options;
    const count = Math.min(height, active);
    return request(signal, resolve => {
      let ready = 0, next = 0, completed = 0;
      // Small bands balance expensive foreground rows against empty sky.
      // At most two replies per worker can wait behind the collector's
      // current task. Aim for under 1 MiB per transfer with ten floats/pixel.
      const maxRows = Math.max(1, Math.floor(24576 / width));
      const pending = new Uint8Array(count);
      const busy = new Set();
      function dispatch(i) {
        if (closing || next === height || busy.has(i) || pending[i] >= 2) return;
        const start = next;
        const length = count === 1 ? height : Math.min(maxRows, Math.ceil((height - next) / (3 * count)));
        next += length;
        busy.add(i);
        pool[i].postMessage({ op: 'trace', start, end: next, samples });
      }
      current.receive = (i, data) => {
        switch (data.op) {
          case 'ready':
            if (++ready === count) {
              onProgress?.(0, height);
              for (let k = 0; k < count; ++k) dispatch(k);
            }
            break;
          case 'packet':
            busy.delete(i);
            ++pending[i];
            pool[0].postMessage({ ...data, op: 'accept', from: i }, [data.packet.buffer]);
            dispatch(i);
            break;
          case 'stored':
            if (data.from === 0) busy.delete(0);
            else --pending[data.from];
            completed += data.rows;
            onProgress?.(completed, height);
            if (closing) return;
            if (completed === height) {
              for (let k = 1; k < count; ++k) pool[k].postMessage({ op: 'release' });
              pool[0].postMessage({ op: 'finish' });
            } else dispatch(data.from);
            break;
          case 'done':
            resolve(data.rgba);
            break;
        }
      };
      for (let i = 0; i < count; ++i) {
        pool[i].postMessage({
          op: 'start', collector: i === 0, single: count === 1, source, samples, options,
          display: { look, exposure }, lut: i === 0 ? agxLut : null,
        });
      }
    });
  }
  return { render, close: () => close() };
}
