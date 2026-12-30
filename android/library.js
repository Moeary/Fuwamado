// A private Android filesystem for the editor. The ordinary website keeps its
// IndexedDB implementation. On the first launch we read the previous IDBFS once.
function installAndroidLibrary(fs) {
  const folder = "/data";
  const block = 96 * 1024;
  const channel = new BroadcastChannel("fuwamado-android-save");
  const pending = new Map();
  let saved = new Map(), revision = 0, loaded = false;

  channel.onmessage = ({data}) => {
    const message = JSON.parse(data);
    if (message.result) pending.get(message.id)?.(message);
  };

  function call(op, fields = {}) {
    return new Promise((resolve, reject) => {
      const id = crypto.randomUUID().replaceAll("-", "");
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error("Android library timeout: " + op));
      }, 30000);
      pending.set(id, message => {
        clearTimeout(timer);
        pending.delete(id);
        if (message.result === "ok") resolve(message);
        else reject(new Error("Android library could not " + op));
      });
      channel.postMessage(JSON.stringify({id, action: "library." + op, ...fields}));
    });
  }

  function stamp(path) {
    const info = fs.stat(path);
    return [info.ino, info.size, info.mtime.getTime()].join(":");
  }

  async function restoreFile(name, size, modified) {
    if (!name || name.includes("\\") || name.includes("\0") ||
        name.split("/").some(p => !p || p === "." || p === "..") ||
        !Number.isSafeInteger(size) || size < -1) throw new Error("Invalid library entry");
    const path = folder + "/" + name;
    if (size < 0) {
      fs.mkdirTree(path);
      return;
    }
    fs.mkdirTree(path.slice(0, path.lastIndexOf("/")));
    const output = fs.open(path, "w");
    try {
      for (let offset = 0; offset < size; offset += block) {
        const reply = await call("read", {revision, name, part: offset / block});
        const binary = atob(reply.data);
        if (binary.length !== Math.min(block, size - offset)) throw new Error("Incomplete library file");
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
        if (fs.write(output, bytes, 0, bytes.length) !== bytes.length) throw new Error("Short file write");
      }
    } finally {
      fs.close(output);
    }
    // The library compares the entry's exact modification time on startup.
    // Older native copies have no timestamp. Refresh those just once.
    if (modified) {
      fs.utime(path, modified, modified);
      saved.set(name, stamp(path));
    } else {
      saved.set(name, "old");
    }
  }

  async function populate(mount, legacy) {
    let after = 0;
    while (true) {
      const page = await call("list", after ? {after, revision} : {after});
      revision = page.revision;
      if (!revision) {
        await new Promise((resolve, reject) => legacy.syncfs(mount, true, error => error ? reject(error) : resolve()));
        break;
      }
      if (!page.files.length) break;
      if (page.after <= after) throw new Error("Invalid library cursor");
      for (const [name, size, modified] of page.files) {
        await restoreFile(name, size, modified);
        if (size < 0) saved.set(name, "dir");
      }
      after = page.after;
    }
    loaded = true;
  }

  async function writeFile({name, size, modified, snapshot, version}) {
    await call("put", {name, size, modified});
    if (size <= 0) return;
    const path = folder + "/" + name;
    const input = snapshot ? null : fs.open(path, "r");
    try {
      const buffer = snapshot || new Uint8Array(block);
      for (let n = 0; n < size; n += block) {
        const count = Math.min(block, size - n);
        if (input && fs.read(input, buffer, 0, count) !== count) throw new Error("Short file read");
        const end = input ? count : n + count;
        let binary = "";
        for (let start = end - count; start < end; start += 8192) {
          binary += String.fromCharCode(...buffer.subarray(start, Math.min(end, start + 8192)));
        }
        await call("write", {data: btoa(binary)});
      }
      if (input && stamp(path) !== version) throw new Error("Asset changed while saving");
    } finally {
      if (input) fs.close(input);
    }
  }

  async function save() {
    if (!loaded) throw new Error("Cannot overwrite an unread library");
    // Snapshot mutable files before yielding. Stream large vault assets in
    // blocks, aborting the whole transaction if an asset changes under us.
    const next = new Map(), changes = [];
    function visit(base) {
      for (const leaf of fs.readdir(folder + "/" + base)) {
        if (leaf === "." || leaf === "..") continue;
        const name = base + leaf, path = folder + "/" + name;
        const info = fs.lstat(path);
        const dir = fs.isDir(info.mode);
        if (!dir && !fs.isFile(info.mode)) throw new Error("Unsupported library entry");
        const version = dir ? "dir" : stamp(path);
        next.set(name, version);
        const mutable = name === "library.db" || name === "config.json";
        if (saved.get(name) !== version || mutable) {
          const snapshot = !dir && (mutable || info.size <= block) ? fs.readFile(path) : null;
          changes.push({name, size: dir ? -1 : info.size, modified: info.mtime.getTime(), snapshot, version});
        }
        if (dir) visit(name + "/");
      }
    }
    visit("");
    if (!changes.length && saved.size === next.size) return;
    try {
      await call("begin", {revision});
      for (const name of saved.keys()) {
        if (!next.has(name)) await call("remove", {name});
      }
      for (const file of changes) await writeFile(file);
      const result = await call("commit");
      revision = result.revision;
      saved = next;
    } catch (error) {
      await call("abort").catch(() => {});
      throw error;
    }
  }

  // Keep Emscripten's memory mount and syncfs callbacks. Change only the
  // persistence backend used by /data on this APK's Python worker.
  const legacy = fs.filesystems.IDBFS;
  fs.filesystems.IDBFS = {
    ...legacy,
    syncfs(mount, load, done) {
      if (mount.mountpoint !== folder) return legacy.syncfs(mount, load, done);
      (load ? populate(mount, legacy) : save()).then(() => done(null), done);
    },
  };
}
