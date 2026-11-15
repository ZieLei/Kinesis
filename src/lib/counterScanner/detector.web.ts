import type {
  CounterDetection,
  CounterDetector,
  CounterFrame,
} from "./types";

/**
 * Web detector: an image model (ONNX, run by WebAssembly in a worker) turns the
 * framed item into a vector, which is compared with reference vectors of the
 * products. Everything is served from this origin, so it works offline on the
 * shop network. The files are built by ml/kinesis_ml/export.py.
 */

const BASE_PATH = "/counter-scanner";
const ALTERNATES = 4;

type ScannerConfig = {
  size: number;
  padColour: [number, number, number];
  /** Below this similarity the scanner reports no match. */
  minScore: number;
};

type Match = { productId: number; score: number };

type WorkerReply = {
  id: number;
  error?: string;
  config?: ScannerConfig;
  matches?: Match[];
};

export function createCounterDetector(): CounterDetector {
  let worker: Worker | null = null;
  let ready: Promise<ScannerConfig> | null = null;
  let nextId = 1;
  const pending = new Map<
    number,
    { resolve: (reply: WorkerReply) => void; reject: (error: Error) => void }
  >();

  function call(
    message: Record<string, unknown>,
    transfer: Transferable[] = [],
  ): Promise<WorkerReply> {
    const instance = worker;
    if (!instance) return Promise.reject(new Error("Scanner stopped."));

    const id = nextId++;

    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      instance.postMessage({ id, ...message }, transfer);
    });
  }

  function start(): Promise<ScannerConfig> {
    if (ready) return ready;

    const instance = new Worker(`${BASE_PATH}/worker.js`);
    worker = instance;

    instance.onmessage = (event: MessageEvent<WorkerReply>) => {
      const entry = pending.get(event.data.id);
      if (!entry) return;

      pending.delete(event.data.id);

      if (event.data.error) entry.reject(new Error(event.data.error));
      else entry.resolve(event.data);
    };

    instance.onerror = () => {
      for (const entry of pending.values()) {
        entry.reject(new Error("The scanner worker failed."));
      }
      pending.clear();
    };

    const loading = call({
      type: "init",
      base: `${window.location.origin}${BASE_PATH}`,
    }).then((reply) => {
      if (!reply.config) throw new Error("Scanner did not start.");
      return reply.config;
    });

    // A failed start must be retryable on the next scan.
    loading.catch(() => {
      if (ready === loading) {
        ready = null;
        instance.terminate();
        if (worker === instance) worker = null;
      }
    });

    ready = loading;
    return loading;
  }

  /** Crops the framed region, pads it to a square and returns its pixels. */
  function readPixels(frame: CounterFrame, config: ScannerConfig): Uint8ClampedArray {
    const region = frame.region ?? { x: 0, y: 0, width: 1, height: 1 };
    const sx = Math.max(0, Math.round(region.x * frame.width));
    const sy = Math.max(0, Math.round(region.y * frame.height));
    const sw = Math.max(1, Math.min(frame.width - sx, Math.round(region.width * frame.width)));
    const sh = Math.max(1, Math.min(frame.height - sy, Math.round(region.height * frame.height)));

    const { size, padColour } = config;
    const canvas = document.createElement("canvas");
    canvas.width = size;
    canvas.height = size;

    const context = canvas.getContext("2d", { willReadFrequently: true });
    if (!context) throw new Error("Canvas is not available.");

    context.fillStyle = `rgb(${padColour[0]}, ${padColour[1]}, ${padColour[2]})`;
    context.fillRect(0, 0, size, size);
    context.imageSmoothingEnabled = true;
    context.imageSmoothingQuality = "high";

    const scale = size / Math.max(sw, sh);
    const dw = sw * scale;
    const dh = sh * scale;

    context.drawImage(frame.source, sx, sy, sw, sh, (size - dw) / 2, (size - dh) / 2, dw, dh);

    return context.getImageData(0, 0, size, size).data;
  }

  return {
    async warmUp() {
      await start();
    },

    async detect(frame, context) {
      const config = await start();
      if (context.signal?.aborted) return [];

      // Read the pixels now: the live video moves on while the model runs.
      const pixels = readPixels(frame, config);

      const reply = await call(
        { type: "match", pixels, limit: 40 },
        [pixels.buffer],
      );

      if (context.signal?.aborted) return [];

      const stocked = new Set(context.inventory.map((product) => product.id));
      const matches = (reply.matches ?? []).filter((match) =>
        stocked.has(match.productId),
      );
      const best = matches[0];

      if (!best || best.score < config.minScore) return [];

      const detection: CounterDetection = {
        best: { productId: best.productId, confidence: best.score },
        alternates: matches.slice(1, 1 + ALTERNATES).map((match) => ({
          productId: match.productId,
          confidence: match.score,
        })),
      };

      return [detection];
    },

    dispose() {
      worker?.terminate();
      worker = null;
      ready = null;

      for (const entry of pending.values()) {
        entry.reject(new Error("Scanner stopped."));
      }
      pending.clear();
    },
  };
}
