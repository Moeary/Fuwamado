// What flet-anim's Live2D bridge needs from its surroundings, in a browser:
// OpenGL on WebGL 2, and Cubism Core on the official Web Core the user supplied.
//
// The bridge is WebAssembly in Pyodide's memory and calls C function pointers;
// `addFunction` makes them from the functions below, so no call of a frame goes
// through Python. The Web Core has a memory of its own: the arrays of a model are
// mirrored where the C API promises them, and exchanged when the model updates.
// Evaluates to a function of Pyodide's Emscripten module. Used by live2d.py.
(function (module) {
"use strict";

const u8 = () => module.HEAPU8, i32 = () => module.HEAP32, f32 = () => module.HEAPF32;
const decoder = new TextDecoder(), encoder = new TextEncoder();

function text(address, length = -1) {
    const heap = u8();
    if (length < 0) for (length = 0; heap[address + length]; length++);
    return decoder.decode(heap.slice(address, address + length));
}

function putText(value, size, lengthAddress, address) {
    if (size <= 0) return;
    const bytes = encoder.encode(value).subarray(0, size - 1);
    u8().set(bytes, address);
    u8()[address + bytes.length] = 0;
    if (lengthAddress) i32()[lengthAddress >> 2] = bytes.length;
}

// ── OpenGL ──────────────────────────────────────────────────────────────────

let gl = null;
let objects = new Map(), names = new Map(), next = 1; // GL has numbers where WebGL has objects
let locations = new Map(); // of uniforms
let clients = []; // attributes that point into memory, which WebGL does not know
let streams = [], indexStream = null;
let fixed = new Map(); // address of an array that never changes → its buffer
let highest = new Map(); // address of such indices → the largest one

const object = name => objects.get(name) ?? null;

function keep(item) {
    if (!item) return 0;
    let name = names.get(item);
    if (name === undefined) {
        name = next++;
        names.set(item, name);
        objects.set(name, item);
    }
    return name;
}

function drop(name) {
    const item = objects.get(name);
    if (item) names.delete(item);
    objects.delete(name);
    return item ?? null;
}

const make = method => (count, address) => {
    for (let i = 0; i < count; i++) i32()[(address >> 2) + i] = keep(gl[method]());
};
const remove = method => (count, address) => {
    for (let i = 0; i < count; i++) {
        const item = drop(i32()[(address >> 2) + i]);
        if (item) gl[method](item);
    }
};

function put(address, value) {
    if (value !== null && typeof value === "object" && value.length === undefined) value = keep(value);
    if (value === null || value === undefined) value = 0;
    if (typeof value === "object") i32().set(value, address >> 2);
    else i32()[address >> 2] = Number(value);
}

function buffer(target, address, bytes, stream) {
    if (fixed.has(address)) {
        let known = fixed.get(address);
        if (known) {
            gl.bindBuffer(target, known);
            return;
        }
        fixed.set(address, known = gl.createBuffer());
        gl.bindBuffer(target, known);
        gl.bufferData(target, u8(), gl.STATIC_DRAW, address, bytes);
        return;
    }
    gl.bindBuffer(target, stream);
    gl.bufferData(target, u8(), gl.STREAM_DRAW, address, bytes);
}

function drawElements(mode, count, type, address) {
    if (count <= 0) return;
    let last = highest.get(address);
    if (last === undefined) {
        const indices = module.HEAPU16.subarray(address >> 1, (address >> 1) + count);
        last = 0;
        for (const index of indices) if (index > last) last = index;
        if (fixed.has(address)) highest.set(address, last);
    }
    clients.forEach((client, index) => {
        if (!client || !client.on) return;
        const { size, kind, normal, stride, pointer } = client;
        buffer(gl.ARRAY_BUFFER, pointer, (last + 1) * (stride || size * 4), streams[index] ??= gl.createBuffer());
        gl.vertexAttribPointer(index, size, kind, normal, stride, 0);
    });
    buffer(gl.ELEMENT_ARRAY_BUFFER, address, count * 2, indexStream ??= gl.createBuffer());
    gl.drawElements(mode, count, type, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, null);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, null);
}

const client = index => clients[index] ??= { on: false, size: 2, kind: 0x1406, normal: false, stride: 0, pointer: 0 };
const INFO_LOG_LENGTH = 0x8B84;

// Name: [signature as in C with i for whole numbers and pointers and f for floats, function]
const GL = {
    ActiveTexture: ["vi", unit => gl.activeTexture(unit)],
    AttachShader: ["vii", (program, shader) => object(program) && object(shader) && gl.attachShader(object(program), object(shader))],
    BindBuffer: ["vii", (target, name) => gl.bindBuffer(target, object(name))],
    BindFramebuffer: ["vii", (target, name) => gl.bindFramebuffer(target, object(name))],
    BindTexture: ["vii", (target, name) => gl.bindTexture(target, object(name))],
    BlendFuncSeparate: ["viiii", (a, b, c, d) => gl.blendFuncSeparate(a, b, c, d)],
    BlitFramebuffer: ["viiiiiiiiii", (...values) => gl.blitFramebuffer(...values)],
    Clear: ["vi", mask => gl.clear(mask)],
    ClearColor: ["vffff", (r, g, b, a) => gl.clearColor(r, g, b, a)],
    ColorMask: ["viiii", (r, g, b, a) => gl.colorMask(!!r, !!g, !!b, !!a)],
    CompileShader: ["vi", shader => gl.compileShader(object(shader))],
    CreateProgram: ["i", () => keep(gl.createProgram())],
    CreateShader: ["ii", kind => keep(gl.createShader(kind))],
    DeleteFramebuffers: ["vii", remove("deleteFramebuffer")],
    DeleteProgram: ["vi", name => gl.deleteProgram(drop(name))],
    DeleteShader: ["vi", name => gl.deleteShader(drop(name))],
    DeleteTextures: ["vii", remove("deleteTexture")],
    DetachShader: ["vii", (program, shader) => object(program) && object(shader) && gl.detachShader(object(program), object(shader))],
    Disable: ["vi", what => gl.disable(what)],
    DisableVertexAttribArray: ["vi", index => { client(index).on = false; gl.disableVertexAttribArray(index); }],
    DrawElements: ["viiii", drawElements],
    Enable: ["vi", what => gl.enable(what)],
    EnableVertexAttribArray: ["vi", index => { client(index).on = true; gl.enableVertexAttribArray(index); }],
    FramebufferTexture2D: ["viiiii", (target, point, kind, name, level) => gl.framebufferTexture2D(target, point, kind, object(name), level)],
    FrontFace: ["vi", mode => gl.frontFace(mode)],
    GenFramebuffers: ["vii", make("createFramebuffer")],
    GenTextures: ["vii", make("createTexture")],
    GetAttribLocation: ["iii", (program, name) => object(program) ? gl.getAttribLocation(object(program), text(name)) : -1],
    GetBooleanv: ["vii", (what, address) => {
        const value = gl.getParameter(what);
        (Array.isArray(value) ? value : [value]).forEach((v, i) => { u8()[address + i] = v ? 1 : 0; });
    }],
    GetError: ["i", () => gl.getError()],
    GetIntegerv: ["vii", (what, address) => put(address, gl.getParameter(what))],
    GetProgramInfoLog: ["viiii", (program, size, length, address) => putText(gl.getProgramInfoLog(object(program)) ?? "", size, length, address)],
    GetProgramiv: ["viii", (program, what, address) => {
        const item = object(program);
        put(address, !item ? 0 : what === INFO_LOG_LENGTH ? logLength(gl.getProgramInfoLog(item)) : gl.getProgramParameter(item, what));
    }],
    GetShaderInfoLog: ["viiii", (shader, size, length, address) => putText(gl.getShaderInfoLog(object(shader)) ?? "", size, length, address)],
    GetShaderiv: ["viii", (shader, what, address) => {
        const item = object(shader);
        put(address, !item ? 0 : what === INFO_LOG_LENGTH ? logLength(gl.getShaderInfoLog(item)) : gl.getShaderParameter(item, what));
    }],
    GetUniformLocation: ["iii", (program, name) => {
        const place = object(program) && gl.getUniformLocation(object(program), text(name));
        if (!place) return -1;
        locations.set(next, place);
        return next++;
    }],
    GetVertexAttribiv: ["viii", (index, what, address) => put(address, gl.getVertexAttrib(index, what))],
    IsEnabled: ["ii", what => gl.isEnabled(what) ? 1 : 0],
    LinkProgram: ["vi", program => gl.linkProgram(object(program))],
    ShaderSource: ["viiii", (shader, count, strings, lengths) => {
        let source = "";
        for (let i = 0; i < count; i++) source += text(i32()[(strings >> 2) + i], lengths ? i32()[(lengths >> 2) + i] : -1);
        gl.shaderSource(object(shader), source);
    }],
    TexImage2D: ["viiiiiiiii", (target, level, inside, width, height, border, form, kind, address) =>
        gl.texImage2D(target, level, inside, width, height, border, form, kind, address ? u8().subarray(address, address + width * height * 4) : null)],
    TexParameterf: ["viif", (target, name, value) => { if (name !== 0x84FE) gl.texParameterf(target, name, value); }], // no anisotropy
    TexParameteri: ["viii", (target, name, value) => gl.texParameteri(target, name, value)],
    Uniform1f: ["vif", (place, a) => gl.uniform1f(locations.get(place) ?? null, a)],
    Uniform1i: ["vii", (place, a) => gl.uniform1i(locations.get(place) ?? null, a)],
    Uniform4f: ["viffff", (place, a, b, c, d) => gl.uniform4f(locations.get(place) ?? null, a, b, c, d)],
    UniformMatrix4fv: ["viiii", (place, count, turned, address) =>
        gl.uniformMatrix4fv(locations.get(place) ?? null, !!turned, f32(), address >> 2, count * 16)],
    UseProgram: ["vi", program => gl.useProgram(object(program))],
    ValidateProgram: ["vi", program => gl.validateProgram(object(program))],
    VertexAttribPointer: ["viiiiii", (index, size, kind, normal, stride, pointer) =>
        Object.assign(client(index), { size, kind, normal: !!normal, stride, pointer })],
    Viewport: ["viiii", (x, y, width, height) => gl.viewport(x, y, width, height)],
};

function logLength(log) {
    return log ? encoder.encode(log).length + 1 : 0;
}

// ── Cubism Core ─────────────────────────────────────────────────────────────

let core = null;
const mocs = new Map(), models = new Map(); // by the address the bridge knows them by
const POSITIONS_CHANGED = 1 << 5;
// The order of the enumeration in Live2DCubismCore.h.
const COLORS = ["Normal", "AddCompatible", "MultiplyCompatible", "Add", "AddGlow", "Darken", "Multiply", "ColorBurn", "LinearBurn", "Lighten",
    "Screen", "ColorDodge", "Overlay", "SoftLight", "HardLight", "LinearLight", "Hue", "Color"];

function blendModes(set) {
    const known = new Map(COLORS.map((name, index) => [core["ColorBlendType_" + name], index]));
    return Array.from({ length: set.count }, (_, i) => {
        const mode = set.blendModes?.[i];
        if (mode === undefined) return set.constantFlags[i] & 3; // before Core 5.3: 0 normal, 1 additive, 2 multiplied
        return (known.get(mode & 0xFF) ?? 0) | mode & 0xFF00;
    });
}

const filled = (count, value) => new Array(count).fill(value);

// Every array of the C API: what the Web Core calls it, or how to make it up for an older one.
function describe(model) {
    const { parameters: p, parts: a, drawables: d } = model;
    const o = model.offscreens ?? { count: 0 };
    const orders = () => model.getRenderOrders?.() ?? d.renderOrders;
    const [int, float, byte] = [Int32Array, Float32Array, Uint8Array];
    return {
        counts: { Parameter: p.count, Part: a.count, Drawable: d.count, Offscreen: o.count },
        // Name: [type, values], and as the third whether an update changes them
        arrays: {
            RenderOrders: [int, orders, true],
            ParameterTypes: [int, () => p.types ?? filled(p.count, 0)],
            ParameterMinimumValues: [float, () => p.minimumValues],
            ParameterMaximumValues: [float, () => p.maximumValues],
            ParameterDefaultValues: [float, () => p.defaultValues],
            ParameterValues: [float, () => p.values, true],
            ParameterRepeats: [int, () => p.repeats ?? filled(p.count, 0)],
            PartOpacities: [float, () => a.opacities, true],
            PartParentPartIndices: [int, () => a.parentIndices],
            PartOffscreenIndices: [int, () => a.offscreenIndices ?? filled(a.count, -1)],
            DrawableConstantFlags: [byte, () => d.constantFlags],
            DrawableDynamicFlags: [byte, () => d.dynamicFlags, true],
            DrawableBlendModes: [int, () => blendModes(d)],
            DrawableTextureIndices: [int, () => d.textureIndices],
            DrawableDrawOrders: [int, () => d.drawOrders ?? filled(d.count, 0), true],
            DrawableOpacities: [float, () => d.opacities, true],
            DrawableMaskCounts: [int, () => d.maskCounts],
            DrawableVertexCounts: [int, () => d.vertexCounts],
            DrawableIndexCounts: [int, () => d.indexCounts],
            DrawableMultiplyColors: [float, () => d.multiplyColors ?? filled(d.count * 4, 1), true],
            DrawableScreenColors: [float, () => d.screenColors ?? Array.from({ length: d.count * 4 }, (_, i) => i % 4 === 3 ? 1 : 0), true],
            DrawableParentPartIndices: [int, () => d.parentPartIndices],
            OffscreenBlendModes: [int, () => blendModes(o)],
            OffscreenOpacities: [float, () => o.opacities ?? [], true],
            OffscreenOwnerIndices: [int, () => o.ownerIndices ?? []],
            OffscreenMultiplyColors: [float, () => o.multiplyColors ?? [], true],
            OffscreenScreenColors: [float, () => o.screenColors ?? [], true],
            OffscreenMaskCounts: [int, () => o.maskCounts ?? []],
            OffscreenConstantFlags: [byte, () => o.constantFlags ?? []],
        },
        // Name: [type of an item's values, items]
        lists: {
            ParameterIds: [byte, () => p.ids.map(id => encoder.encode(id + "\0"))],
            PartIds: [byte, () => a.ids.map(id => encoder.encode(id + "\0"))],
            DrawableIds: [byte, () => d.ids.map(id => encoder.encode(id + "\0"))],
            DrawableMasks: [int, () => d.masks],
            DrawableVertexPositions: [float, () => d.vertexPositions],
            DrawableVertexUvs: [float, () => d.vertexUvs],
            DrawableIndices: [Uint16Array, () => d.indices],
            OffscreenMasks: [int, () => o.masks ?? []],
        },
    };
}

const FIXED_LISTS = ["DrawableVertexUvs", "DrawableIndices"];
const view = (type, address, length) => new type(module.HEAPU8.buffer, address, length);

function layout(description) {
    let size = 0;
    const place = {}, items = {};
    const take = bytes => { const at = size; size += Math.max(bytes, 4) + 15 & ~15; return at; };
    for (const [name, [type, values]] of Object.entries(description.arrays)) place[name] = take(values().length * type.BYTES_PER_ELEMENT);
    for (const [name, [type, values]] of Object.entries(description.lists)) {
        const list = values();
        place[name] = take(list.length * 4);
        items[name] = Array.from(list, item => take(item.length * type.BYTES_PER_ELEMENT));
    }
    return { size: size || 16, place, items };
}

function revive(address, size) {
    const moc = core.Moc.fromArrayBuffer(u8().slice(address, address + size).buffer);
    if (!moc) return 0;
    releaseMoc(address);
    mocs.set(address, { moc, waiting: null });
    return address;
}

// The C API asks for the size before it makes the model; here the model tells the size.
function sizeOfModel(address) {
    const entry = mocs.get(address);
    if (!entry) return 0;
    if (!entry.waiting) {
        const model = core.Model.fromMoc(entry.moc);
        if (!model) return 0;
        const description = describe(model);
        entry.waiting = { model, moc: address, ...description, ...layout(description) };
    }
    return entry.waiting.size;
}

function initialize(mocAddress, address, size) {
    if (!sizeOfModel(mocAddress) || size < mocs.get(mocAddress).waiting.size) return 0;
    releaseModel(address);
    const entry = mocs.get(mocAddress), record = entry.waiting;
    entry.waiting = null;
    for (const name in record.place) record.place[name] += address;
    for (const [name, [type, values]] of Object.entries(record.arrays)) {
        const source = values();
        view(type, record.place[name], source.length).set(source);
    }
    for (const [name, [type, values]] of Object.entries(record.lists)) {
        const list = values();
        record.items[name] = record.items[name].map(offset => offset + address);
        view(Uint32Array, record.place[name], list.length).set(record.items[name]);
        record.items[name].forEach((at, i) => view(type, at, list[i].length).set(list[i]));
    }
    for (const name of FIXED_LISTS) for (const at of record.items[name]) fixed.set(at, null);
    models.set(address, record);
    return address;
}

function copyOut(record, names) {
    for (const name of names) {
        const [type, values] = record.arrays[name], source = values();
        view(type, record.place[name], source.length).set(source);
    }
}

function update(address) {
    const record = models.get(address), { model, place, items } = record;
    const { parameters, parts, drawables } = model;
    parameters.values.set(view(Float32Array, place.ParameterValues, parameters.count));
    parts.opacities.set(view(Float32Array, place.PartOpacities, parts.count));
    model.update();
    copyOut(record, record.changing ??= Object.keys(record.arrays).filter(name => record.arrays[name][2]));
    const flags = drawables.dynamicFlags, positions = drawables.vertexPositions;
    for (let i = 0; i < drawables.count; i++) {
        // The first pose is taken whole: nothing says that the setup counts as a change.
        if (record.posed && !(flags[i] & POSITIONS_CHANGED)) continue;
        view(Float32Array, items.DrawableVertexPositions[i], positions[i].length).set(positions[i]);
    }
    record.posed = true;
}

function resetFlags(address) {
    const record = models.get(address);
    record.model.drawables.resetDynamicFlags();
    copyOut(record, ["DrawableDynamicFlags"]);
}

function releaseModel(address) {
    const record = models.get(address);
    if (!record) return;
    models.delete(address);
    for (const name of FIXED_LISTS) for (const at of record.items[name]) {
        const known = fixed.get(at);
        if (known) gl.deleteBuffer(known);
        fixed.delete(at);
        highest.delete(at);
    }
    record.model.release();
}

function releaseMoc(address) {
    const entry = mocs.get(address);
    if (!entry) return;
    mocs.delete(address);
    entry.waiting?.model.release();
    entry.moc._release();
}

function canvas(address, size, origin, scale) {
    const info = models.get(address).model.canvasinfo, heap = f32();
    heap.set([info.CanvasWidth, info.CanvasHeight], size >> 2);
    heap.set([info.CanvasOriginX, info.CanvasOriginY], origin >> 2);
    heap[scale >> 2] = info.PixelsPerUnit;
}

const CORE = {
    GetVersion: ["i", () => core.Version.csmGetVersion()],
    GetLatestMocVersion: ["i", () => core.Version.csmGetLatestMocVersion()],
    GetMocVersion: ["iii", address => u8()[address + 4]], // after "MOC3"
    HasMocConsistency: ["iii", (address, size) => Number(core.Moc.prototype.hasMocConsistency(u8().slice(address, address + size).buffer))],
    GetLogFunction: ["i", () => 0],
    SetLogFunction: ["vi", () => {}],
    ReviveMocInPlace: ["iii", revive],
    GetSizeofModel: ["ii", sizeOfModel],
    InitializeModelInPlace: ["iiii", initialize],
    UpdateModel: ["vi", update],
    ReadCanvasInfo: ["viiii", canvas],
    ResetDrawableDynamicFlags: ["vi", resetFlags],
};
for (const kind of ["Parameter", "Part", "Drawable", "Offscreen"])
    CORE[`Get${kind}Count`] = ["ii", address => models.get(address).counts[kind]];
for (const name of ["RenderOrders", "ParameterTypes", "ParameterMinimumValues", "ParameterMaximumValues", "ParameterDefaultValues", "ParameterValues",
    "ParameterRepeats", "PartOpacities", "PartParentPartIndices", "PartOffscreenIndices", "DrawableConstantFlags", "DrawableDynamicFlags",
    "DrawableBlendModes", "DrawableTextureIndices", "DrawableDrawOrders", "DrawableOpacities", "DrawableMaskCounts", "DrawableVertexCounts", "DrawableIndexCounts",
    "DrawableMultiplyColors", "DrawableScreenColors", "DrawableParentPartIndices", "OffscreenBlendModes", "OffscreenOpacities", "OffscreenOwnerIndices",
    "OffscreenMultiplyColors", "OffscreenScreenColors", "OffscreenMaskCounts", "OffscreenConstantFlags", "ParameterIds", "PartIds", "DrawableIds",
    "DrawableMasks", "DrawableVertexPositions", "DrawableVertexUvs", "DrawableIndices", "OffscreenMasks"])
    CORE["Get" + name] = ["ii", address => models.get(address).place[name]];

// ── for live2d.py ───────────────────────────────────────────────────────────

const pointers = new Map();

return {
    /** The C function pointer for a name as the bridge asks for it, or 0. */
    pointer(name) {
        if (!pointers.has(name)) {
            const [signature, action] = (name.startsWith("csm") ? CORE[name.slice(3)] : GL[name.slice(2)]) ?? [];
            pointers.set(name, action ? module.addFunction(action, signature) : 0);
        }
        return pointers.get(name);
    },
    useCore(found) { core = found; },
    /** Everything of an earlier context is gone with it. */
    useContext(context) {
        gl = context;
        objects = new Map(); names = new Map(); locations = new Map(); highest = new Map();
        clients = []; streams = []; indexStream = null;
        for (const address of fixed.keys()) fixed.set(address, null);
    },
    keep, drop, object,
    /** The C API has no such call: its caller owns the memory. */
    releaseModel(address) {
        const moc = models.get(address)?.moc;
        releaseModel(address);
        if (moc !== undefined) releaseMoc(moc);
    },
    models: () => Array.from(models.keys()),
};
})
