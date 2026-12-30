// Loaded only in the packaged Android worker. The site already has its own
// trusted asset loader in the main frame, including for the Python runtime.
const androidAssets = new BroadcastChannel("fuwamado-android-assets");
const pendingAssets = new Map();
let requestId = 0;
androidAssets.onmessage = ({ data }) => {
  pendingAssets.get(data.id)?.(data);
};
const nativeFetch = self.fetch.bind(self);
self.fetch = (resource, options) => {
  const url = new URL(resource instanceof Request ? resource.url : resource, self.location.href);
  if (url.origin !== self.location.origin || url.protocol !== "https:") return nativeFetch(resource, options);
  return new Promise((resolve, reject) => {
    const id = ++requestId;
    const timer = setTimeout(() => {
      pendingAssets.delete(id);
      reject(new Error("Timed out reading " + url.pathname));
    }, 45000);
    pendingAssets.set(id, data => {
      clearTimeout(timer);
      pendingAssets.delete(id);
      if (data.error) return reject(new Error(data.error + ": " + url.pathname));
      const response = new Response(data.bytes, { headers: { "Content-Type": data.type } });
      Object.defineProperty(response, "url", { value: url.href });
      resolve(response);
    });
    androidAssets.postMessage({ id, path: url.pathname });
  });
};

async function androidModule(url) {
  const source = await (await fetch(url)).blob();
  const objectUrl = URL.createObjectURL(source);
  try {
    return await import(objectUrl);
  } finally {
    URL.revokeObjectURL(objectUrl);
  }
}

async function androidPyodide(url) {
  await androidModule(new URL("pyodide.asm.js", url));
  const module = await androidModule(url);
  return {
    async loadPyodide(options) {
      const runtime = await (module.loadPyodide || self.loadPyodide)(options);
      installAndroidLibrary(runtime.FS);
      return runtime;
    },
  };
}
