/* 在首屏渲染前定下主题,避免深色用户先看到白屏闪烁。
   独立文件(不再是 index.html 内联脚本),以满足 CSP script-src 'self'。
   真正的三态(auto/light/dark)逻辑在 app.js,这里只先写 data-theme 属性。 */
(function () {
  try {
    var m = localStorage.getItem("casebook-theme") || "auto";
    var dark = m === "dark"
      || (m === "auto" && window.matchMedia("(prefers-color-scheme: dark)").matches);
    document.documentElement.dataset.theme = dark ? "dark" : "light";
  } catch (e) {
    document.documentElement.dataset.theme = "light";
  }
})();
