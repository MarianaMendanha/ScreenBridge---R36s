/* ScreenBridge image enhancement ("Ampliação"), WebGL2.
 *
 * Runs only on this PC/iPad's GPU: the console sends exactly the same frames
 * whatever is chosen here, so the game never pays for it.
 *
 * Pipeline per frame:  frame -> [clean JPEG blocks] -> mode -> present
 *   "xbr"   Pixel art: undo the emulator's whole-pixel enlargement (when found),
 *           then Hyllian's xBR-lv2 redraws stair-step edges as smooth lines
 *           without blending colours.
 *   "fsr"   3D: AMD FSR 1 (EASU edge-adaptive upscale + RCAS sharpening).
 *   "ia"    Anime4K v4 CNN (Restore M + Upscale x2 M), made for drawn art.
 *
 * Shaders live in shaders/ (MIT, see the headers) and are fetched on first use.
 * window.SBRender.create() returns null when WebGL2 is not available.
 */
(() => {
  "use strict";

  const QUAD_VS = `#version 300 es
in vec2 a_pos; in vec2 a_uv; out vec2 v_pos;
void main() { v_pos = a_uv; gl_Position = vec4(a_pos, 0.0, 1.0); }`;

  // Smooths the 8x8 block edges JPEG leaves behind, only where the step across
  // the edge is small (compression) and the pixels on each side are flat; real
  // edges in the picture are bigger steps and stay untouched.
  const DEBLOCK_FS = `#version 300 es
precision highp float;
uniform sampler2D src; uniform vec2 size; uniform float alpha; uniform float beta;
in vec2 v_pos; out vec4 o;
float lum(vec3 c) { return dot(c, vec3(0.299, 0.587, 0.114)); }
vec3 at(ivec2 p) { return texelFetch(src, clamp(p, ivec2(0), ivec2(size) - 1), 0).rgb; }
vec3 filt(ivec2 p, vec3 c, ivec2 d, int pos) {
  if (pos > 1 && pos < 6) return c;
  ivec2 p0 = pos >= 6 ? p + (7 - pos) * d : p - (pos + 1) * d;
  vec3 P1 = at(p0 - d), P0 = at(p0), Q0 = at(p0 + d), Q1 = at(p0 + 2 * d);
  float step0 = abs(lum(P0) - lum(Q0));
  if (step0 >= alpha || abs(lum(P1) - lum(P0)) >= beta || abs(lum(Q1) - lum(Q0)) >= beta) return c;
  vec3 delta = Q0 - P0;
  float w = pos == 6 ? 0.125 : pos == 7 ? 0.375 : pos == 0 ? -0.375 : -0.125;
  return c + delta * w;
}
void main() {
  ivec2 p = ivec2(floor(v_pos * size));
  vec3 c = at(p);
  c = filt(p, c, ivec2(1, 0), p.x % 8);
  c = filt(p, c, ivec2(0, 1), p.y % 8);
  o = vec4(c, 1.0);
}`;

  // Averages each k×k block of an image the emulator enlarged by whole pixels,
  // giving back the game's own pixels (and averaging away JPEG noise).
  const GRID_FS = `#version 300 es
precision highp float;
uniform sampler2D src; uniform vec2 size; uniform ivec2 k; uniform ivec2 origin; uniform vec2 outSize;
in vec2 v_pos; out vec4 o;
void main() {
  ivec2 q = ivec2(floor(v_pos * outSize));
  ivec2 s0 = origin + q * k;
  vec3 acc = vec3(0.0); float n = 0.0;
  for (int y = 0; y < 4; y++) for (int x = 0; x < 4; x++) {
    if (x >= k.x || y >= k.y) continue;
    ivec2 s = s0 + ivec2(x, y);
    if (s.x < 0 || s.y < 0 || s.x >= int(size.x) || s.y >= int(size.y)) continue;
    acc += texelFetch(src, s, 0).rgb; n += 1.0;
  }
  o = vec4(n > 0.0 ? acc / n : vec3(0.0), 1.0);
}`;

  // Final copy to the canvas: flips to screen orientation, crops (grid mode).
  const PRESENT_FS = `#version 300 es
precision highp float;
uniform sampler2D src; uniform vec4 crop;
in vec2 v_pos; out vec4 o;
void main() { o = vec4(texture(src, crop.xy + v_pos * crop.zw).rgb, 1.0); }`;

  // shaders/ next to this script, wherever the page itself is
  const BASE = new URL("shaders/", (document.currentScript && document.currentScript.src) || location.href);
  async function fetchText(name) {
    const url = new URL(name, BASE);
    const r = await fetch(url, { cache: "no-cache" });
    if (!r.ok) throw new Error(url + ": " + r.status);
    return r.text();
  }

  // mpv "user shader" hooks (Anime4K) -> list of passes.
  function parseHooks(text) {
    const passes = []; let cur = null;
    for (const line of text.split("\n")) {
      const m = line.match(/^\/\/!(\w+)\s*(.*)$/);
      if (m) {
        const [, key, val] = m;
        if (key === "DESC") { cur = { desc: val, binds: [], save: "MAIN", w: null, h: null, body: [] }; passes.push(cur); }
        else if (cur && key === "BIND") cur.binds.push(val.trim());
        else if (cur && key === "SAVE") cur.save = val.trim();
        else if (cur && key === "WIDTH") cur.w = val.trim();
        else if (cur && key === "HEIGHT") cur.h = val.trim();
        continue; // HOOK / COMPONENTS / WHEN: not needed here
      }
      if (cur) cur.body.push(line);
    }
    return passes;
  }
  function rpn(expr, sizes, axis) {
    if (!expr) return sizes.MAIN[axis];
    const st = [];
    for (const t of expr.split(/\s+/)) {
      if (/^[\d.]+$/.test(t)) st.push(+t);
      else if (t.length === 1 && "+-*/".includes(t)) {
        const b = st.pop(), a = st.pop();
        st.push(t === "+" ? a + b : t === "-" ? a - b : t === "*" ? a * b : a / b);
      } else {
        const [name, c] = t.split(".");
        st.push(sizes[name][c === "w" ? 0 : 1]);
      }
    }
    return Math.round(st.pop());
  }
  function hookShader(pass) {
    let fs = "#version 300 es\nprecision highp float;\nin vec2 v_pos;\nout vec4 sb_out;\n";
    for (const b of pass.binds) {
      fs += `uniform sampler2D ${b}_raw;\nuniform vec2 ${b}_size;\n` +
        `#define ${b}_pos v_pos\n#define ${b}_pt (vec2(1.0) / ${b}_size)\n` +
        `#define ${b}_tex(p) texture(${b}_raw, (p))\n#define ${b}_texOff(o) ${b}_tex(${b}_pos + ${b}_pt * (o))\n`;
    }
    return fs + pass.body.join("\n") + "\nvoid main() { sb_out = hook(); }\n";
  }

  class Renderer {
    constructor() {
      this.canvas = document.createElement("canvas");
      const gl = this.canvas.getContext("webgl2", {
        alpha: false, antialias: false, depth: false, stencil: false, premultipliedAlpha: false,
        preserveDrawingBuffer: false, desynchronized: true, powerPreference: "high-performance",
      });
      if (!gl) throw new Error("no webgl2");
      this.gl = gl;
      this.floatOk = !!(gl.getExtension("EXT_color_buffer_float") || gl.getExtension("EXT_color_buffer_half_float"));
      this.progs = {};
      this.loading = {};
      this.targets = {};
      this.srcTex = this._tex();
      const buf = (data) => { const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data), gl.STATIC_DRAW); return b; };
      this.posBuf = buf([-1, -1, 1, -1, -1, 1, 1, 1]);
      this.uvBuf = buf([0, 0, 1, 0, 0, 1, 1, 1]);
      this.uvFlipBuf = buf([0, 1, 1, 1, 0, 0, 1, 0]);
      this.deblock = this._prog(QUAD_VS, DEBLOCK_FS);
      this.grid = this._prog(QUAD_VS, GRID_FS);
      this.present = this._prog(QUAD_VS, PRESENT_FS);
      this.gridInfo = { k: [1, 1], p: [0, 0], at: -1e9 };
      this.lastError = null;
    }

    supports(mode) { return mode !== "ia" || this.floatOk; }

    _tex(filter) {
      const gl = this.gl, t = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, t);
      const f = filter || gl.LINEAR;
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, f);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, f);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      return t;
    }
    _shader(type, src) {
      const gl = this.gl, s = gl.createShader(type);
      gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error("shader: " + gl.getShaderInfoLog(s));
      return s;
    }
    _prog(vs, fs) {
      const gl = this.gl, p = gl.createProgram();
      gl.attachShader(p, this._shader(gl.VERTEX_SHADER, vs));
      gl.attachShader(p, this._shader(gl.FRAGMENT_SHADER, fs));
      gl.linkProgram(p);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error("link: " + gl.getProgramInfoLog(p));
      const u = {};
      const n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS);
      for (let i = 0; i < n; i++) { const a = gl.getActiveUniform(p, i); u[a.name] = gl.getUniformLocation(p, a.name); }
      return { p, u, pos: gl.getAttribLocation(p, "a_pos"), uv: gl.getAttribLocation(p, "a_uv") };
    }
    // libretro .glsl (one file, VERTEX/FRAGMENT sections)
    _retroProg(text, defs) {
      const body = text.replace(/^#version.*$/m, "");
      const head = "#version 300 es\n" + (defs || "");
      // the files declare outputs before their own precision line: set it first
      const pr = this._prog(head + "#define VERTEX\n" + body, head + "#define FRAGMENT\nprecision highp float;\n" + body);
      const gl = this.gl;
      pr.pos = gl.getAttribLocation(pr.p, "VertexCoord");
      pr.uv = gl.getAttribLocation(pr.p, "TexCoord");
      return pr;
    }

    // Compile what a mode needs (async: shaders are fetched once). True when ready.
    ready(mode) {
      if (mode === "xbr" || mode === "fsr" || mode === "ia") {
        if (this.progs[mode]) return true;
        if (!this.loading[mode]) {
          this.loading[mode] = this._load(mode).then((p) => { this.progs[mode] = p; })
            .catch((e) => { this.lastError = String(e && e.message || e); console.warn("ScreenBridge render:", e); });
        }
        return false;
      }
      return true;
    }
    async _load(mode) {
      if (mode === "xbr") return { xbr: this._retroProg(await fetchText("xbr-lv2.glsl")) };
      if (mode === "fsr") {
        const [a, b] = await Promise.all([fetchText("fsr-pass0.glsl"), fetchText("fsr-pass1.glsl")]);
        return { easu: this._retroProg(a), rcas: this._retroProg(b, "#define PARAMETER_UNIFORM\n") };
      }
      if (!this.floatOk) throw new Error("sem textura de ponto flutuante");
      const files = ["Anime4K_Restore_CNN_M.glsl", "Anime4K_Upscale_CNN_x2_M.glsl"];
      const passes = [];
      for (const t of await Promise.all(files.map(fetchText))) {
        for (const pass of parseHooks(t)) { pass.prog = this._prog(QUAD_VS, hookShader(pass)); passes.push(pass); }
      }
      return { passes };
    }

    _target(key, w, h, float) {
      const gl = this.gl;
      let t = this.targets[key];
      if (!t || t.w !== w || t.h !== h) {
        if (!t) { t = { tex: this._tex(), fb: gl.createFramebuffer() }; this.targets[key] = t; }
        t.w = w; t.h = h;
        gl.bindTexture(gl.TEXTURE_2D, t.tex);
        if (float) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, w, h, 0, gl.RGBA, gl.HALF_FLOAT, null);
        else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
        gl.bindFramebuffer(gl.FRAMEBUFFER, t.fb);
        gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t.tex, 0);
        if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) throw new Error("framebuffer");
      }
      return t;
    }
    _draw(pr, target, flip) {
      const gl = this.gl;
      gl.bindFramebuffer(gl.FRAMEBUFFER, target ? target.fb : null);
      const w = target ? target.w : this.canvas.width, h = target ? target.h : this.canvas.height;
      gl.viewport(0, 0, w, h);
      gl.useProgram(pr.p);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.posBuf);
      gl.enableVertexAttribArray(pr.pos); gl.vertexAttribPointer(pr.pos, 2, gl.FLOAT, false, 0, 0);
      if (pr.uv >= 0) {
        gl.bindBuffer(gl.ARRAY_BUFFER, flip ? this.uvFlipBuf : this.uvBuf);
        gl.enableVertexAttribArray(pr.uv); gl.vertexAttribPointer(pr.uv, 2, gl.FLOAT, false, 0, 0);
      }
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
    _bind(unit, tex, loc) {
      const gl = this.gl;
      gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, tex);
      if (loc) gl.uniform1i(loc, unit);
    }
    _retro(pr, src, out, extra, nearest) {
      const gl = this.gl;
      gl.useProgram(pr.p);
      this._bind(0, src.tex, pr.u.Texture || pr.u.decal);
      // xBR reads whole source pixels around the output pixel: no blending between them
      const f = nearest ? gl.NEAREST : gl.LINEAR;
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, f);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, f);
      if (pr.u.MVPMatrix) gl.uniformMatrix4fv(pr.u.MVPMatrix, false, [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
      for (const n of ["TextureSize", "InputSize"]) if (pr.u[n]) gl.uniform2f(pr.u[n], src.w, src.h);
      if (pr.u.OutputSize) gl.uniform2f(pr.u.OutputSize, out.w, out.h);
      if (extra) extra(pr.u);
      this._draw(pr, out);
      if (nearest) {
        gl.bindTexture(gl.TEXTURE_2D, src.tex);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      }
    }

    // Whole-pixel enlargement of the game picture (k) and where its pixel grid
    // starts (p), per axis, found from where colour steps fall. 1 = none found.
    detectGrid(img, w, h) {
      const now = performance.now();
      if (now - this.gridInfo.at < 1500 && this.gridInfo.w === w && this.gridInfo.h === h) return this.gridInfo;
      if (!this.detCanvas) { this.detCanvas = document.createElement("canvas"); this.detCtx = this.detCanvas.getContext("2d", { willReadFrequently: true }); }
      const c = this.detCanvas;
      if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
      this.detCtx.drawImage(img, 0, 0, w, h);
      const d = this.detCtx.getImageData(0, 0, w, h).data;
      const axis = (horiz) => {
        const n = horiz ? w : h, m = horiz ? h : w;
        const acc = new Float64Array(n);
        for (let j = 1; j < m - 1; j += 3) {
          for (let i = 0; i < n - 1; i++) {
            const a = horiz ? (j * w + i) * 4 : (i * w + j) * 4, b = horiz ? a + 4 : a + w * 4;
            acc[i] += Math.abs(d[a] - d[b]) + Math.abs(d[a + 1] - d[b + 1]) + Math.abs(d[a + 2] - d[b + 2]);
          }
        }
        let best = { k: 1, p: 0, score: 0 };
        for (let k = 2; k <= 4; k++) for (let p = 0; p < k; p++) {
          let bs = 0, bn = 0, is = 0, inn = 0;
          for (let i = 0; i < n - 1; i++) {
            if ((i + 1 - p) % k === 0) { bs += acc[i]; bn++; } else { is += acc[i]; inn++; }
          }
          const score = (bs / bn) / (is / inn + 1);
          if (score > best.score) best = { k, p, score };
        }
        return best.score > 4 ? best : { k: 1, p: 0, score: best.score };
      };
      const gx = axis(true), gy = axis(false);
      this.gridInfo = { k: [gx.k, gy.k], p: [gx.p, gy.p], at: now, w, h };
      return this.gridInfo;
    }

    /* Render `img` (w×h) enhanced into this.canvas at outW×outH.
       opts: { mode: "xbr"|"fsr"|"ia"|"sharp"|"smooth", deblock: bool, sharpen: 0..1 }
       Returns the canvas, or null while the mode's shaders are still loading. */
    render(img, w, h, outW, outH, opts) {
      const gl = this.gl, mode = opts.mode;
      if (!this.ready(mode)) return null;
      const pr = this.progs[mode];
      if (this.canvas.width !== outW || this.canvas.height !== outH) { this.canvas.width = outW; this.canvas.height = outH; }
      gl.bindTexture(gl.TEXTURE_2D, this.srcTex);
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, img);
      let src = { tex: this.srcTex, w, h };
      let crop = [0, 0, 1, 1];

      if (opts.deblock) {
        const t = this._target("deblock", w, h);
        gl.useProgram(this.deblock.p);
        this._bind(0, src.tex, this.deblock.u.src);
        gl.uniform2f(this.deblock.u.size, w, h);
        gl.uniform1f(this.deblock.u.alpha, 0.07);
        gl.uniform1f(this.deblock.u.beta, 0.025);
        this._draw(this.deblock, t);
        src = t;
      }

      if (mode === "xbr") {
        const g = this.detectGrid(img, w, h);
        let scale = outW / w;
        if (g.k[0] > 1 || g.k[1] > 1) {
          // cover the whole frame with whole blocks: start one block before p when p > 0
          const ox = g.p[0] ? g.p[0] - g.k[0] : 0, oy = g.p[1] ? g.p[1] - g.k[1] : 0;
          const nw = Math.ceil((w - ox) / g.k[0]), nh = Math.ceil((h - oy) / g.k[1]);
          const t = this._target("grid", nw, nh);
          gl.useProgram(this.grid.p);
          this._bind(0, src.tex, this.grid.u.src);
          gl.uniform2f(this.grid.u.size, w, h);
          gl.uniform2i(this.grid.u.k, g.k[0], g.k[1]);
          gl.uniform2i(this.grid.u.origin, ox, oy);
          gl.uniform2f(this.grid.u.outSize, nw, nh);
          this._draw(this.grid, t);
          src = t;
          crop = [-ox / g.k[0] / nw, -oy / g.k[1] / nh, w / g.k[0] / nw, h / g.k[1] / nh];
          scale = outW / (w / g.k[0]);
        }
        const out = this._target("xbr", Math.round(src.w * scale), Math.round(src.h * scale));
        this._retro(pr.xbr, src, out, null, true);
        src = out;
      } else if (mode === "fsr") {
        const a = this._target("easu", outW, outH);
        this._retro(pr.easu, src, a);
        const b = this._target("rcas", outW, outH);
        const sharp = opts.sharpen === undefined ? 0.5 : opts.sharpen;
        this._retro(pr.rcas, a, b, (u) => { if (u.FSR_SHARPENING) gl.uniform1f(u.FSR_SHARPENING, 2.0 * (1 - sharp)); });
        src = b;
      } else if (mode === "ia") {
        const tex = { MAIN: src };
        const sizes = { MAIN: [src.w, src.h] };
        pr.passes.forEach((pass, i) => {
          const pw = rpn(pass.w, sizes, 0), ph = rpn(pass.h, sizes, 1);
          const t = this._target("ia" + i, pw, ph, true);
          gl.useProgram(pass.prog.p);
          pass.binds.forEach((b, unit) => {
            this._bind(unit, tex[b].tex, pass.prog.u[b + "_raw"]);
            if (pass.prog.u[b + "_size"]) gl.uniform2f(pass.prog.u[b + "_size"], tex[b].w, tex[b].h);
          });
          this._draw(pass.prog, t);
          tex[pass.save] = t; sizes[pass.save] = [pw, ph];
        });
        src = tex.MAIN;
      }

      gl.useProgram(this.present.p);
      this._bind(0, src.tex, this.present.u.src);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, mode === "sharp" ? gl.NEAREST : gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, mode === "sharp" ? gl.NEAREST : gl.LINEAR);
      gl.uniform4f(this.present.u.crop, crop[0], crop[1], crop[2], crop[3]);
      this._draw(this.present, null, true);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      return this.canvas;
    }
  }

  window.SBRender = {
    create() { try { return new Renderer(); } catch (e) { console.warn("ScreenBridge: WebGL2 indisponível:", e); return null; } },
    _parseHooks: parseHooks,
  };
})();
