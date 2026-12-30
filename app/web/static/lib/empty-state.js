/* 空库/无工况提示状态。壳层的首页刷新通过回调注册,避免 lib 反向 import views。 */
import { state } from "./store.js";

export const EMPTY_HINT = [
  "无工况:左侧栏「读取当前工况」或「离线解析 bkp 文件」。",
  "",
  "无 Aspen:点「载入示例工况」。",
].join("\n");

let listener = null;

export function onEmptyChange(fn) {
  listener = fn;
}

export function showEmpty(text) {
  const msg = text || EMPTY_HINT;
  state.emptyText = msg;
  state.emptyIsError = Boolean(text);
  const el = document.getElementById("empty");
  el.textContent = msg;
  el.classList.remove("hidden");
  if (listener) listener();
}

export function hideEmpty() {
  state.emptyText = "";
  state.emptyIsError = false;
  document.getElementById("empty").classList.add("hidden");
}
