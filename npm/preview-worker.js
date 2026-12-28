// Each instance owns exactly one preview. Workers exchange unfiltered
// linear sums, never independently denoised or tone-mapped stripes.
import { initFromBytes, Scene, setAgxLut } from './index.js';

const node = typeof process !== 'undefined' && !!process.versions?.node;
const port = node
  ? (await import(/* webpackIgnore: true */ /* @vite-ignore */ 'node:worker_threads')).parentPort
  : globalThis;
let preview, film, collector, display, hasLut = false;

function receive(message) {
  try {
    switch (message.op) {
      case 'load':
        initFromBytes(message.module);
        port.postMessage({ op: 'loaded' });
        break;
      case 'start': {
        collector = message.collector;
        display = message.display;
        if (collector && (message.lut != null || hasLut)) {
          setAgxLut(message.lut ?? null);
          hasLut = message.lut != null;
        }
        const scene = new Scene();
        try {
          scene.eval(message.source);
          if (collector) {
            preview = scene.createPreview(message.options);
            if (!message.single) film = preview._beginBands(message.samples);
          } else {
            film = scene._createPreview(message.options, message.samples);
          }
        } finally {
          scene.free();
        }
        port.postMessage({ op: 'ready' });
        break;
      }
      case 'trace': {
        const { start, end } = message;
        if (!film) {
          // The one-worker path uses the ordinary serial advance.
          preview.advance(message.samples);
          port.postMessage({ op: 'stored', from: 0, rows: end - start });
          break;
        }
        const packet = film.trace(start, end, !collector);
        if (collector) port.postMessage({ op: 'stored', from: 0, rows: end - start });
        else port.postMessage({ op: 'packet', start, end, packet }, [packet.buffer]);
        break;
      }
      case 'accept': {
        const { start, end, packet, from } = message;
        film.accept(start, end, packet);
        port.postMessage({ op: 'stored', from, rows: end - start });
        break;
      }
      case 'release':
        film.free();
        film = preview = null;
        break;
      case 'finish': {
        if (film) preview._finishBands(film);
        const rgba = preview.rgba(display);
        preview.free();
        film = preview = null;
        port.postMessage({ op: 'done', rgba }, [rgba.buffer]);
        break;
      }
    }
  } catch (error) {
    port.postMessage({ op: 'failed', name: error.name, message: error.message, kind: error.kind });
  }
}

if (node) port.on('message', receive);
else port.onmessage = event => receive(event.data);
