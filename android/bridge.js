"use strict";

// The Activity keeps the editor alive on a top-level Back. Nested pages consume
// the gesture in Python, where export guards and the return path are known.
const navigation = new BroadcastChannel("fuwamado-android-navigation");
let nested = false;
navigation.onmessage = event => { nested = event.data === "nested"; };
window.fuwamadoBack = () => {
  if (!nested) return false;
  navigation.postMessage("back");
  return true;
};
window.addEventListener("pagehide", () => navigation.close(), { once: true });

// Older WebViews intercept the worker's first script, then bypass the Activity
// for its module imports and fetches. Serve only the worker's local dependencies.
const assets = new BroadcastChannel("fuwamado-android-assets");
assets.onmessage = async ({ data: { id, path } }) => {
  try {
    const url = new URL(path, location.origin);
    if (url.origin !== location.origin || !/^\/(pyodide\/|packages\/|app\.tar\.gz$)/.test(url.pathname)) {
      throw new Error("Unexpected worker asset");
    }
    const response = await fetch(url);
    if (!response.ok) throw new Error("Asset unavailable");
    const bytes = await response.arrayBuffer();
    assets.postMessage({ id, bytes, type: response.headers.get("Content-Type") });
  } catch (error) {
    assets.postMessage({ id, error: String(error) });
  }
};

// The Python worker and the main document share this local origin. Only the main
// frame receives a port. Queue an early library load until onPageFinished connects it.
const files = new BroadcastChannel("fuwamado-android-save");
let connected;
const documentsReady = new Promise(resolve => { connected = resolve; });
files.onmessage = async message => (await documentsReady).postMessage(message.data);
window.addEventListener("message", function receive(event) {
  if (event.data !== "fuwamado-documents" || event.ports.length !== 1) return;
  window.removeEventListener("message", receive);
  const port = event.ports[0];
  port.onmessage = message => files.postMessage(message.data);
  connected(port);
  window.addEventListener("pagehide", () => {
    files.close();
    port.close();
  }, { once: true });
});
