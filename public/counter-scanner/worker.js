/* Counter Scanner worker: runs the image model and matches against reference
 * vectors, off the main thread so the camera preview never freezes.
 *
 * Served from this origin (CSP: worker-src 'self'); nothing is fetched from
 * elsewhere. Messages in:  { id, type: "init", base }
 *                          { id, type: "match", pixels: Uint8ClampedArray, limit }
 * Messages out: { id, ok: true, ... } or { id, error: "..." }
 */
"use strict";

var session = null;
var meta = null;
var references = null;
var inputName = "pixels";
var outputName = "embedding";

function reply(id, payload) {
  payload.id = id;
  self.postMessage(payload);
}

/* Reference photos added from the admin console (Machine Learning tab) are
 * stored on the server with their vectors. Merge them with the built-in ones.
 * This is best-effort: if the request fails or does not fit, the scanner
 * simply runs on the built-in references. */
async function addExtraReferences() {
  try {
    var response = await fetch(self.location.origin + "/api/inventory/scanner-references", {
      credentials: "same-origin",
      cache: "no-store",
    });
    if (!response.ok) return;

    var extra = await response.json();
    if (!extra || !extra.products || !extra.products.length) return;
    if (extra.dim !== meta.dim || typeof extra.vectors !== "string") return;

    var binary = atob(extra.vectors);
    if (binary.length !== extra.products.length * meta.dim * 4) return;

    var bytes = new Uint8Array(binary.length);
    for (var i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
    var added = new Float32Array(bytes.buffer);

    var merged = new Float32Array(references.length + added.length);
    merged.set(references, 0);
    merged.set(added, references.length);

    references = merged;
    meta.products = meta.products.concat(extra.products);
  } catch (error) {
    /* keep the built-in references */
  }
}

async function init(base) {
  importScripts(base + "/ort/ort.wasm.min.js");

  // One thread: multi-threading needs cross-origin isolation, which this
  // server does not enable.
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.wasmPaths = base + "/ort/";

  var responses = await Promise.all([
    fetch(base + "/references.json"),
    fetch(base + "/references.bin"),
    fetch(base + "/model.onnx"),
  ]);

  for (var i = 0; i < responses.length; i += 1) {
    if (!responses[i].ok) {
      throw new Error("Scanner file missing (" + responses[i].url + ")");
    }
  }

  meta = await responses[0].json();
  references = new Float32Array(await responses[1].arrayBuffer());

  if (references.length !== meta.products.length * meta.dim) {
    throw new Error("Reference vectors do not match their index.");
  }

  await addExtraReferences();

  var model = new Uint8Array(await responses[2].arrayBuffer());
  session = await ort.InferenceSession.create(model, {
    executionProviders: ["wasm"],
    graphOptimizationLevel: "all",
  });
  inputName = session.inputNames[0];
  outputName = session.outputNames[0];

  return {
    size: meta.size,
    padColour: meta.padColour,
    minScore: meta.minScore,
    products: Array.from(new Set(meta.products)),
  };
}

function toTensor(pixels) {
  var size = meta.size;
  var count = size * size;
  var data = new Float32Array(3 * count);

  for (var i = 0; i < count; i += 1) {
    for (var channel = 0; channel < 3; channel += 1) {
      data[channel * count + i] =
        (pixels[i * 4 + channel] / 255 - meta.mean[channel]) / meta.std[channel];
    }
  }

  return new ort.Tensor("float32", data, [1, 3, size, size]);
}

async function match(pixels, limit) {
  var output = await session.run({ [inputName]: toTensor(pixels) });
  var query = output[outputName].data;
  var dim = meta.dim;
  var best = new Map();

  for (var row = 0; row < meta.products.length; row += 1) {
    var score = 0;
    var offset = row * dim;

    for (var k = 0; k < dim; k += 1) {
      score += query[k] * references[offset + k];
    }

    var product = meta.products[row];
    if (!best.has(product) || best.get(product) < score) {
      best.set(product, score);
    }
  }

  return Array.from(best.entries())
    .map(function (entry) {
      return { productId: entry[0], score: entry[1] };
    })
    .sort(function (a, b) {
      return b.score - a.score;
    })
    .slice(0, limit);
}

self.onmessage = async function (event) {
  var message = event.data;

  try {
    if (message.type === "init") {
      reply(message.id, { ok: true, config: await init(message.base) });
    } else if (message.type === "match") {
      reply(message.id, {
        ok: true,
        matches: await match(message.pixels, message.limit || 8),
      });
    }
  } catch (error) {
    reply(message.id, {
      error: String((error && error.message) || error),
    });
  }
};
