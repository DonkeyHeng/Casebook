/* 悬停气泡(单例)。

   为什么不用原生 title / 纯 CSS
   ----------------------------
   原生 title 约 1 秒才出现,字号与换行不可控;纯 CSS 气泡挂在单元格里会被
   `.table-wrap` 的 `overflow:auto` 裁掉 —— 首行往上弹被表头切、末列往右弹
   被右边界切。这里把气泡挂到 body 上按视口坐标定位,表格滚动或窗口缩放即收。

   气泡只读不交互:`pointer-events` 关掉,鼠标移进气泡不会把它顶掉。
*/

let tipEl = null;

function ensureTip() {
  if (tipEl) return tipEl;
  tipEl = document.createElement("div");
  tipEl.className = "verdict-tip";
  tipEl.id = "verdictTip";
  tipEl.hidden = true;
  document.body.appendChild(tipEl);
  // 表格自己滚动时 scroll 不冒泡,靠捕获阶段收;锚点已移位,跟随不如收起
  window.addEventListener("scroll", tipHide, true);
  window.addEventListener("resize", tipHide);
  return tipEl;
}

export function tipShow(anchor, html) {
  const el = ensureTip();
  el.innerHTML = html;
  el.hidden = false;
  place(el, anchor);
}

export function tipHide() {
  if (tipEl) tipEl.hidden = true;
}

function place(el, anchor) {
  const gap = 8;
  const margin = 8;
  const vw = window.innerWidth || 0;
  const rect = anchor.getBoundingClientRect();
  const width = el.offsetWidth || 0;
  const height = el.offsetHeight || 0;
  let left = rect.left + rect.width / 2 - width / 2;
  left = Math.max(margin, Math.min(left, vw - width - margin));
  // 上方放不下就翻到锚点下方;第一行也能看到
  let top = rect.top - height - gap;
  if (top < margin) top = rect.bottom + gap;
  el.style.left = `${Math.round(left)}px`;
  el.style.top = `${Math.round(top)}px`;
}
