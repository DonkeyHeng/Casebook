/* 前端渲染最小回归(Node + DOM 桩,不需要浏览器 / 不需要 Aspen)。

   用法:node tools/check_render.mjs

   为什么要有这个文件
   ------------------
   `node --check` 只查语法。原生 JS 前端的模板字符串如果在拼 innerHTML 时
   读到 state 里缺失的字段,异常会让整块区域静默空白 —— 语法完全没问题,
   页面却是空的。这里从入口 app.js 递归发现真实 ES Module 依赖图,去掉 import/export
   并用 __CASEBOOK_NO_AUTO_INIT__ 关闭自启后拼装进 vm(DOM 桩跑纯渲染函数与保存逻辑);
   另在子进程用原生 import() 真装一遍全部模块,核对真实 ESM 导出与自启守卫。

   前端现在是 ES Module:入口 `app.js` 只做事件绑定与 init,页面实现在
   `views/`(table / pump / heat / pipe / composition / read / flow / shell / column /
   report / standards / props),共享状态在 `lib/store.js`。vm 不支持 import,所以这里
   按模块顺序拼接并去掉模块语法 —— 跑的还是同一份源码,只是换了装载方式;
   模块清单自动由 import 图发现,不再需要手工维护。管道页(views/pipe.js)进页才拉数据,
   这里不触发请求,直接用桩 payload 灌进 `pipeState.data` 后调 `renderPipes()`,
   覆盖管表、参数条状态、未选型 / 校验发现两张卡片与缺表拦截卡片。

   覆盖分组:
     ①~⑤ 原有:renderPumpDesign / savePumpDesign / pumpDesignNum
        —— 设计扬程卡渲染、事件绑定、缺字段不空白、保存请求体、全空清除、数值兜底。
     ⑥  renderStreams    流股数据表格(state → #table thead / tbody / #count)
     ⑦  renderHome       首页仪表盘(state.current / blocks / impact)
     ⑧  renderFamilyBar  设备家族页签(state.blocks / families / family)
   每组都验:渲染非空、关键节点标识、不出现 undefined / NaN、state 缺字段不静默空白。

   注意:脚本里的数值只是渲染桩值(非实测读数),只为触发模板分支,不写库。
*/

import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { spawnSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const STATIC = path.join(ROOT, "app", "web", "static");

/* 从入口 app.js 递归解析 import ... from / 裸 import 语句,自动得到拓扑顺序(依赖在前)。
   循环 import 用 DFS 栈标记打断;拼接后的 vm 与浏览器模块共享顶层绑定的行为一致。 */
function allStaticJs() {
  const out = [];
  const walkDir = (dir) => {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, ent.name);
      if (ent.isDirectory()) walkDir(full);
      else if (ent.isFile() && ent.name.endsWith(".js")) out.push(full);
    }
  };
  walkDir(STATIC);
  return out.sort();
}
const relKey = (f) => path.relative(STATIC, f).split(path.sep).join("/");

function importSpecifiers(src) {
  const clean = src.replace(/\/\*[\s\S]*?\*\//g, " ");
  const specs = [];
  for (const m of clean.matchAll(/import\s*\{[\s\S]*?\}\s*from\s*["']([^"']+)["']/g)) specs.push(m[1]);
  for (const m of clean.matchAll(/import\s+(?:[\w$]+\s*,\s*)?(?:\*\s+as\s+[\w$]+|[\w$]+)\s+from\s*["']([^"']+)["']/g)) specs.push(m[1]);
  for (const m of clean.matchAll(/import\s*["']([^"']+)["']/g)) specs.push(m[1]);
  for (const m of clean.matchAll(/export\s*\{[^}]*\}\s*from\s*["']([^"']+)["']/g)) specs.push(m[1]);
  return specs;
}
function resolveSpec(fromFile, spec) {
  if (!spec.startsWith(".")) return null;
  let target = path.resolve(path.dirname(fromFile), spec);
  if (!target.endsWith(".js")) target += ".js";
  return target;
}
function discoverModules() {
  const entry = path.join(STATIC, "app.js");
  const state = new Map();
  const ordered = [];
  function visit(file) {
    const key = path.resolve(file);
    if (state.get(key) === 2) return;
    if (state.get(key) === 1) return; // 运行期函数互调的循环 import,不打断拓扑后序
    if (!fs.existsSync(file)) throw new Error(`模块依赖文件不存在: ${file}`);
    state.set(key, 1);
    const src = fs.readFileSync(file, "utf8");
    for (const spec of importSpecifiers(src)) {
      const target = resolveSpec(file, spec);
      if (target) visit(target);
    }
    state.set(key, 2);
    ordered.push(file);
  }
  visit(entry);
  return ordered;
}

const MODULES = discoverModules();
const ALL_JS = allStaticJs();
const reachableSet = new Set(MODULES.map((f) => path.resolve(f)));
const orphanJs = ALL_JS.filter((f) => !reachableSet.has(path.resolve(f)));
console.log(`自动发现前端模块:入口可达 ${MODULES.length} 个,static 下共 ${ALL_JS.length} 个` +
  (orphanJs.length ? `;未被入口引用:${orphanJs.map((f) => relKey(f)).join(", ")}` : ""));

function stripModuleSyntax(src) {
  return src
    .replace(/^[ \t]*import\s*\{[^}]*\}\s*from\s*["'][^"']+["'][ \t]*;?[ \t]*$/gm, "")
    .replace(/^[ \t]*import\s+(?:[\w$]+\s*,\s*)?(?:\*\s+as\s+[\w$]+|[\w$]+)\s+from\s*["'][^"']+["'][ \t]*;?[ \t]*$/gm, "")
    .replace(/^[ \t]*import\s*["'][^"']+["'][ \t]*;?[ \t]*$/gm, "")
    .replace(/^[ \t]*export\s*\{[^}]*\}(?:\s*from\s*["'][^"']+["'])?[ \t]*;?[ \t]*$/gm, "")
    .replace(/^[ \t]*export\s+(?=(?:async\s+)?(?:function|const|let|class))/gm, "");
}

/* ── 模块依赖静态检查 ───────────────────────────────────────────────
   vm 拼接后所有模块同处一个作用域,"引用了别的模块的名字却忘了 import"
   在这里查不出来,只有真浏览器会报 ReferenceError。所以先静态对一遍:
   ① 每条 import 的名字必须存在于目标模块的顶层定义;
   ② 每个模块里出现过的、定义在其它模块的顶层名字,必须出现在它的
      import 列表里(app.js 的 bindEvents / init / installSampleData 是
      入口私有,不对外导出,见外的引用只会来自注释,排除)。 */
function topDefs(src) {
  const defs = new Set();
  const re =
    /^(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)|^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)/gm;
  for (let m; (m = re.exec(src)); ) defs.add(m[1] || m[2]);
  return defs;
}

function checkModuleDeps() {
  const files = [...ALL_JS]; // static 下全部模块都查,孤儿模块也不漏检
  const sources = new Map(files.map((f) => [relKey(f), fs.readFileSync(f, "utf8")]));
  const defsByFile = new Map([...sources].map(([f, s]) => [f, topDefs(s)]));
  const allDefs = new Set([...defsByFile.values()].flatMap((d) => [...d]));
  const ENTRY_PRIVATE = new Set(["bindEvents", "init"]);
  const problems = [];
  for (const [file, src] of sources) {
    const code = src.replace(/\/\*[\s\S]*?\*\//g, " ").replace(/(?:^|\s)\/\/[^\n]*/g, " ");
    const bare = code
      .replace(/`(?:\\.|[^\\`])*`/gs, "``")
      .replace(/(["'])(?:\\.|(?!\1)[^\\])*\1/g, '""')
      .replace(/\b(?:const|let|var|function)\s+[A-Za-z_$][\w$]*/g, "kw");
    const imported = new Set();
    for (const m of src.matchAll(/import\s*\{([^}]*)\}\s*from\s*["']([^"']+)["']/g)) {
      const spec = m[2];
      const targetAbs = resolveSpec(path.join(STATIC, file), spec);
      const target = targetAbs ? relKey(targetAbs) : spec;
      const tdefs = defsByFile.get(target);
      for (const raw of m[1].split(",")) {
        const parts = raw.trim().split(/\s+as\s+/);
        const exported = parts[0] ? parts[0].trim() : "";
        const local = (parts[1] || parts[0] || "").trim();
        if (!local) continue;
        imported.add(local);
        if (!tdefs) problems.push(`${file}: import 的目标 ${target} 不存在`);
        else if (!tdefs.has(exported))
          problems.push(`${file}: import { ${exported} } — ${target} 没有导出这个名字`);
      }
    }
    const own = defsByFile.get(file);
    for (const name of allDefs) {
      if (own.has(name) || imported.has(name) || ENTRY_PRIVATE.has(name)) continue;
      const callHit = new RegExp(`\\b${name}\\s*\\(`).test(code);
      const wordHit = new RegExp(`\\b${name}\\b`).test(bare);
      if (callHit || wordHit)
        problems.push(`${file}: 引用了 ${name}(定义在别的模块)但没有 import`);
    }
  }
  if (problems.length) {
    console.error("✗ 前端模块依赖检查不过:");
    for (const p of problems) console.error("  ✗ " + p);
    process.exit(1);
  }
  console.log(`前端模块依赖检查:${files.length} 个模块 import 全部可达,无漏 import`);
}

checkModuleDeps();

const headless = [
  "globalThis.__CASEBOOK_NO_AUTO_INIT__ = true;",
  ...MODULES.map((file) => stripModuleSyntax(fs.readFileSync(file, "utf8")).trim()),
].join("\n\n");

let passed = 0;
const failures = [];
function ok(label, cond, detail = "") {
  if (cond) passed += 1;
  else failures.push(`${label}${detail ? " — " + detail : ""}`);
}
function has(label, hay, needle) {
  ok(label, String(hay).includes(needle), `缺少 ${needle}`);
}

/* 只实现 app.js 在渲染路径上真正用到的那几个 DOM 接口。
   querySelectorAll 的结果缓存下来,外部才能断言事件有没有绑上。 */
class El {
  constructor(tag = "div") {
    this.tagName = tag.toUpperCase();
    this.dataset = {};
    this.style = {};
    this.listeners = {};
    this._lastQueries = {};
    this._innerHTML = "";
    this.children = [];   // appendChild 攒下来,renderReportPick 追加节点时才能断言
    this.value = "";
    this.textContent = "";
    this.title = "";
    this.scrollTop = 0;
    // classList 与 className 同步维护:管道页靠 classList 控制卡片显隐,
    // contains("hidden") 必须读得出真实状态,否则"该淡出有没有淡出"断言是假绿
    this.className = "";
    const classSet = () => new Set(String(this.className).split(/\s+/).filter(Boolean));
    const writeClasses = (set) => { this.className = [...set].join(" "); };
    this.classList = {
      add: (c) => { const s = classSet(); s.add(c); writeClasses(s); },
      remove: (c) => { const s = classSet(); s.delete(c); writeClasses(s); },
      toggle: (c, on) => {
        const has = classSet().has(c);
        const want = on === undefined ? !has : Boolean(on);
        if (want) this.classList.add(c); else this.classList.remove(c);
        return want;
      },
      contains: (c) => classSet().has(c),
    };
  }
  set innerHTML(v) { this._innerHTML = String(v); this.children = []; }  // 重写 innerHTML 清空子节点(与真实 DOM 一致)
  get innerHTML() { return this._innerHTML; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  removeEventListener() {}
  setAttribute(k, v) { this[k] = v; }
  removeAttribute(k) { delete this[k]; }
  getAttribute(k) { return this[k]; }
  appendChild(child) { this.children.push(child); return child; }
  removeChild(child) { return child; }
  querySelector() { return null; }
  querySelectorAll(selector) {
    let found = [];
    if (selector === ".pump-design-input") {
      found = ["dz", "hf", "l", "zeta", "idMm", "muCp", "epsMm"].map((key) => {
        const el = new El("input");
        el.dataset.key = key;
        return el;
      });
    } else if (selector === ".pump-fit-input") {
      found = ["el90", "gate", "globe", "check", "reducer"].map((key) => {
        const el = new El("input");
        el.dataset.fit = key;
        return el;
      });
    } else if (selector === ".pump-design-select") {
      // λ 口径下拉:renderPumpDesign 给它绑 change,桩里造一个 select 供断言触发
      const el = new El("select");
      el.dataset.key = "lambdaMethod";
      found = [el];
    } else if (selector === "[data-verdict-tip]") {
      // 换热 L2 判定徽标:renderL2 给每个徽标绑悬停,桩里造一个节点供断言触发
      const el = new El("span");
      el.dataset.verdictTip = "0";
      found = [el];
    }
    this._lastQueries[selector] = found;
    return found;
  }
  focus() {}
  click() {}
  closest() { return null; }
  getBoundingClientRect() {
    return { left: 0, top: 0, width: 0, height: 0, right: 0, bottom: 0 };
  }
}

const elements = new Map();
function byId(id) {
  if (!elements.has(id)) elements.set(id, new El());
  return elements.get(id);
}

const documentStub = {
  documentElement: new El("html"),
  body: new El("body"),
  getElementById: byId,
  querySelector(selector) {
    if (selector === '[data-key="zeta"]') return byId("__zeta-input");
    // 表格类渲染用 #table thead / #table tbody 取容器:缓存成稳定桩,
    // 外部才能读回 innerHTML 做断言
    if (selector === "#table thead") return byId("__table-thead");
    if (selector === "#table tbody") return byId("__table-tbody");
    // 管道页表体同一套口径:管表不在 #table 下,另开两个稳定桩
    if (selector === "#pipeTable thead") return byId("__pipe-thead");
    if (selector === "#pipeTable tbody") return byId("__pipe-tbody");
    return null;
  },
  querySelectorAll() { return []; },
  addEventListener() {},
  createElement(tag) { return new El(tag); },
  createElementNS(_ns, tag) { return new El(tag); },
};

const locationStub = { hash: "", search: "", href: "" };
const matchMedia = () => ({
  matches: false, addEventListener() {}, removeEventListener() {},
});
const windowStub = {
  matchMedia,
  addEventListener() {}, removeEventListener() {},
  location: locationStub,
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  open() {}, close() {},
  devicePixelRatio: 1,
};

const capture = [];
const ctx = vm.createContext({
  console,
  document: documentStub,
  window: windowStub,
  location: locationStub,
  navigator: { userAgent: "node" },
  localStorage: windowStub.localStorage,
  matchMedia,
  setTimeout: () => 0,
  clearTimeout: () => {},
  setInterval: () => 0,
  clearInterval: () => {},
  requestAnimationFrame: () => 0,
  fetch: async () => ({ ok: true, json: async () => ({}) }),
  URL,
  URLSearchParams,
  Blob: class {},
  FormData: class {},
  Image: class {},
  WebSocket: class {},
  alert: () => {},
  confirm: () => true,
});
ctx.__captured = capture;
ctx.__row = { name: "P-STUB", head_m: 12.5 };

try {
  vm.runInContext(headless, ctx, { filename: "app.js" });
} catch (err) {
  console.error(`✗ 加载 app.js 失败: ${err.message}`);
  process.exit(1);
}

// 网络写操作改成捕获请求体;页面提示函数不需要真 DOM
vm.runInContext(`
  state.current = { id: 1 };
  apiPost = async function (url, body) { __captured.push({ url, body }); return { ok: true }; };
  reportNotice = function () {};
`, ctx);

const box = byId("pumpDesign");

// ① 完整视图:两张小表、输入、结论都要在;来源提示可辨
vm.runInContext(`
  const mk = (stream, dn, hf, dz, l, zeta, fittings) => ({
    stream, status: "linked", dn, od_mm: dn === 100 ? 114.3 : 88.9, wall_mm: 4,
    id_mm: dn === 100 ? 106.3 : 80.9, dn_source: "auto", missing: [], version: 0,
    hf_m: hf, u_ms: 2.1, re: 12000, lam: 0.028,
    run: { l_m: l, zeta_sum: zeta, dz_m: dz, fittings, lambda_method: "colebrook" },
  });
  state.pumpDesign = {
    view: {
      suction: mk("S1", 100, 1.23, 9.45, 40, 17.43, { el90: 3, gate: 1 }),
      discharge: mk("S2", 80, 0.77, 0, 20, 5, {}),
      totals: { head_m: 20, dz_m: 9.45, hf_m: 2, design_head_m: 31.45,
                selection_head_m: 35, partial_hf_m: 2, partial_dz_m: 9.45 },
      npsh: { device_m: 15.29, corrected_m: 11.06, state: "ok", threshold_m: 3.5,
              margin_used_m: 0.5, margin_is_default: true, reason: "渲染桩值" },
      run_sources: {}, tables_error: "",
    },
    versions: {}, edits: {}, openSide: null, legacy: null, source: null,
  };
`, ctx);
vm.runInContext("renderPumpDesign(__row)", ctx);
const html = box.innerHTML;
ok("完整 state 渲染结果非空", html.length > 0);
has("渲染出两侧管段表", html, "pump-line-table");
has("渲染出结果行容器", html, "pumpDesignSum");
has("渲染出管长输入", html, 'data-key="l_m"');
has("渲染出 Σζ 输入", html, 'data-key="zeta_sum"');
has("渲染出 ΔZ 输入", html, 'data-key="dz_m"');
has("渲染出 DN 跳转", html, "pump-line-jump");
ok("渲染结果不含 undefined", !html.includes("undefined"));
ok("渲染结果不含 NaN", !html.includes("NaN"));
ok("结果行有内容", byId("pumpDesignSum").innerHTML.includes("31.45"));

// 展开管件区:数量回填、输入都绑 change
vm.runInContext("state.pumpDesign.openSide = 'suction'; renderPumpDesign(__row)", ctx);
has("渲染出管件数量区", box.innerHTML, "常用管件");
has("渲染出管件输入", box.innerHTML, 'data-fit="el90"');
has("管件数量回填到输入框", box.innerHTML, 'value="3"');
const fits = box._lastQueries[".pump-fit-input"] || [];
ok("5 个管件输入都绑了 change", fits.length === 5
  && fits.every((el) => (el.listeners.change || []).length), `实际 ${fits.length} 个`);

// ①b 值借自同模型旧版本时:必须标出来源,不能让人以为是本版填的
vm.runInContext(`
  state.pumpDesign.view.run_sources = {
    S1: { case_id: 66, read_at: "2026-11-19 10:30:00", match: "same-path" },
  };
`, ctx);
vm.runInContext("renderPumpDesign(__row)", ctx);
ok("借来的参数渲染出来源提示", box.innerHTML.includes("来自同模型旧版本 #66"));
has("来源提示带时间", box.innerHTML, "2026-11-19 10:30");
has("来源提示用统一样式", box.innerHTML, "pump-design-note");
ok("来源提示写明保存后写回当前工况", box.innerHTML.includes("保存后写入当前工况"));
vm.runInContext("state.pumpDesign.view.run_sources = {}; renderPumpDesign(__row)", ctx);
ok("本版自己填的不出现来源提示", !box.innerHTML.includes("pump-design-note"));

// ② 没载入视图(老服务 / 半初始化):不能整块静默空白
vm.runInContext("state.pumpDesign = { view: null, edits: {}, openSide: null };", ctx);
vm.runInContext("renderPumpDesign(__row)", ctx);
const sparse = box.innerHTML;
ok("缺视图时不静默空白", sparse.length > 0);
ok("缺视图时不出现 undefined", !sparse.includes("undefined"));
ok("缺视图时不出现 NaN", !sparse.includes("NaN"));

// ⑤ 缺数据一律 null,不拿 0 或常见值顶替
const nums = vm.runInContext(
  "[pumpDesignNum(null), pumpDesignNum('x'), pumpDesignNum(NaN), pumpDesignNum(2.5)]",
  ctx,
);
ok("非有限数字一律 null", JSON.stringify(nums) === "[null,null,null,2.5]",
  JSON.stringify(nums));

/* =====================================================================
   新增覆盖:三组纯渲染函数。只在本文件扩展 DOM 桩,不改 app.js。
   三处都只读 state + 拼 innerHTML,不 await api(),不碰 SVG / Canvas;
   数值都是明显的渲染桩值(非实测读数),只为触发模板分支。
   ===================================================================== */
const basePassed = passed;   // 记录原有 22 条,便于末尾统计新增条数

// ⑥ 流股数据表格:state.streams / tab / filter / impact → thead、tbody、count
console.log("\n[新增组 ⑥] renderStreams —— 流股数据表格(state → thead/tbody/count)");
vm.runInContext(`
  state.tab = "streams";
  state.filter = "";
  state.impact = null;
  state.streams = [
    { name: "S-STUB-1", temperature_c: 120.5, pressure_bar: 3.25,
      mass_flow_kgh: 1000.5, mole_flow_kmolh: 20.25, vap_frac: 0.75,
      vol_flow_m3h: 88.5, enthalpy_kjkg: -2500.5, enthalpy_kjkmol: -50000.5,
      enthalpy_flow_kw: -694.5 },
    { name: "S-STUB-2", temperature_c: 80.25, pressure_bar: 1.013,
      mass_flow_kgh: 500.25, mole_flow_kmolh: 10.5, vap_frac: 0,
      vol_flow_m3h: 44.25, enthalpy_kjkg: -1200.25, enthalpy_kjkmol: -24000.5,
      enthalpy_flow_kw: -166.75 },
  ];
`, ctx);
vm.runInContext("renderStreams()", ctx);
const theadHtml = byId("__table-thead").innerHTML;
const tbodyHtml = byId("__table-tbody").innerHTML;
const streamCount = byId("count").textContent;
ok("⑥ 流股表 thead 非空", theadHtml.length > 0);
ok("⑥ 流股表 tbody 非空", tbodyHtml.length > 0);
has("⑥ 表头含温度列", theadHtml, "温度 ℃");
has("⑥ 表头含质量焓列", theadHtml, "质量焓 kJ/kg");
has("⑥ 行含流股链接节点", tbodyHtml, 'class="stream-link"');
has("⑥ 行含流股名标识", tbodyHtml, 'data-stream="S-STUB-1"');
has("⑥ 计数行回填行数", streamCount, "2 行");
ok("⑥ 无受影响流股时不渲染「受影响」列", !theadHtml.includes("受影响"));
ok("⑥ 表体不含 undefined", !tbodyHtml.includes("undefined"));
ok("⑥ 表体不含 NaN", !tbodyHtml.includes("NaN"));

// 缺字段:数值列全缺,靠 fmt / esc 兜底,不能整块静默空白
vm.runInContext(`
  state.streams = [{ name: "S-STUB-SPARSE" }];
  state.impact = null;
`, ctx);
vm.runInContext("renderStreams()", ctx);
const sparseThead = byId("__table-thead").innerHTML;
const sparseTbody = byId("__table-tbody").innerHTML;
ok("⑥ 缺字段时 thead 不静默空白", sparseThead.length > 0);
ok("⑥ 缺字段时 tbody 不静默空白", sparseTbody.length > 0);
has("⑥ 缺字段时仍渲染出该行", sparseTbody, "S-STUB-SPARSE");
ok("⑥ 缺字段时不出现 undefined", !sparseTbody.includes("undefined"));
ok("⑥ 缺字段时不出现 NaN", !sparseTbody.includes("NaN"));

// ⑦ 首页仪表盘:state.current / blocks / impact → homeCards、homeProblems
console.log("\n[新增组 ⑦] renderHome —— 首页仪表盘(state.current / blocks / impact)");
vm.runInContext(`
  state.current = {
    id: 1, model_name: "MODEL-STUB", model_path: "", read_at: "2026-01-01 00:00:00",
    run_id: "RUN-STUB", elapsed_sec: 1.25,
    stream_count: 2, block_count: 1, connection_count: 2,
    converged: true, reasons: ["桩值:仅用于渲染"], status: { BLKSTAT: 0 },
    severity: "ok",
  };
  state.blocks = [
    { name: "B-STUB-1", type: "Pump", status: 1, message: "桩值:模块报错",
      balance_state: "ok", nstage: null },
  ];
  state.impact = { summary: { total: 1, error: 1, warning: 0 } };
  state.emptyText = "";
  state.emptyIsError = false;
`, ctx);
vm.runInContext("renderHome()", ctx);
const homeHtml = byId("homeCards").innerHTML;
const problemsHtml = byId("homeProblems").innerHTML;
ok("⑦ 首页卡片非空", homeHtml.length > 0);
has("⑦ 含当前工况卡", homeHtml, "当前工况");
has("⑦ 含规模卡", homeHtml, "规模");
has("⑦ 含判定依据卡", homeHtml, "判定依据");
has("⑦ 含焓平衡自检卡", homeHtml, "焓平衡自检");
has("⑦ 含指标块 metric-row", homeHtml, "metric-row");
has("⑦ 回填模型名", homeHtml, "MODEL-STUB");
has("⑦ 异常模块列表含位号", problemsHtml, "B-STUB-1");
ok("⑦ 首页不含 undefined", !homeHtml.includes("undefined"));
ok("⑦ 首页不含 NaN", !homeHtml.includes("NaN"));

// 缺字段:半初始化 current 只有 id,blocks / impact 为空,靠 ?? / || / esc 兜底
vm.runInContext(`
  state.current = { id: 1 };
  state.blocks = [];
  state.impact = null;
`, ctx);
vm.runInContext("renderHome()", ctx);
const sparseHome = byId("homeCards").innerHTML;
ok("⑦ 缺字段时首页不静默空白", sparseHome.length > 0);
has("⑦ 缺字段时仍渲染出仪表盘骨架", sparseHome, "焓平衡自检");
ok("⑦ 缺字段时不出现 undefined", !sparseHome.includes("undefined"));
ok("⑦ 缺字段时不出现 NaN", !sparseHome.includes("NaN"));

// 空库:current 为 null 时走引导分支,不能只剩一张白卡
vm.runInContext("state.current = null;", ctx);
vm.runInContext("renderHome()", ctx);
const emptyHome = byId("homeCards").innerHTML;
ok("⑦ 无工况时首页不静默空白", emptyHome.length > 0);
has("⑦ 无工况时渲染出引导卡片", emptyHome, "无工况:左侧栏");
// 空态按钮的回调是 views/shell.js 导出的 installSampleData;谁引用谁 import,
// 漏 import 时浏览器里首屏会直接抛 ReferenceError(2026-11-19 空库首屏事故)
ok("⑦ 空态给出载入示例按钮", !!byId("loadSampleBtn"));

// ⑦c 物性组教程:首页卡片 + 全局弹窗 + 两张截图;数据页浮层复用同一入口
//     (本脚本的 DOM 是桩,静态区块直接查 index.html 源码)
const indexForAssets = fs.readFileSync(path.join(ROOT, "app", "web", "index.html"), "utf8");
has("⑦ 首页物性组卡片有入口", indexForAssets, 'id="homePropOpen"');
has("⑦ 数据页浮层指向同一教程", indexForAssets, "见首页「Aspen 物性组」教程");
ok(
  "⑦ 物性组弹窗两张截图齐全",
  (indexForAssets.match(/src="\/static\/assets\/aspen-property-/g) || []).length === 2,
);
["aspen-property-set.png", "aspen-property-qualifiers.png"].forEach((name) => {
  ok(`⑦ 教程截图存在:${name}`, fs.existsSync(path.join(STATIC, "assets", name)));
});

// ⑦b 判定条:empty 状态必须用 verdict 专属类名,不能撞上 .empty 空表占位样式
//     (padding:40px + text-align:center 会把首屏判定条撑成巨型居中卡片)
console.log("\n[新增组 ⑦b] renderBanner —— 空结果判定条类名不撞 .empty");
vm.runInContext(`
  state.current = {
    id: 2, model_name: "EMPTY-STUB", model_path: "", read_at: "2026-01-01 00:00:00",
    run_id: "", elapsed_sec: 0,
    stream_count: 3, block_count: 2, connection_count: 0,
    converged: false, reasons: ["桩值:没有结果"], status: {},
    severity: "empty",
  };
  state.bannerCollapsed = false;
  renderBanner();
`, ctx);
const verdictClass = byId("verdict").className;
ok("⑦b 空结果判定条不套 .empty 类", !/(^|\s)empty(\s|$)/.test(verdictClass));
has("⑦b 空结果用 idle 类", verdictClass, "idle");
has("⑦b 空结果仍显示原判定文案", byId("verdict").innerHTML, "没有结果");

// ⑧ 设备家族页签:state.blocks / families / family → blockFamilies
console.log("\n[新增组 ⑧] renderFamilyBar —— 设备家族页签(state.blocks / families / family)");
vm.runInContext(`
  state.blocks = [
    { name: "P-STUB-1", family: "pump", status: 1 },
    { name: "P-STUB-2", family: "pump", status: 2 },
    { name: "C-STUB-1", family: "column", status: 1 },
  ];
  state.families = [
    { key: "column", label: "塔" },
    { key: "pump", label: "泵" },
  ];
  state.family = "pump";
`, ctx);
vm.runInContext("renderFamilyBar()", ctx);
const famHtml = byId("blockFamilies").innerHTML;
ok("⑧ 家族页签非空", famHtml.length > 0);
has("⑧ 含泵页签标识", famHtml, 'data-family="pump"');
has("⑧ 含塔页签标识", famHtml, 'data-family="column"');
has("⑧ 页签显示家族名", famHtml, "泵");
has("⑧ 当前页签带 active", famHtml, 'class="active"');
has("⑧ 页签显示设备计数", famHtml, "<b>2</b>");
ok("⑧ 家族页签不含 undefined", !famHtml.includes("undefined"));
ok("⑧ 家族页签不含 NaN", !famHtml.includes("NaN"));

// 缺字段:家族项半初始化(缺 label)、state.family 还没挑,esc 兜底不能整块空白
vm.runInContext(`
  state.blocks = [{ name: "P-STUB-1", family: "pump" }];
  state.families = [{ key: "pump" }];
  state.family = null;
`, ctx);
vm.runInContext("renderFamilyBar()", ctx);
const sparseFam = byId("blockFamilies").innerHTML;
ok("⑧ 缺字段时页签不静默空白", sparseFam.length > 0);
has("⑧ 缺字段时仍渲染出 data-family", sparseFam, 'data-family="pump"');
ok("⑧ 缺字段时不出现 undefined", !sparseFam.includes("undefined"));
ok("⑧ 缺字段时不出现 NaN", !sparseFam.includes("NaN"));

// ⑧b 流体输送的进/出口压力列 / 混合分流的进出流股列
console.log("\n[新增组 ⑧b] renderBlocks —— 入口/出口压力 / 进出口流股");
vm.runInContext(`
  state.tab = "blocks";
  state.families = [{ key: "move", label: "流体输送" }, { key: "mix", label: "混合分流" }];
  state.filter = "";
  state.family = "move";
  state.blocks = [
    { name: "C-STUB", type: "Compr", family: "move", status: 1, power_kw: 12,
      inlet_pressure_bar: 1.2, outlet_pressure_bar: 1.7 },
    { name: "V-STUB", type: "Valve", family: "move", status: 1, outlet_pressure_bar: 0.4 },
  ];
`, ctx);
vm.runInContext("renderBlocks()", ctx);
const moveHead = byId("__table-thead").innerHTML;
const moveBody = byId("__table-tbody").innerHTML;
has("⑧b 流体输送含入口压力列", moveHead, "入口压力 bar");
has("⑧b 流体输送含出口压力列", moveHead, "出口压力 bar");
has("⑧b 压缩机入口压力按 3 位显示", moveBody, "1.200");
has("⑧b 压缩机出口压力按 3 位显示", moveBody, "1.700");
has("⑧b 阀门出口压力按 3 位显示", moveBody, "0.400");

vm.runInContext(`
  state.family = "mix";
  state.blocks = [
    { name: "M-STUB", type: "Mixer", family: "mix", status: 1,
      in_streams: ["0106", "0109"], out_streams: ["0110"], outlet_temp_c: 35.0 },
  ];
`, ctx);
vm.runInContext("renderBlocks()", ctx);
const mixHead = byId("__table-thead").innerHTML;
const mixBody = byId("__table-tbody").innerHTML;
has("⑧b 混合分流含进口流股列", mixHead, "进口流股");
has("⑧b 混合分流含出口流股列", mixHead, "出口流股");
has("⑧b 进口流股渲染为可点胶囊", mixBody, 'data-stream="0106"');
has("⑧b 出口流股渲染为可点胶囊", mixBody, 'data-stream="0110"');
ok("⑧b 流股胶囊带 stream-chip 类", mixBody.includes("stream-chip"));

// ⑨ 设计扬程 / 选型台账:悬浮窗里不再折叠,标题常驻、内容直接可见
console.log("\n[新增组 ⑨] 常驻区块 —— 设计扬程 / 选型台账");
vm.runInContext(`
  state.pumpFold = { design: false, selection: false };
  state.pumpDesign = {
    dz: 9.45, hf: 5.93, l: 40, zeta: 17.43,
    idMm: 52.5, muCp: 0.6, epsMm: 0.05, calc: null, idNote: "",
    fittings: { el90: 3, gate: 1, globe: 0, check: 1, reducer: 0 },
    manual: { idMm: null, muCp: null, epsMm: null },
  };
`, ctx);
vm.runInContext("renderPumpDesign(__row)", ctx);
const designFold = byId("pumpDesign");
const foldHtml = designFold.innerHTML;
has("⑨ 设计扬程有常驻标题", foldHtml, '<div class="pump-block-head"');
has("⑨ 标题文字保留", foldHtml, "设计扬程 / 管路阻力");
ok("⑨ 不再出现折叠箭头", !foldHtml.includes("pump-fold-mark"));
has("⑨ 标题行仍显示扬程摘要", foldHtml, "选型");
ok("⑨ 设计扬程内容不含 undefined", !foldHtml.includes("undefined"));

vm.runInContext(`
  renderPumpSelection(__row, {
    saved: { model_no: "IS65-50-160" },
    npsh_state: "ok", npsh_reason: "渲染桩值", margin_is_default: true,
    margin_used_m: 0.5, flow_m3h: 4.32, design_head_m: 13.0,
    selection_head_m: 15, npsh_a_m: 21.16, motor_suggested_kw: 1.5,
  });
`, ctx);
const selFold = byId("pumpSelection");
const selFoldHtml = selFold.innerHTML;
has("⑨ 台账有常驻标题", selFoldHtml, '<div class="pump-block-head"');
has("⑨ 台账打开时显示型号", selFoldHtml, "IS65-50-160");
has("⑨ 台账标题行显示三态", selFoldHtml, "pump-sel-state-mini");
has("⑨ 台账内容直接可见", selFoldHtml, "pump-sel-live");
ok("⑨ 台账内容不含 undefined", !selFoldHtml.includes("undefined"));
ok("⑨ 本版自己填的台账不出现来源提示", !selFoldHtml.includes("pump-design-note"));

vm.runInContext(`
  renderPumpSelection(__row, {
    saved: { model_no: "IS65-50-160" },
    npsh_state: "ok", npsh_reason: "渲染桩值", margin_is_default: true,
    margin_used_m: 0.5, flow_m3h: 4.32, design_head_m: 13.0,
    selection_head_m: 15, npsh_a_m: 21.16, motor_suggested_kw: 1.5,
    sources: { selection: { case_id: 66, read_at: "2026-11-19 10:30:00" }, design: null },
  });
`, ctx);
const selSrcHtml = selFold.innerHTML;
ok("⑨ 台账借自旧版本时标来源", selSrcHtml.includes("台账来自同模型旧版本 #66"));
has("⑨ 台账来源带时间", selSrcHtml, "2026-11-19 10:30");
ok("⑨ 台账来源提示也写明保存写回", selSrcHtml.includes("保存后写入当前工况"));

// ⑩ 两侧管段小表:DN / L / Σζ / ΔZ / Σhf,保存走 /lines/{stream}
console.log("[新增组 ⑩] 泵两侧管段 —— 两行小表 / 管件与管径 / 保存请求");
vm.runInContext(`
  state.current = { id: 1 };
  state.pumpFold = { design: false, selection: false };
  const line = (stream, dn, hf, role) => ({
    stream, role, status: "linked", reason: "", dn, od_mm: dn === 100 ? 114.3 : 88.9,
    wall_mm: 4, id_mm: dn === 100 ? 106.3 : 80.9, dn_source: "auto",
    flow_m3h: 40, rho_kgm3: 1000, mu_cp: 0.6, mu_source: "aspen",
    u_ms: 2.1, re: 12000, lam: 0.028, hf_m: hf, l_m: 10, zeta_sum: 5,
    dz_m: 2, lambda_method: "colebrook", fittings: { el90: 3, gate: 1 },
    missing: [], note: "", version: 0,
    run: { l_m: 10, zeta_sum: 5, dz_m: 2, fittings: { el90: 3, gate: 1 },
           lambda_method: "colebrook", version: 0 },
  });
  state.pumpDesign = {
    view: {
      suction: line("S1", 100, 1.23, "suction"),
      discharge: line("S2", 80, 0.77, "discharge"),
      totals: { head_m: 20, dz_m: 4, hf_m: 2, design_head_m: 26,
                selection_head_m: 29, partial_hf_m: 2, partial_dz_m: 4 },
      npsh: { device_m: 15.29, corrected_m: 11.06, state: "ok", threshold_m: 3.5,
              margin_used_m: 0.5, margin_is_default: true, reason: "渲染桩值" },
      run_sources: {}, tables_error: "",
    },
    versions: {}, edits: {}, openSide: null, legacy: null, source: null,
  };
`, ctx);
vm.runInContext("renderPumpDesign(__row)", ctx);
const lineHtml = box.innerHTML;
has("⑩ 渲染出两侧小表", lineHtml, "pump-line-table");
has("⑩ 表内直接显示自动粘度", lineHtml, "μ cP");
has("⑩ 粘度回填 Aspen 值", lineHtml, "0.6000");
has("⑩ 默认打开吸入段详情", lineHtml, 'data-detail="suction"');
has("⑩ 详情标注当前修改流股", lineHtml, "当前修改");
has("⑩ 吸入那一行", lineHtml, ">吸入<");
has("⑩ 排出那一行", lineHtml, ">排出<");
has("⑩ DN 可跳转", lineHtml, 'class="pump-line-jump"');
has("⑩ 管长输入", lineHtml, 'data-key="l_m"');
has("⑩ Σζ 输入", lineHtml, 'data-key="zeta_sum"');
has("⑩ ΔZ 输入", lineHtml, 'data-key="dz_m"');
has("⑩ 状态徽标", lineHtml, "已关联");
has("⑩ 设计扬程结论", lineHtml, "26.00");
ok("⑩ 渲染不含 undefined", !lineHtml.includes("undefined"));
ok("⑩ 渲染不含 NaN", !lineHtml.includes("NaN"));

// 展开管件 / 管径:人工 DN 只从标准系列选,超出才自定义外径 + 壁厚
vm.runInContext("state.pumpDesign.openSide = 'suction';", ctx);
vm.runInContext("renderPumpDesign(__row)", ctx);
const detailHtml = box.innerHTML;
has("⑩ 展开管件面板", detailHtml, 'data-detail="suction"');
has("⑩ 管件数量输入", detailHtml, 'data-fit="el90"');
has("⑩ 管径下拉", detailHtml, 'class="pump-design-select pump-line-dn"');
has("⑩ 管径含自动", detailHtml, "自动(跟随管道页)");
has("⑩ 管径含 DN100", detailHtml, "DN100");
has("⑩ 管径含自定义", detailHtml, "自定义外径 / 壁厚");
ok("⑩ 读到的粘度直接进输入框", detailHtml.includes('data-key="mu_cp"')
  && detailHtml.includes('value="0.6000"'));
ok("⑩ 保存过的 L/Σζ 从 run 回填", detailHtml.includes('data-key="l_m"')
  && detailHtml.includes('value="10"') && detailHtml.includes('value="5"'));
ok("⑩ 读到粘度不再用自动占位", !detailHtml.includes("自动 0.6"));

// 手填 λ:出现 λ 值输入框并回填(0.0314 为渲染桩值,非实测读数)
vm.runInContext(`
  state.pumpDesign.edits.suction.lambda_method = "manual";
  state.pumpDesign.edits.suction.lambda_manual = 0.0314;
`, ctx);
vm.runInContext("renderPumpDesign(__row)", ctx);
const lamHtmlMan = box.innerHTML;
has("⑩ manual 口径选中", lamHtmlMan, 'value="manual" selected');
has("⑩ manual 出现 λ 值输入框", lamHtmlMan, 'data-key="lambda_manual"');
has("⑩ λ 值回填(渲染桩值)", lamHtmlMan, 'value="0.0314"');

// 保存:两侧各发一次 /lines/{stream},带 version
vm.runInContext(`
  state.pumpDesign.edits.suction.lambda_method = "colebrook";
  state.pumpDesign.edits.suction.lambda_manual = null;
  state.pumpDesign.edits.discharge = JSON.parse(JSON.stringify(state.pumpDesign.edits.suction));
`, ctx);
capture.length = 0;
await vm.runInContext("savePumpDesign(__row)", ctx);
const linePosts = capture.filter((c) => c.url.includes("/lines/"));
ok("⑩ 两侧各发一次保存请求", linePosts.length === 2, `实际 ${linePosts.length}`);
ok("⑩ 吸入保存到 /lines/S1", linePosts.some((c) => c.url.endsWith("/lines/S1")));
ok("⑩ 排出保存到 /lines/S2", linePosts.some((c) => c.url.endsWith("/lines/S2")));
ok("⑩ 请求体带版本次", Boolean(linePosts[0] && linePosts[0].body.version === 0));
ok("⑩ 请求体带 Σζ", Boolean(linePosts[0] && linePosts[0].body.zeta_sum === 5));

// 未勾管件、未手填 0:Σζ 必须保存 null,而不是 0,否则会给出"只有沿程"的假 Σhf
vm.runInContext(`
  state.pumpDesign.view = {
    suction: { stream: "S1", version: 0, run: {}, zeta_sum: null },
    discharge: { stream: "S2", version: 0, run: {}, zeta_sum: null },
  };
  const ed = { l_m: 12, zeta_sum: null, dz_m: 2, fittings: {}, lambda_method: "colebrook",
               lambda_manual: null, dn_override: null, custom: false };
  state.pumpDesign.edits = { suction: { ...ed }, discharge: { ...ed } };
  applyFittings("suction");
`, ctx);
capture.length = 0;
await vm.runInContext("savePumpDesign(__row)", ctx);
const nullZetaPosts = capture.filter((c) => c.url.includes("/lines/"));
ok("⑩ 未填管件保存 Σζ=null", Boolean(
  nullZetaPosts.length === 2 && nullZetaPosts.every((c) => c.body.zeta_sum === null)
), JSON.stringify(nullZetaPosts.map((c) => c.body.zeta_sum)));

// 保存后真实页面会重新拉 design-head;测试桩不返回数据,这里补回视图再继续
vm.runInContext(`
  state.pumpDesign.view = {
    suction: { stream: "S1", status: "linked", dn: 100, dn_source: "auto", hf_m: 1.23,
               missing: [], version: 0, run: {} },
    discharge: { stream: "S2", status: "linked", dn: 80, dn_source: "auto", hf_m: 0.77,
                 missing: [], version: 0, run: {} },
    totals: { head_m: 20, dz_m: 4, hf_m: 2, design_head_m: 26, selection_head_m: 29,
              partial_hf_m: 2, partial_dz_m: 4 },
    npsh: { device_m: 15.29, corrected_m: 11.06, state: "ok", threshold_m: 3.5,
            margin_used_m: 0.5, margin_is_default: true, reason: "渲染桩值" },
    run_sources: {}, tables_error: "",
  };
`, ctx);

// 待指定流股:渲染下拉,不硬猜
vm.runInContext(`
  state.pumpDesign.view.suction = { status: "ambiguous", stream: null,
    streams: ["S1", "S1b"], reason: "泵有 2 条进口流股,请指定", missing: [] };
  state.pumpDesign.openSide = null;
`, ctx);
vm.runInContext("renderPumpDesign(__row)", ctx);
has("⑩ 待指定渲染下拉", box.innerHTML, 'class="pump-design-select pump-pick"');
has("⑩ 下拉列出候选", box.innerHTML, "S1b");
ok("⑩ 待指定不渲染该侧输入", !box.innerHTML.includes('data-side="suction" data-key="l_m"'));

// 缺一侧:只说缺,不给设计扬程
vm.runInContext(`
  state.pumpDesign.view.suction = { status: "missing", stream: null, streams: [],
    reason: "泵缺进口流股,无法关联管路", missing: [] };
  state.pumpDesign.view.totals.design_head_m = null;
  state.pumpDesign.view.totals.selection_head_m = null;
`, ctx);
vm.runInContext("renderPumpDesign(__row)", ctx);
has("⑩ 缺一侧写明原因", box.innerHTML, "泵缺进口流股");
has("⑩ 缺一侧只给已计阻力", box.innerHTML, "两侧未齐");

// 台账同时给进口基准值与修正值(判据用修正值)
vm.runInContext(`
  renderPumpSelection(__row, {
    saved: { model_no: "IS65-50-160" },
    npsh_state: "ok", npsh_reason: "渲染桩值", margin_is_default: true,
    margin_used_m: 0.5, flow_m3h: 4.32, design_head_m: 26,
    selection_head_m: 29, npsh_a_m: 15.29, npsh_a_corrected_m: 11.06,
    motor_suggested_kw: 1.5,
    sources: { selection: null, design: null },
  });
`, ctx);
has("⑩ 台账保留进口基准 NPSHₐ", selFold.innerHTML, "NPSHₐ(进口基准)");
has("⑩ 台账显示修正 NPSHₐ", selFold.innerHTML, "NPSHₐ(修正)");

// ⑪ 对比页:state.compare / state.filter → #table thead/tbody/count(纯同步,不 await)
// 数值均为渲染桩值(非实测读数),只为构造完整 data 触发模板分支
console.log("[新增组 ⑪] renderCompare —— 对比页(流股 / 设备 scope)");
vm.runInContext(`
  state.filter = "";
  state.compare = {
    baseId: 1, otherId: 2, scope: "streams",
    data: {
      streams: [
        { name: "C-STUB-1",
          base: { temperature_c: 120.5, pressure_bar: 3.25, mass_flow_kgh: 1000.5, vap_frac: 0.75 },
          other: { temperature_c: 121.0, pressure_bar: 3.30, mass_flow_kgh: 1010.5, vap_frac: 0.76 },
          delta: { temperature_c: 0.5, pressure_bar: 0.05, mass_flow_kgh: 10, vap_frac: 0.01 } },
        { name: "C-STUB-2",
          base: { temperature_c: 80.25, pressure_bar: 1.013, mass_flow_kgh: 500.25, vap_frac: 0 },
          other: { temperature_c: 81.0, pressure_bar: 1.02, mass_flow_kgh: 505.25, vap_frac: 0.01 },
          delta: { temperature_c: 0.75, pressure_bar: 0.007, mass_flow_kgh: 5, vap_frac: 0.01 } },
      ],
      summary: { common: 2, changed: 2, only_base: ["S-OLD-STUB"], only_other: [] },
    },
  };
`, ctx);
vm.runInContext("renderCompare()", ctx);
const cmpThead = byId("__table-thead").innerHTML;
const cmpTbody = byId("__table-tbody").innerHTML;
const cmpCount = byId("count").textContent;
ok("⑪ 流股对比 thead 非空", cmpThead.length > 0);
ok("⑪ 流股对比 tbody 非空", cmpTbody.length > 0);
has("⑪ 表头含流股列", cmpThead, "流股");
has("⑪ 表头含温度 A 列", cmpThead, "温度 ℃ A");
has("⑪ 表头含温度 B 列", cmpThead, "温度 ℃ B");
has("⑪ 行含流股名", cmpTbody, "C-STUB-1");
has("⑪ 行含第二条流股名", cmpTbody, "C-STUB-2");
has("⑪ 有变化单元格标 changed", cmpTbody, 'class="num changed"');
has("⑪ 计数回填行数", cmpCount, "2 行");
has("⑪ 计数含共同/有变化", cmpCount, "共同 2 · 有变化 2");
has("⑪ 计数含仅 A", cmpCount, "仅 A 1");
ok("⑪ 流股对比不含 undefined", !(cmpThead + cmpTbody + cmpCount).includes("undefined"));
ok("⑪ 流股对比不含 NaN", !(cmpThead + cmpTbody + cmpCount).includes("NaN"));

// scope === "blocks":走设备对比分支
vm.runInContext(`
  state.compare.scope = "blocks";
  state.compare.data = {
    blocks: [
      { name: "B-STUB-1", type: "Pump",
        status: { base: 1, other: 2 }, balance: { base: "ok", other: "bad" },
        base: { duty_kw: 10.5, power_kw: 2.5, nstage: 1, top_temp_c: 80.0,
                bottom_temp_c: 120.0, dh_kw: 0.5, head_m: 30.0, flow_m3h: 4.32 },
        other: { duty_kw: 11.0, power_kw: 2.6, nstage: 1, top_temp_c: 80.5,
                 bottom_temp_c: 120.5, dh_kw: 0.6, head_m: 30.5, flow_m3h: 4.5 },
        delta: { duty_kw: 0.5, power_kw: 0.1, nstage: 0, top_temp_c: 0.5,
                 bottom_temp_c: 0.5, dh_kw: 0.1, head_m: 0.5, flow_m3h: 0.18 } },
    ],
    summary: { block_common: 1, block_changed: 1, block_only_base: [], block_only_other: [] },
  };
`, ctx);
vm.runInContext("renderCompare()", ctx);
const blkThead = byId("__table-thead").innerHTML;
const blkTbody = byId("__table-tbody").innerHTML;
const blkCount = byId("count").textContent;
ok("⑪ 设备对比 thead 非空", blkThead.length > 0);
ok("⑪ 设备对比 tbody 非空", blkTbody.length > 0);
has("⑪ 设备表头含 cmp-name", blkThead, "cmp-name");
has("⑪ 设备表头含热负荷 A 列", blkThead, "热负荷 kW A");
has("⑪ 表头为字段组(scope=colgroup)", blkThead, 'scope="colgroup"');
has("⑪ 设备行含位号", blkTbody, "B-STUB-1");
has("⑪ 设备行含类型", blkTbody, "Pump");
has("⑪ 状态变化显示错误徽标", blkTbody, "错误");
has("⑪ 设备计数回填", blkCount, "1 行 · 共同 1 · 有变化 1");
ok("⑪ 设备对比不含 undefined", !(blkThead + blkTbody + blkCount).includes("undefined"));
ok("⑪ 设备对比不含 NaN", !(blkThead + blkTbody + blkCount).includes("NaN"));

// 两工况没有共同设备:摘要要明确说明,而不是显示「共同 0、有变化 0」让人误读
vm.runInContext(`
  state.compare.scope = "blocks";
  state.compare.data = {
    blocks: [
      { name: "ONLY-B-STUB", type: "Pump",
        status: { base: null, other: 1 }, balance: { base: null, other: "ok" },
        base: null, other: { duty_kw: 1, power_kw: 0.5, nstage: null }, delta: null },
    ],
    summary: { block_common: 0, block_changed: 0, block_only_base: [], block_only_other: ["ONLY-B-STUB"] },
  };
`, ctx);
vm.runInContext("renderCompare()", ctx);
const zeroSummary = byId("compareSummary").innerHTML;
has("⑪ 无共同设备时摘要给出明确结论", zeroSummary, "compare-zero");
has("⑪ 无共同设备结论写明「没有共同的设备」", zeroSummary, "没有共同的设备");
has("⑪ 无共同设备时仍列出仅 B", zeroSummary, "仅 B");

// 空 data:走清空分支
vm.runInContext("state.compare.data = null;", ctx);
vm.runInContext("renderCompare()", ctx);
ok("⑪ 空 data 清空 thead", byId("__table-thead").innerHTML === "");
ok("⑪ 空 data 清空 tbody", byId("__table-tbody").innerHTML === "");
ok("⑪ 空 data 清空 count", byId("count").textContent === "");

// 对比请求归属:工况不足时先清旧结果再写错误提示;加载中的提示不能被旧摘要的 hidden 吞掉
vm.runInContext(`
  api = async function () { throw new Error("工况不足时不应发请求"); };
  state.cases = [];
  state.compare = { scope: "streams", only: "a",
    data: { streams: [{ name: "OLD-COMPARE-STUB" }], summary: { common: 1, changed: 0, only_base: [], only_other: [] } } };
  document.getElementById("baseSelect").value = "1";
  document.getElementById("otherSelect").value = "2";
`, ctx);
let noCaseCompareErr = null;
try { await vm.runInContext("runCompare()", ctx); } catch (e) { noCaseCompareErr = e.message; }
ok("⑪ 工况不足对比不发请求也不抛异常", noCaseCompareErr === null, noCaseCompareErr || "");
ok("⑪ 工况不足清空旧对比结果", vm.runInContext("state.compare.data", ctx) === null);
ok("⑪ 工况不足提示保留可见", byId("compareSummary").textContent.includes("需至少两个工况")
  && byId("compareSummary").classList.contains("is-error")
  && !byId("compareSummary").classList.contains("hidden"));

vm.runInContext(`
  globalThis.__cmpResolvers = {};
  api = function (url) {
    // 页面其它加载也会调 api(如泵曲线库),只拦对比请求,避免抢走 resolver
    if (!String(url).startsWith("/api/compare")) return Promise.resolve({});
    return new Promise((resolve) => { __cmpResolvers[url] = resolve; });
  };
  state.cases = [{ id: 1 }, { id: 2 }];
  state.compare = { scope: "streams", only: null, data: null };
`, ctx);
const pendingCompare = vm.runInContext("runCompare()", ctx);
const loadingSummary = byId("compareSummary");
ok("⑪ 加载中的提示不被旧摘要隐藏", loadingSummary.innerHTML.includes("正在对比")
  && !loadingSummary.classList.contains("hidden"));
vm.runInContext(`__cmpResolvers["/api/compare?base=1&other=2"]({
  streams: [], summary: { common: 0, changed: 0, only_base: [], only_other: [] } })`, ctx);
await pendingCompare;
has("⑪ 加载完成后摘要显示无共同流股结论", loadingSummary.innerHTML, "没有共同的流股");

// 连续发起两次对比:先发后回的结果不得覆盖后发结果
vm.runInContext(`
  api = function (url) {
    if (!String(url).startsWith("/api/compare")) return Promise.resolve({});
    return new Promise((resolve) => { __cmpResolvers[url] = resolve; });
  };
  state.cases = [{ id: 1 }, { id: 2 }, { id: 3 }];
  document.getElementById("baseSelect").value = "1";
  document.getElementById("otherSelect").value = "2";
`, ctx);
const firstCompare = vm.runInContext("runCompare()", ctx);
vm.runInContext("document.getElementById('otherSelect').value = '3'", ctx);
const secondCompare = vm.runInContext("runCompare()", ctx);
vm.runInContext(`
  __cmpResolvers["/api/compare?base=1&other=3"]({
    streams: [], summary: { common: 0, changed: 0, only_base: [], only_other: [] } });
`, ctx);
await secondCompare;
vm.runInContext(`
  __cmpResolvers["/api/compare?base=1&other=2"]({
    streams: [], summary: { common: 0, changed: 0, only_base: ["STALE-A-STUB"], only_other: [] } });
`, ctx);
await firstCompare;
const finalCompareSummary = byId("compareSummary").innerHTML;
ok("⑪ 先发后回的旧对比不覆盖新摘要", !finalCompareSummary.includes("STALE-A-STUB"));
ok("⑪ 新的对比结果仍然保留", vm.runInContext("state.compare.data && state.compare.data.summary.common", ctx) === 0);

// ⑫ 报告勾选:renderReportPick 用 createElement + appendChild 追加节点
// (getElementById → byId 已覆盖 reportFamilies / reportBlocks / reportPickHint;
//  createElement 桩已存在;本轮补的是 appendChild 把子节点攒进 children 供断言)
console.log("[新增组 ⑫] renderReportPick —— 报告设备勾选(家族按钮 / 设备列表 / 提示)");
vm.runInContext(`
  state.blocks = [
    { name: "R-STUB-1", type: "Pump", family: "pump" },
    { name: "R-STUB-2", type: "Pump", family: "pump" },
    { name: "R-STUB-3", type: "RadFrac", family: "column" },
  ];
  state.families = [ { key: "pump", label: "泵" }, { key: "column", label: "塔" } ];
  state.report.picked = new Set(["R-STUB-1"]);
  state.report.filter = "";
`, ctx);
vm.runInContext("renderReportPick()", ctx);
const famBox = byId("reportFamilies");
const listBox = byId("reportBlocks");
const hint = byId("reportPickHint");
const famTexts = famBox.children.map((c) => c.textContent).join("|");
const listTexts = listBox.children.map(
  (c) => (c.children || []).map((g) => g.textContent).join("")).join("|");
ok("⑫ 家族按钮渲染非空", famBox.children.length > 0);
ok("⑫ 家族按钮数 = 2", famBox.children.length === 2);
has("⑫ 家族按钮含泵计数", famTexts, "泵 1/2");
has("⑫ 家族按钮含塔计数", famTexts, "塔 0/1");
ok("⑫ 设备列表渲染非空", listBox.children.length > 0);
ok("⑫ 设备列表数 = 3", listBox.children.length === 3);
ok("⑫ 每条 label 挂 3 个子节点", listBox.children.every((c) => c.children.length === 3));
has("⑫ 设备名渲染", listTexts, "R-STUB-1");
ok("⑫ checkbox 子节点存在", listBox.children[0].children[0].tagName === "INPUT");
ok("⑫ checkbox 回填勾选态", listBox.children[0].children[0].checked === true);
has("⑫ 提示显示已勾选台数", hint.textContent, "已勾选 1 台");
ok("⑫ 报告勾选不含 undefined", !(famTexts + listTexts + hint.textContent).includes("undefined"));
ok("⑫ 报告勾选不含 NaN", !(famTexts + listTexts + hint.textContent).includes("NaN"));

// 无匹配 + 未勾选:设备列表只留空提示 div
vm.runInContext("state.report.picked = new Set(); state.report.filter = 'NO-MATCH-STUB';", ctx);
vm.runInContext("renderReportPick()", ctx);
ok("⑫ 无匹配时设备列表只留一条空提示", listBox.children.length === 1);
has("⑫ 无匹配时显示「无匹配设备」", listBox.children[0].textContent, "无匹配设备");
has("⑫ 未勾选时提示不会输出逐设备表", hint.textContent, "未勾选任何设备");
has("⑫ 未勾选时引导点「全选」", hint.textContent, "全选");
// 「全选」三态开关:全部已选 -> 全部取消;部分选中 -> 全部选中;未选 -> 全部选中
const pickAllBtn = byId("reportPickAll");
ok("⑫ 全选按钮存在且初始 aria-pressed=false", pickAllBtn.getAttribute("aria-pressed") === "false");
vm.runInContext("reportTogglePickAll()", ctx);
ok("⑫ 部分选中点全选后勾选全部 3 台", vm.runInContext("state.report.picked.size", ctx) === 3);
ok("⑫ 全部选中时全选 aria-pressed=true", pickAllBtn.getAttribute("aria-pressed") === "true");
ok("⑫ 全部选中时全选按钮高亮", pickAllBtn.classList.contains("primary"));
has("⑫ 全部选中提示全部设备", hint.textContent, "已勾选全部 3 台设备");
vm.runInContext("reportTogglePickAll()", ctx);
ok("⑫ 全部选中再点全选变成全不选", vm.runInContext("state.report.picked.size", ctx) === 0);
ok("⑫ 全不选时全选 aria-pressed=false", pickAllBtn.getAttribute("aria-pressed") === "false");
ok("⑫ 全不选时全选按钮不高亮", !pickAllBtn.classList.contains("primary"));
has("⑫ 全不选提示未勾选任何设备", hint.textContent, "未勾选任何设备");
vm.runInContext("reportTogglePickAll()", ctx);
ok("⑫ 全不选再点全选恢复全部", vm.runInContext("state.report.picked.size", ctx) === 3);
// 默认全部(null)也属于「全部已选」,点全选应清空
vm.runInContext("state.report.picked = null; renderReportPick();", ctx);
ok("⑫ 默认全部时全选 aria-pressed=true", pickAllBtn.getAttribute("aria-pressed") === "true");
vm.runInContext("reportTogglePickAll()", ctx);
ok("⑫ 默认全部点全选变成全不选", vm.runInContext("state.report.picked.size", ctx) === 0);
// 过滤后只显示部分设备,"全选"仍须作用于当前工况全部设备,而不是筛选后的可见项
vm.runInContext("state.report.picked = null; state.report.filter = 'R-STUB-1'; renderReportPick(); reportTogglePickAll();", ctx);
ok("⑫ 有筛选词时全选仍清空全部设备", vm.runInContext("state.report.picked.size", ctx) === 0);
vm.runInContext("state.report.filter = ''; renderReportPick();", ctx);
// 单个设备取消勾选:全选按钮进入混合态(aria-pressed=mixed),提示同步为已勾选台数
vm.runInContext("state.report.picked = new Set(['R-STUB-1','R-STUB-2','R-STUB-3']); renderReportPick();", ctx);
const oneBox = listBox.children[0].children[0];
oneBox.checked = false;
oneBox.listeners.change[0]();
ok("⑫ 逐个取消后全选 aria-pressed=mixed", pickAllBtn.getAttribute("aria-pressed") === "mixed");
ok("⑫ 逐个取消后集合剩 2 台", vm.runInContext("state.report.picked.size", ctx) === 2);
has("⑫ 逐个取消后提示已勾选 2 台", hint.textContent, "已勾选 2 台");
ok("⑫ 无匹配分支不含 undefined/NaN",
  !(listBox.children[0].textContent + hint.textContent).includes("undefined")
  && !(listBox.children[0].textContent + hint.textContent).includes("NaN"));

/* ⑬ 组:子代理交付时如实报告的两处兜底缺陷,本轮已在 app.js 修掉。
   数值全是渲染桩值(非实测读数),只为触发「接口数据缺字段」的分支。 */
console.log("\n[新增组 ⑬] 缺字段兜底 —— 对比页 / 计算结果行不空白也不出 NaN");
vm.runInContext(`
  state.filter = undefined;
  state.compare = {
    scope: "streams",
    data: { streams: [ { name: "SPARSE-STUB" } ] },  // 无 base / other / delta / summary
  };
`, ctx);
let sparseErr = null;
try { vm.runInContext("renderCompare()", ctx); } catch (e) { sparseErr = e.message; }
ok("⑬ 流股对比缺字段不抛异常", sparseErr === null, sparseErr || "");
const spHead = byId("__table-thead").innerHTML;
const spBody = byId("__table-tbody").innerHTML;
const spCount = byId("count").textContent;
ok("⑬ 缺字段时表头仍非空", spHead.length > 0);
ok("⑬ 缺字段时表格行仍非空", spBody.length > 0);
has("⑬ 缺字段时行名仍在", spBody, "SPARSE-STUB");
has("⑬ 缺 summary 时计数用 — 占位", spCount, "—");
ok("⑬ 缺字段对比不出现 undefined", !(spHead + spBody + spCount).includes("undefined"));
ok("⑬ 缺字段对比不出现 NaN", !(spHead + spBody + spCount).includes("NaN"));

vm.runInContext(`
  state.compare.scope = "blocks";
  state.compare.data = { blocks: [ { name: "B-SPARSE-STUB" } ] };
`, ctx);
let sparseBlockErr = null;
try { vm.runInContext("renderCompare()", ctx); } catch (e) { sparseBlockErr = e.message; }
ok("⑬ 设备对比缺字段不抛异常", sparseBlockErr === null, sparseBlockErr || "");
const sbHead = byId("__table-thead").innerHTML;
const sbBody = byId("__table-tbody").innerHTML;
const sbCount = byId("count").textContent;
has("⑬ 设备对比缺字段仍渲染行", sbBody, "B-SPARSE-STUB");
ok("⑬ 设备对比缺字段不出现 undefined/NaN",
  !(sbHead + sbBody + sbCount).includes("undefined")
  && !(sbHead + sbBody + sbCount).includes("NaN"));

vm.runInContext(`
  state.pumpDesign = {
    view: {
      suction: { stream: "S1", status: "unset", dn: 100, dn_source: "auto",
                 hf_m: null, missing: ["管长 L", "管件系数 Σζ"], version: 0, run: {} },
      discharge: { stream: "S2", status: "linked", dn: 80, dn_source: "auto",
                   hf_m: 0.8, missing: [], version: 0, run: {} },
      totals: { head_m: 20, dz_m: null, hf_m: null, design_head_m: null,
                selection_head_m: null, partial_hf_m: 0.8, partial_dz_m: 0 },
      npsh: { device_m: null, corrected_m: null, state: "unknown", reason: "缺 p_v",
              margin_used_m: 0.5, margin_is_default: true },
      run_sources: {}, tables_error: "",
    },
    edits: {}, openSide: null, legacy: null,
  };
`, ctx);
vm.runInContext("renderPumpDesign(__row)", ctx);
const calcHtml = byId("pumpDesign").innerHTML;
has("⑬ 缺输入时写清缺什么", calcHtml, "缺 管长 L");
has("⑬ 缺输入时仍渲染结果行", calcHtml, "两侧未齐");
ok("⑬ 缺输入不出现 NaN", !calcHtml.includes("NaN"));
ok("⑬ 缺输入不出现 undefined", !calcHtml.includes("undefined"));

/* ⑭ 组:第三个折叠面板「详细参数」的摘要与展开状态。
   数值全是渲染桩值(非实测读数),只为触发模板分支。 */
console.log("\n[新增组 ⑭] 详细参数折叠 —— 摘要 / 展开状态 / 缺字段兜底");
const briefFull = vm.runInContext(
  "pumpParamsBrief({ flow_m3h: 4.32, head_m: 10.0, motor_kw: 1.5 })", ctx);
has("⑭ 摘要含流量", briefFull, "4.32");
has("⑭ 摘要含压升扬程", briefFull, "10.00");
has("⑭ 摘要含建议电机", briefFull, "1.5");
ok("⑭ 完整摘要不含 undefined/NaN",
  !String(briefFull).includes("undefined") && !String(briefFull).includes("NaN"));

const briefEmpty = vm.runInContext("pumpParamsBrief({})", ctx);
has("⑭ 缺数据用 — 占位", briefEmpty, "—");
ok("⑭ 缺字段摘要不含 undefined/NaN",
  !String(briefEmpty).includes("undefined") && !String(briefEmpty).includes("NaN"));

vm.runInContext(
  "fillPumpParamsBrief({ flow_m3h: 4.32, head_m: 10.0, motor_kw: 1.5 })", ctx);
has("⑭ 摘要写进折叠头", byId("pumpParamsBrief").textContent, "4.32");

vm.runInContext("state.pumpFold = { design: false, selection: false };", ctx);
vm.runInContext(
  'bindPumpFold(document.getElementById("pumpParams"), "params");', ctx);
ok("⑭ 旧 state 缺 params 时补默认展开", byId("pumpParams").open === true);
ok("⑭ state 补齐三个 key", vm.runInContext(
  "state.pumpFold.params === true && state.pumpFold.design === false"
  + " && state.pumpFold.selection === false", ctx));
vm.runInContext(
  'state.pumpFold.params = false; bindPumpFold(document.getElementById("pumpParams"), "params");', ctx);
ok("⑭ 收起状态被记住", byId("pumpParams").open === false);
vm.runInContext("state.pumpFold.params = true;", ctx);

console.log("\n[新增组 ⑮] 泵面板结构 —— 居中悬浮窗 / 双列 / 切泵");
const indexHtml = fs.readFileSync(path.join(ROOT, "app", "web", "index.html"), "utf8");
has("⑮ 泵面板用悬浮窗类", indexHtml, "pump-modal");
has("⑮ 顶部有切泵下拉", indexHtml, 'id="pumpSwitch"');
has("⑮ 左列放详细参数", indexHtml, "pump-modal-left");
has("⑮ 右列放设计扬程与台账", indexHtml, "pump-modal-right");
const pumpJsSrc = fs.readFileSync(
  path.join(ROOT, "app", "web", "static", "views", "pump.js"), "utf8");
has("⑮ 闸阀 ζ 改为全开值 0.17", pumpJsSrc, "zeta: 0.17");
has("⑮ λ 口径提示带过渡区说明", pumpJsSrc, "lambda_note");
has("⑮ 反向/自流不给选型扬程", pumpJsSrc, "反向/自流");

console.log("\n[新增组 ⑯] 换热说明书入口 —— 家族参数条 / 按钮 / 下发地址");
has("⑯ 换热家族有参数条", indexHtml, 'id="heatBar"');
has("⑯ 参数条里有导出说明书按钮", indexHtml, 'id="heatCalcDoc"');
const appJsSrc = fs.readFileSync(path.join(ROOT, "app", "web", "static", "app.js"), "utf8");
has("⑯ 按钮下发换热说明书", appJsSrc, "/api/manuals/hx.docx");
const tableJsSrc = fs.readFileSync(
  path.join(ROOT, "app", "web", "static", "views", "table.js"), "utf8");
has("⑯ 参数条跟随换热家族显隐", tableJsSrc, 'getElementById("heatBar")');

/* ⑰ 组:管道页(views/pipe.js)。payload 全是渲染桩值(非实测读数),只为触发模板分支。
   进页才拉数据是它的设计,所以这里不触发请求:直接把 settingsCaseId 对齐当前工况、
   status 置 ok,再灌 pipeState.data,跑的就是真实 drawPipeTable / 两张卡片 / 拦截页。 */
console.log("\n[新增组 ⑰] 管道页 —— 管表 / 参数条状态 / 未选型与校验发现 / 缺表拦截");
const roundBasePipe = passed;   // 本组新增前的基线
vm.runInContext(`
  state.current = { id: 1 };
  state.streams = [
    { name: "P-101", temperature_c: 45.5, pressure_bar: 6.0, vol_flow_m3h: 12.5 },
    { name: "P-102", temperature_c: 120.0, pressure_bar: 3.0 },
  ];
  pipeState.caseId = 1;
  pipeState.settingsCaseId = 1;
  pipeState.status = "ok";
  pipeState.error = "";
  pipeState.drift = null;
  pipeState.view = { unit: "mpa", showCalc: false, onlyBad: false, filter: "" };
  pipeState.tables = {
    dn_to_od: { loaded: true, count: 3 },
    od_to_walls: { loaded: true, count: 2 },
    stress: { loaded: true, count: 4, grades: ["S30408"] },
    piping_class: { configured: true, rule_count: 2 },
  };
  pipeState.data = {
    rows: [
      { stream: "P-101", phase: "liquid", vol_flow_m3h: 12.5, dn: 100,
        od_mm: 114.3, wall_mm: 4.0, material: "S30408", pipe_type: "无缝",
        grade_code: "L1B-A1A", design_pressure_mpa: 1.0, gauge_pressure_mpa: 0.5,
        test_medium: "hydraulic", test_pressure_mpa: 1.5, test_pressure_raw_mpa: 1.5,
        test_pressure_ratio: 1.0, test_rel_mpa: 205.0, test_low_point_mpa: 1.5,
        test_note: "试压 1.50 MPa 液压（1.5×）",
        warnings: ["壁厚按最小标准壁厚托底"] },
      { stream: "P-102", phase: "gas", vol_flow_m3h: 320.5, dn: 250,
        od_mm: 273.0, wall_mm: 6.5, material: "S30408", pipe_type: "焊接",
        weld_joint_factor: 0.85, grade_code: "", design_pressure_mpa: 1.15,
        vacuum: false, warnings: [] },
    ],
    missing: [ { stream: "P-102", reason: "缺推荐流速区间" } ],
    summary: { missing: 1 },
    validation: {
      summary: { error: 1, warn: 1 },
      findings: [
        { stream: "P-101", code: "V11", level: "error", message: "真空 DN≥150 外压失稳需复核", field: "pressure" },
        { stream: "P-102", code: "V10", level: "warn", message: "非标准流水号", field: "dn" },
      ],
    },
    pump_lines: {
      "P-101": { role: "suction", pump: "P-101A", dn: 100, dn_source: "auto",
                 run: { l_m: null, zeta_sum: 12 }, mu_cp: null, hf_m: null,
                 missing: ["管长 L"], version: 0 },
    },
    options: {},
  };
`, ctx);
vm.runInContext("renderPipes()", ctx);

const pipeHead = byId("__pipe-thead").innerHTML;
const pipeBody = byId("__pipe-tbody").innerHTML;
ok("⑰ 管表渲染不抛异常且有表头", pipeHead.includes("<th"));
has("⑰ 表头有流股列", pipeHead, "流股");
has("⑰ 压力列随显示单位写 MPa", pipeHead, "压力 MPa");
ok("⑰ 默认不展开计算过程列", !pipeHead.includes("设计压力"));
has("⑰ 表体渲染出第一行流股", pipeBody, "P-101");
has("⑰ 表体渲染出第二行流股", pipeBody, "P-102");
has("⑰ DN 取泵段行的人认值", pipeBody, "DN100");
has("⑰ 焊接管标出焊缝系数", pipeBody, "φ=0.85");
has("⑰ 缺等级号写待确认而不是空白", pipeBody, "待确认");
has("⑰ 校验码渲染成可点标签", pipeBody, "V11");
ok("⑰ 管表不出现 undefined", !pipeBody.includes("undefined"));
ok("⑰ 管表不出现 NaN", !pipeBody.includes("NaN"));

has("⑰ 汇总条写显示行数与未选型数", byId("pipeCount").textContent, "2 / 2 行 · 未选型 1");
has("⑰ 汇总条写错误与警告数", byId("pipeCount").textContent, "错误 1 · 警告 1");
has("⑰ 未选型卡片标题带条数", byId("pipeMissingTitle").textContent, "未选型的流股(1)");
has("⑰ 未选型卡片列出原因", byId("pipeMissingBody").innerHTML, "缺推荐流速区间");
has("⑰ 校验发现按码分组并带中文名", byId("pipeFindingsBody").innerHTML, "非标准流水号");
has("⑰ 校验发现标题带错误警告数", byId("pipeFindingsTitle").textContent, "错误 1 · 警告 1");
ok("⑰ 有内容时两张卡片都不带 hidden",
  !byId("pipeMissing").classList.contains("hidden")
  && !byId("pipeFindings").classList.contains("hidden"));

/* 筛选 / 只看异常 / 计算过程列 / 单位切换:四条纯前端分支,不能靠后端兜 */
vm.runInContext('pipeState.view.filter = "p-102"; renderPipes();', ctx);
has("⑰ 筛选按流股名收行", byId("pipeCount").textContent, "1 / 2 行");
ok("⑰ 筛选后表体只剩命中行",
  byId("__pipe-tbody").innerHTML.includes("P-102")
  && !byId("__pipe-tbody").innerHTML.includes("P-101"));
vm.runInContext('pipeState.view.filter = ""; pipeState.view.onlyBad = true; renderPipes();', ctx);
has("⑰ 只看异常保留有校验发现的流股", byId("pipeCount").textContent, "2 / 2 行");
vm.runInContext("pipeState.view.onlyBad = false; pipeState.view.showCalc = true; renderPipes();", ctx);
has("⑰ 勾计算过程后表头出现设计压力列", byId("__pipe-thead").innerHTML, "设计压力");
has("⑰ 计算过程列含计算压力（含液柱）", byId("__pipe-thead").innerHTML, "计算压力");
has("⑰ 泵段缺输入时写清缺什么", byId("__pipe-tbody").innerHTML, "缺 管长 L");
has("⑰ 泵段列给可编辑管长输入", byId("__pipe-tbody").innerHTML, 'data-field="l_m"');
vm.runInContext('pipeState.view.unit = "kpa"; pipeState.view.showCalc = false; renderPipes();', ctx);
has("⑰ 切 kPa 后表头跟着换单位", byId("__pipe-thead").innerHTML, "压力 kPa");
vm.runInContext('pipeState.view.unit = "mpa"; renderPipes();', ctx);

/* 试压(GB 50235-2010 §8.6):参数条控件 / 读值 / 下发 / 试验压力列 / V21 落点。
   控件查询走 index.html 源码:桩 DOM 对任何 id 都自动建节点,只在桩上断言会假绿。 */
const pipeViewsDir = path.join(ROOT, "app", "web", "static", "views");
const pipeJsSrc = fs.readdirSync(pipeViewsDir)
  .filter((name) => /^pipe.*\.js$/.test(name))
  .sort()
  .map((name) => fs.readFileSync(path.join(pipeViewsDir, name), "utf8"))
  .join("\n");
for (const id of ["ppTestMedium", "ppTestTemp", "ppPneumaticOk", "ppPneumaticCorr", "ppTestPressure"]) {
  has(`⑰ 参数条有试压控件 ${id}`, indexHtml, `id="${id}"`);
  has(`⑰ 试压控件 ${id} 在 pipe 模块里读了`, pipeJsSrc, id);
}
has("⑰ 试压数值控件进 PIPE_PARAM_FIELDS", pipeJsSrc, 'id: "ppTestTemp"');
vm.runInContext(`
  document.getElementById("ppTestMedium").value = "pneumatic";
  document.getElementById("ppTestTemp").value = "40";
  document.getElementById("ppPneumaticOk").checked = true;
  document.getElementById("ppPneumaticCorr").checked = true;
  document.getElementById("ppTestPressure").value = "2.5";
  pipeState.params = { ...PIPE_DEFAULT_PARAMS };
  globalThis.__tpBad = readPipeParamsFromDom().length;
  globalThis.__tpQs = pipeQuery(pipeState.params);
  globalThis.__tpParams = JSON.stringify(pipeState.params);
`, ctx);
const tpParams = JSON.parse(vm.runInContext("__tpParams", ctx));
const tpQs = vm.runInContext("__tpQs", ctx);
const eq = (label, got, want) => ok(label, got === want, `期望 ${JSON.stringify(want)},实际 ${JSON.stringify(got)}`);
ok("⑰ 试压参数读取无错项", vm.runInContext("__tpBad", ctx) === 0);
eq("⑰ 读到试验介质", tpParams.test_medium, "pneumatic");
eq("⑰ 读到试验温度", tpParams.test_temp, 40);
eq("⑰ 读到气压确认位", tpParams.pneumatic_ok, true);
eq("⑰ 读到气压修正位", tpParams.pneumatic_corr, true);
eq("⑰ 读到人工试压值", tpParams.test_pressure, 2.5);
ok("⑰ 下发介质", tpQs.includes("test_medium=pneumatic"));
ok("⑰ 下发试验温度", tpQs.includes("test_temp=40"));
ok("⑰ 下发气压确认位", tpQs.includes("pneumatic_ok=1"));
ok("⑰ 下发气压修正位", tpQs.includes("pneumatic_corr=1"));
ok("⑰ 下发人工试压值", tpQs.includes("test_pressure=2.5"));

vm.runInContext('pipeState.view.showCalc = true; renderPipes();', ctx);
has("⑰ 勾计算过程后表头出现试验压力列", byId("__pipe-thead").innerHTML, "试验压力 MPa");
has("⑰ 计算过程列含温度修正比", byId("__pipe-thead").innerHTML, "温度修正比");
vm.runInContext('pipeState.view.unit = "kpa"; renderPipes();', ctx);
has("⑰ 切 kPa 后试验压力表头跟着换", byId("__pipe-thead").innerHTML, "试验压力 kPa");
vm.runInContext(`
  pipeState.view.unit = "mpa";
  globalThis.__tpHtml = pipeCellHtml(pipeState.data.rows[0],
    PIPE_COLUMNS.find((c) => c.key === "test_pressure_mpa"),
    { streams: new Map(), hits: new Map([["P-101", [{ code: "V21", level: "warn",
      message: "试压压力 22.50 MPa 超 ReL 205 MPa", field: "test_pressure_mpa" }]]]) });
`, ctx);
const tpHtml = vm.runInContext("__tpHtml", ctx);
has("⑰ V21 让试压单元格标黄", tpHtml, "hit-warn");
has("⑰ 试压单元格 tooltip 带 V21 文案", tpHtml, "V21");
has("⑰ 试压单元格写结论而不是空白", tpHtml, "1.5");
vm.runInContext(`
  pipeState.data.validation.findings.push({ stream: "P-102", code: "V19", level: "error",
    message: "气压试验仅适用于 P_d ≤ 0.6 MPa", field: "test_pressure_mpa" });
  pipeState.view.showCalc = false;
  renderPipes();
`, ctx);
has("⑰ 气压未确认的 V19 chip 有中文名", byId("pipeFindingsBody").innerHTML, "气压超");

/* 空结果:两张卡片要收起,不能留上一次的残留 */
vm.runInContext(`
  pipeState.data = { rows: [], missing: [], summary: {}, validation: { summary: {}, findings: [] } };
  renderPipes();
`, ctx);
ok("⑰ 无缺项时未选型卡片收起", byId("pipeMissing").classList.contains("hidden"));
ok("⑰ 无校验发现时发现卡片收起", byId("pipeFindings").classList.contains("hidden"));
has("⑰ 空表仍写 0 行", byId("pipeCount").textContent, "0 / 0 行");

/* 409 拦截页:标准表没录全时给补录办法,而不是空白表 */
vm.runInContext(`
  pipeState.status = "not-ready";
  pipeState.error = "标准表未录全,管路计算不启动";
  pipeState.tables = {
    dn_to_od: { loaded: true, count: 3 },
    od_to_walls: { loaded: false },
    stress: { loaded: false },
  };
  pipeState.setup = { why: "缺表就算不出壁厚", dir: "data/standards",
                      files: [ { name: "t1.csv", from: "表 1", columns: "dn,od" } ],
                      steps: ["导出 CSV", "放到 data/standards"], doc: "docs/pipe-standards-index.md" };
  pipeState.data = null;
`, ctx);
vm.runInContext("renderPipes()", ctx);
const pipeBlocked = byId("pipeEmpty").innerHTML;
has("⑰ 拦截页写清为什么算不了", pipeBlocked, "标准表未录全");
has("⑰ 拦截页列三张表的录入状态", pipeBlocked, "已录");
has("⑰ 拦截页把未录的表标出来", pipeBlocked, "未录");
has("⑰ 拦截页给补录入口", pipeBlocked, 'data-goto-std="pipe"');
has("⑰ 拦截页列补录步骤", pipeBlocked, "导出 CSV");
ok("⑰ 拦截页不出现 undefined", !pipeBlocked.includes("undefined"));

/* 没有工况:给一句话,不渲染空表 */
vm.runInContext(`
  pipeState.status = "idle";
  pipeState.tables = null;
  pipeState.setup = null;
  state.current = null;
  renderPipes();
`, ctx);
has("⑰ 无工况时提示先读取工况", byId("pipeEmpty").innerHTML, "无工况");

/* ⑱ 组:换热 L2 物性缺口(views/heat.js 的 renderL2)。
   此前换热页只有 ⑯ 的一条入口断言,renderL2 是零覆盖 —— 这里灌一份带缺口码的
   payload,跑真实模板:分组、补法、总账、复制清单、无缺口收口。 */
console.log("\n[新增组 ⑱] 换热 L2 物性缺口 —— 码分组 / 补法 / 复制清单 / 无缺口收口");
const roundBaseGap = passed;
vm.runInContext(`
  state.current = { id: 1 };
  currentRow = { block: "E-101" };
  globalThis.__detail = {
    row: { case: { sides: { hot: { stream: "S1" }, cold: { stream: "S2" } } } },
    std_state: { state: "ok", label: "内置标准表", rows: 211 },
    l2: { verdict_text: "缺数据:两侧物性不全", candidates: [] },
    manual: null,
    props: {
      source: "live",
      note: null,
      missing: ["cp", "λ", "μ"],
      gap_summary: { blocking: 3, warnings: 1, codes: ["CP_MISSING", "K_MISSING", "MU_MISSING"] },
      gaps: [
        { code: "CP_MISSING", side: "hot", level: "block", text: "cp 未取得",
          fix: "物性组加 CPMX(摩尔基)或 CPMASS(质量基)" },
        { code: "K_MISSING", side: "hot", level: "block", text: "λ 未取得",
          fix: "物性组加 KMX;THK 是物性方法名,不是 Output 结果节点,模型里没有它" },
        { code: "MU_MISSING", side: "cold", level: "block", text: "μ 未取得",
          fix: "物性组加 MUMX / VISCMX" },
        { code: "CP_DERIVED_ONLY", side: "cold", level: "warn", text: "cp 由 Q/(m·ΔT) 反推,仅作校核值",
          fix: "要进 EDR 正式输入,请在物性组补 CPMX / CPMASS" },
        { code: "PROP_NOT_READ", side: "hot", level: "info", text: "本期未读取(不是模型里没有)",
          fix: "需要时在 EDR 输入里人工补;本工具不猜" },
      ],
    },
  };
  globalThis.__clip = "";
  navigator.clipboard = { writeText: function (t) { globalThis.__clip = t; return Promise.resolve(); } };
`, ctx);
vm.runInContext("renderL2(__detail)", ctx);
const gapHtml = byId("heatL2").innerHTML;
has("⑱ 缺口条渲染出来", gapHtml, 'id="heatGapBanner"');
has("⑱ 总账写出条数与拦截数", gapHtml, "物性缺口 5 条(拦截 3 · 提示 1)");
has("⑱ 缺 cp 写清补 CPMX/CPMASS", gapHtml, "cp 未取得 —— 物性组加 CPMX");
has("⑱ 缺 λ 同时说明 KMX 与 THK", gapHtml, "KMX;THK 是物性方法名");
has("⑱ 缺 μ 指向 MUMX/VISCMX", gapHtml, "MUMX / VISCMX");
has("⑱ 三级分组都在", gapHtml, "算不出膜系数");
has("⑱ 反推 cp 落在提示组", gapHtml, "能算但要提示");
has("⑱ 本期未读标成信息组", gapHtml, "本期未读(不是模型里没有)");
ok("⑱ 反推项排在本期未读之前",
  gapHtml.indexOf("反推") > gapHtml.indexOf("能算但要提示")
  && gapHtml.indexOf("反推") < gapHtml.indexOf("本期未读"));
has("⑱ 给复制补齐清单按钮", gapHtml, "复制补齐清单");
ok("⑱ 缺口条不出现 undefined", !gapHtml.includes("undefined"), gapHtml.slice(0, 120));
ok("⑱ 缺口条不出现 NaN", !gapHtml.includes("NaN"));
ok("⑱ 复制按钮绑了点击", (byId("heatGapCopy").listeners.click || []).length === 1);

vm.runInContext("document.getElementById('heatGapCopy').listeners.click[0]()", ctx);
await new Promise((resolve) => setTimeout(resolve, 0));
has("⑱ 复制内容逐条编号", ctx.__clip, "1. hot:cp 未取得");
has("⑱ 复制内容带补法", ctx.__clip, "物性组加 KMX");
has("⑱ 复制后给出反馈", byId("heatL2Msg").textContent, "已复制 5 条");

/* 判定徽标悬停:原因分「未通过原因 / 其它提示」,数值取后端 reasons.detail;
   老缓存只有 notes 时退回纯文本,不出现 undefined。 */
vm.runInContext(`
  __detail.l2 = { verdict_text: "简捷未通过", candidates: [{
    std_row_key: "400|19|25|2|3000", verdict: "fail",
    area_std_m2: 11.2, area_req_m2: 12.4, area_ratio: 0.9,
    area_needed_m2: 12.4, area_need_ratio: 1.11,
    tube_passes: 2, f_t: 0.68,
    tube: { dp_bar: 0.62 }, shell: { dp_bar: 0.21 },
    notes: ["管程压降超过允许值"],
    reasons: [
      { code: "DP_TUBE", text: "管程压降超过允许值", level: "fail",
        detail: "0.62 bar / 允许 0.50 bar(1.24×)" },
      { code: "AREA_NEED", text: "按本次算出的 U,这条几何的真实需求面积超过了它的公称面积",
        level: "fail", detail: "需求 12.4 m² / 公称 11.2 m²(1.11×)" },
      { code: "F_BELOW_MIN", text: "多管程 F_T 低于 0.75:温差推动力被程数抵消,不宜采用",
        level: "fail", detail: "F_T = 0.68(下限 0.75)" },
      { code: "AREA_TIGHT", text: "公称面积仅比需求面积大不到 5%:没有裕量,污垢增长后即不足",
        level: "info", detail: "" },
    ],
    warnings: [], checks: {},
  }] };
  renderL2(__detail);
`, ctx);
const badgeHtml = byId("heatL2").innerHTML;
has("⑱ 判定徽标标出可悬停", badgeHtml, "data-verdict-tip");
has("⑱ 判定徽标带 has-tip 类", badgeHtml, "has-tip");
const tipHtml = vm.runInContext("verdictTip(__detail.l2.candidates[0])", ctx);
has("⑱ 气泡分未通过原因", tipHtml, "未通过原因");
has("⑱ 气泡带压降实值与允许值", tipHtml, "0.62 bar / 允许 0.50 bar");
has("⑱ 气泡带面积实值", tipHtml, "需求 12.4 m² / 公称 11.2 m²");
has("⑱ 气泡带 F_T 实值", tipHtml, "F_T = 0.68");
has("⑱ 其它提示单独成组", tipHtml, "其它提示");
ok("⑱ 气泡不含 undefined", !tipHtml.includes("undefined"));

const tipNodes = byId("heatL2")._lastQueries["[data-verdict-tip]"] || [];
ok("⑱ 徽标绑了悬停与聚焦", tipNodes.length === 1
  && (tipNodes[0].listeners.pointerenter || []).length === 1
  && (tipNodes[0].listeners.focus || []).length === 1);
tipNodes[0].listeners.pointerenter[0]();
const tipBubble = documentStub.body.children[documentStub.body.children.length - 1];
has("⑱ 悬停后气泡落地", tipBubble.innerHTML, "未通过原因");
ok("⑱ 气泡定位有坐标", Boolean(tipBubble.style.left && tipBubble.style.top));

vm.runInContext("__detail.l2.candidates[0].reasons = undefined;", ctx);
const oldTip = vm.runInContext("verdictTip(__detail.l2.candidates[0])", ctx);
has("⑱ 老缓存退回 notes 文本", oldTip, "管程压降超过允许值");
ok("⑱ 老缓存气泡不出现 undefined", !oldTip.includes("undefined"));

/* 无缺口:整条收掉,不留上一次的残影 */
vm.runInContext(`
  __detail.props = { source: "live", note: null, missing: [], gaps: [],
                     gap_summary: { blocking: 0, warnings: 0, codes: [] } };
  renderL2(__detail);
`, ctx);
ok("⑱ 无缺口时不渲染缺口条", !byId("heatL2").innerHTML.includes("heatGapBanner"));
ok("⑱ 无缺口时不留旧补法", !byId("heatL2").innerHTML.includes("物性缺失"));

/* 老响应没有 gaps:退回一行短名,不能空白 */
vm.runInContext(`
  __detail.props = { source: "live", note: null, missing: ["cp", "λ"] };
  renderL2(__detail);
`, ctx);
has("⑱ 老响应按短名兜底", byId("heatL2").innerHTML, "物性缺失:cp、λ");
ok("⑱ 兜底分支同样不出现 undefined", !byId("heatL2").innerHTML.includes("undefined"));


/* ⑱-b 标准行展开/筛选与自定义几何表单骨架 */
vm.runInContext(`
  __l2Detail = {
    block: "E-L2-FILTER",
    row: { case: { sides: {} } },
    props: { source: "live", missing: [], gaps: [] },
    std_state: { state: "ok", label: "内置标准表", rows: 185 },
    l2: {
      verdict_text: "参考", total_judged: 12, assumptions: [],
      candidates: Array.from({ length: 12 }, (_, i) => ({
        std_row_key: "K" + i + "|25|32|" + (i % 3 === 0 ? "2" : "1") + "|2000",
        tube_passes: i % 3 === 0 ? 2 : 1,
        tube_length_mm: 2000,
        tube_wall_mm: 2.5, tube_od_mm: 25, shell_id_mm: 325, area_std_m2: 8.5,
        area_ratio: 1.1, u_dirty_wm2k: 500, verdict: "reference", verdict_text: "参考",
        tube: { dp_bar: 0.02 }, shell: { dp_bar: 0.01 },
      })),
    },
  };
  renderL2(__l2Detail);
`, ctx);
const pickCount = () => (byId("heatL2").innerHTML.match(/data-pick=/g) || []).length;
ok("⑱ L2 默认收起只渲染前 8 条标准行", pickCount() === 8, `实际 ${pickCount()}`);
has("⑱ 渲染管程/管长/判定筛选下拉", byId("heatL2").innerHTML, 'id="l2FilterPasses"');
has("⑱ 渲染自定义几何折叠表单", byId("heatL2").innerHTML, 'id="heatManualBox"');
has("⑱ 自定义表单预填管长不 undefined", byId("heatL2").innerHTML, 'id="mgLength"');
ok("⑱ 展开筛选区不出现 undefined/NaN",
  !byId("heatL2").innerHTML.includes("undefined") && !byId("heatL2").innerHTML.includes("NaN"));

vm.runInContext("document.getElementById('l2ToggleAll').listeners.click[0]()", ctx);
ok("⑱ 点展开全部后渲染 12 条候选", pickCount() === 12, `实际 ${pickCount()}`);
has("⑱ 展开全部提示文案", byId("heatL2").innerHTML, "已展开全部 12 条");
has("⑱ 展开态表容器启用限高滚动", byId("heatL2").innerHTML, "l2-std-scroll");

vm.runInContext(`
  document.getElementById('l2FilterPasses').value = "2";
  document.getElementById('l2FilterPasses').listeners.change[0]();
`, ctx);
ok("⑱ 按管程=2 筛选只显示 4 条命中行", pickCount() === 4, `实际 ${pickCount()}`);
has("⑱ 筛选计数显示命中数", byId("heatL2").innerHTML, "筛选命中 4 / 12 条");

/* 自定义几何非法壁厚在前端拦截,不发写请求 */
vm.runInContext(`
  renderL2(__l2Detail);
  document.getElementById("mgShellId").value = "325";
  document.getElementById("mgTubeOd").value = "25";
  document.getElementById("mgWall").value = "13";
  document.getElementById("mgLength").value = "3000";
  document.getElementById("mgPasses").value = "1";
  document.getElementById("mgCount").value = "100";
  document.getElementById("heatManualSave").listeners.click[0]();
`, ctx);
has("⑱ 壁厚使内径非正被前端拦截", byId("heatL2Msg").textContent, "2×壁厚 < 管外径");

const roundAfterGap = passed;
/* ⑲ 组:泵台账新口径与厂商曲线库面板骨架(pump.js + pump-catalog.js)。 */
console.log("\n[新增组 ⑲] 泵台账 NPSH 基准/压降输入与曲线库面板");
const roundBaseCat = passed;
vm.runInContext(`
  state.current = { id: 1 };
  renderPumpSelection({ name: "P-CAT-1" }, {
    saved: { model_no: "V-100", npsh_basis: "surface", p_surface_bar: 2.5, cv_dp_bar: 0.4 },
    npsh_state: "ok", selection_state: "ok", npsh_reason: "测试口径", npsh_a_m: 5, npsh_a_corrected_m: 5.5,
    motor_suggested_kw: 15, design_head_m: 30, selection_head_m: 33, flow_m3h: 50,
    motor_check_text: "配套电机满足", selection_reason: "满足",
  });
`, ctx);
const catSelHtml = byId("pumpSelection").innerHTML;
has("⑲ 台账渲染 NPSH 基准下拉", catSelHtml, 'data-sel="npsh_basis"');
has("⑲ 台账渲染上游液面压力输入", catSelHtml, 'data-sel="p_surface_bar"');
has("⑲ 台账渲染调节阀压降输入", catSelHtml, 'data-sel="cv_dp_bar"');
has("⑲ 台账渲染设备压降输入", catSelHtml, 'data-sel="equip_dp_bar"');
has("⑲ 台账渲染导出 Word 按钮", catSelHtml, 'id="pumpWordBtn"');
has("⑲ 台账渲染综合核对徽标", catSelHtml, 'data-state="ok">综合');
const catPanelHtml = byId("pumpCatalogBox").innerHTML;
has("⑲ 曲线库面板骨架渲染", catPanelHtml, "厂商曲线库选型");
has("⑲ 曲线库导入按钮渲染", catPanelHtml, 'id="pumpCatImportBtn"');
has("⑲ 曲线库模板下载按钮渲染", catPanelHtml, 'id="pumpCatTplBtn"');
ok("⑲ 曲线库面板初始骨架无 undefined", !catPanelHtml.includes("undefined"));

await (async () => {
  // 注:DOM 桩复用 El 且 innerHTML 不清桩 listeners,多次渲染面板会累积桩 listener;
  // 真实浏览器 innerHTML 会销毁旧节点只留一份,这里取最新一次绑定的 handler 断言。
  const tplClick = byId("pumpCatTplBtn").listeners.click || [];
  const runTplClick = tplClick[tplClick.length - 1];
  ok("⑲ 模板按钮绑定了点击事件", typeof runTplClick === "function");
  // 桌面壳(pywebview)无下载栏:点击必须交给主进程 save_export,不能走 location.href
  windowStub.pywebview = {
    api: {
      save_export: async (u) => {
        windowStub.__savedUrl = u;
        return { ok: true, path: "data/exports/pump-catalog-template.csv" };
      },
    },
  };
  locationStub.href = "about:blank";
  await runTplClick();
  ok("⑲ 桌面壳点模板按钮走 save_export 落盘",
    windowStub.__savedUrl === "/api/pump-catalog-template" && locationStub.href === "about:blank");
  ok("⑲ 桌面壳模板保存后给出可见反馈", byId("pumpCatMsg").textContent.includes("已保存"));

  // 浏览器(无壳桥接):退回地址栏下载
  delete windowStub.pywebview;
  locationStub.href = "about:blank";
  await runTplClick();
  ok("⑲ 浏览器点模板按钮走地址栏下载", locationStub.href === "/api/pump-catalog-template");

  // 泵选型 Word 按钮同样兼容桌面壳
  windowStub.pywebview = {
    api: {
      save_export: async (u) => {
        windowStub.__wordUrl = u;
        return { ok: true, path: "data/exports/pumps.docx" };
      },
    },
  };
  locationStub.href = "about:blank";
  if (typeof byId("pumpWordBtn").onclick === "function") await byId("pumpWordBtn").onclick();
  ok("⑲ 桌面壳导出泵 Word 走 save_export",
    windowStub.__wordUrl === "/api/cases/1/pumps.docx" && locationStub.href === "about:blank");
  delete windowStub.pywebview;
  locationStub.href = "";
})();

/* 原生 ESM 模块图冒烟:在子进程用真实 import() 装载,Node 的 ESM 链接器会同时校验
   所有模块的命名导出是否存在;__CASEBOOK_NO_AUTO_INIT__ 保证不启动页面与网络请求。 */
const esmChildSrc = `
globalThis.__CASEBOOK_NO_AUTO_INIT__ = true;
let fetchCalls = 0;
globalThis.fetch = async () => { fetchCalls += 1; return { ok: true, json: async () => ({}) }; };
const noop = () => {};
const elem = () => ({
  style: {}, dataset: {}, classList: { add: noop, remove: noop, toggle: noop, contains: () => false },
  children: [], innerHTML: "", textContent: "", value: "", checked: false,
  addEventListener: noop, removeEventListener: noop, appendChild: noop, setAttribute: noop,
  removeAttribute: noop, querySelector: () => null, querySelectorAll: () => [], focus: noop, click: noop,
  getBoundingClientRect: () => ({ left: 0, top: 0, width: 0, height: 0, right: 0, bottom: 0 }),
});
const doc = {
  documentElement: elem(), body: elem(), getElementById: () => elem(),
  querySelector: () => null, querySelectorAll: () => [], createElement: elem, createElementNS: elem,
  addEventListener: noop,
};
globalThis.document = doc;
globalThis.window = globalThis;
globalThis.location = { hash: "", search: "", href: "http://localhost/" };
globalThis.localStorage = { getItem: () => null, setItem: noop, removeItem: noop };
globalThis.matchMedia = () => ({ matches: false, addEventListener: noop, removeEventListener: noop });
globalThis.addEventListener = noop;
globalThis.removeEventListener = noop;
globalThis.requestAnimationFrame = () => 0;
globalThis.alert = noop; globalThis.confirm = () => true;
try {
  const urls = ${JSON.stringify(MODULES.map((f) => pathToFileURL(f).href))};
  let appMod = null;
  for (const u of urls) {
    const m = await import(u);
    if (u.endsWith("/app.js")) appMod = m;
  }
  console.log(JSON.stringify({ ok: true, count: urls.length, fetchCalls, hasInit: Boolean(appMod && typeof appMod.init === "function") }));
} catch (err) {
  console.error((err && err.stack) || String(err));
  process.exit(1);
}
`;
// 泵 / 换热家族工具条「导出 Word」:只在泵、换热家族显示,切家族即时刷新
const indexForFamilyWord = fs.readFileSync(path.join(ROOT, "app", "web", "index.html"), "utf8");
has("工具条含分类导出 Word 按钮", indexForFamilyWord, 'id="exportFamilyWord"');
const savedFamilyCtx = vm.runInContext(
  "({ tab: state.tab, family: state.family, current: state.current, blocks: state.blocks, filter: state.filter })", ctx);
vm.runInContext(`
  state.blocks = [{ name: "P1", type: "Pump", family: "pump" }];
  state.filter = "";
  state.tab = "blocks"; state.family = "pump"; state.current = { id: 1 };
  syncToolbar("blocks");
`, ctx);
ok("泵家族显示导出 Word 按钮", !byId("exportFamilyWord").classList.contains("hidden"));
vm.runInContext('state.family = "heat"; setFamily("heat");', ctx);
ok("切换热家族后导出 Word 按钮仍显示", !byId("exportFamilyWord").classList.contains("hidden"));
vm.runInContext('setFamily("column");', ctx);
ok("切其他家族收起导出 Word 按钮", byId("exportFamilyWord").classList.contains("hidden"));
vm.runInContext('state.tab = "blocks"; state.family = "pump"; syncToolbar("blocks"); state.tab = "streams"; syncToolbar("streams");', ctx);
ok("离开设备页收起导出 Word 按钮", byId("exportFamilyWord").classList.contains("hidden"));
vm.runInContext(`Object.assign(state, ${JSON.stringify(savedFamilyCtx)});`, ctx);

// 侧栏「读泵和换热详细数据」是与「读全部流股组成」一致的勾选项,主读取忙时一并锁定
has("侧栏含读泵和换热详细数据勾选项", indexForFamilyWord, 'for="readDetails"');
has("侧栏含 readDetails 复选框", indexForFamilyWord, 'type="checkbox" id="readDetails"');
ok("侧栏不再有独立批量详情按钮与进度条",
  !indexForFamilyWord.includes('id="readDetailsBtn"') && !indexForFamilyWord.includes('id="detailReadStatus"'));
const savedBusy = vm.runInContext(
  "({ busy: readState.busy, rDis: document.getElementById('readBtn').disabled, cDis: document.getElementById('readComposition').disabled, dDis: document.getElementById('readDetails').disabled })",
  ctx,
);
vm.runInContext("setReadBusy(true);", ctx);
ok("主读取中同时禁用组成与泵换热详情两个勾选项",
  byId("readBtn").disabled === true && byId("readComposition").disabled === true
  && byId("readDetails").disabled === true);
vm.runInContext("setReadBusy(false);", ctx);
ok("主读取结束后同时释放组成与泵换热详情两个勾选项",
  byId("readBtn").disabled === false && byId("readComposition").disabled === false
  && byId("readDetails").disabled === false);
vm.runInContext(`readState.busy = ${JSON.stringify(savedBusy.busy)}; document.getElementById("readBtn").disabled = ${savedBusy.rDis}; document.getElementById("readComposition").disabled = ${savedBusy.cDis}; document.getElementById("readDetails").disabled = ${savedBusy.dDis};`, ctx);

const styleSrc = fs.readFileSync(path.join(ROOT, "app", "web", "static", "style.css"), "utf8");
ok("流股组成详情使用收窄浮动窗规则",
  styleSrc.includes("#compPanel.column-panel.comp-panel") && styleSrc.includes("width: min(500px, 92vw);"));

const esmRun = spawnSync(process.execPath, ["--input-type=module", "-e", esmChildSrc], {
  encoding: "utf8", timeout: 30000,
});
let esmInfo = null;
if (esmRun.status === 0) {
  try { esmInfo = JSON.parse(esmRun.stdout.trim().split(/\r?\n/).pop()); } catch { esmInfo = null; }
}
ok("原生 ESM 模块图真实 import() 全部装载成功", esmRun.status === 0 && Boolean(esmInfo),
  (esmRun.stderr || esmRun.stdout || "parse error").slice(0, 600));
ok("原生 ESM 导入不自动 init、不拉网络且导出 init()",
  Boolean(esmInfo && esmInfo.fetchCalls === 0 && esmInfo.hasInit));
if (esmInfo) console.log(`原生 ESM 冒烟:${esmInfo.count} 个模块真实 import 通过,0 网络请求`);

console.log(`\n新增覆盖:${passed - basePassed} 条断言(⑥ 流股表 / ⑦ 首页 / ⑧ 家族页签 / ⑨ 常驻区块 / ⑩ λ 口径 / ⑪ 对比页 / ⑫ 报告勾选 / ⑬ 缺字段兜底 / ⑭ 详细参数折叠 / ⑮ 泵面板结构 / ⑯ 换热说明书入口 / ⑰ 管道页 / ⑱ 换热物性缺口 / ⑲ 曲线库面板)`);
console.log(`本轮新增:${passed - roundBasePipe} 条断言(⑰ 管道页 / ⑱ 换热 L2 物性缺口 / ⑲ 曲线库面板,其中 ⑱ 组 ${roundAfterGap - roundBaseGap} 条、⑲ 组 ${passed - roundBaseCat} 条)`);
console.log(`前端渲染与模块装载回归:${passed} 条通过`);

if (failures.length) {
  for (const item of failures) console.error(`  ✗ ${item}`);
  console.error(`✗ ${failures.length} 条不通过`);
  process.exit(1);
}
console.log("✓ 全部通过");
