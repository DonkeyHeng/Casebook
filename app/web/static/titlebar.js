/* Casebook · titlebar —— 桌面壳的自绘顶栏

只在 pywebview 桌面壳里生效:给 body 加 has-titlebar 显示 #titlebar,把拖动、双击最大化、
最小化 / 最大化还原 / 关闭接到主进程(app/desktop.py 的 Api)。浏览器模式不加类,
顶栏保持 hidden,布局与原来一致。

为什么不用 pywebview 6.2.1 自带的 easy_drag / drag-region:
  - easy_drag 整窗可按,会干扰选文字;
  - drag-region 在 mousedown 立即移动窗口,原生移动循环吞掉 mouseup / click,
    双击最大化收不到。
这里改走主进程的 ReleaseCapture + WM_NCLBUTTONDOWN(HTCAPTION),按住移动超过阈值才
交给系统移动循环(与 pywebview master 的 WebView2 处理同口径):拖动、贴靠、从最大化
拖下来还原都由系统按窗口样式完成。
*/

const DRAG_THRESHOLD = 4;

function shellBridge() {
  const wv = window.pywebview;
  const shell = wv && wv["api"];
  return shell && typeof shell.drag_window === "function" ? shell : null;
}

export function initTitlebar() {
  const bar = document.getElementById("titlebar");
  if (!bar) return;
  const shellApi = shellBridge();
  if (shellApi) {
    activateTitlebar(bar, shellApi);
    return;
  }
  const wait = () => {
    const ready = shellBridge();
    if (ready) activateTitlebar(bar, ready);
  };
  if (typeof window.addEventListener === "function") {
    window.addEventListener("pywebviewready", wait, { once: true });
  }
}

function activateTitlebar(bar, shellApi) {
  if (bar.dataset.ready === "1") return;
  bar.dataset.ready = "1";
  bar.hidden = false;
  document.body.classList.add("has-titlebar");

  const maxBtn = document.getElementById("winMax");
  const maxIcon = document.getElementById("winMaxIcon");
  const setMaximized = (on) => {
    document.body.classList.toggle("win-maximized", on);
    if (!maxBtn) return;
    const label = on ? "还原" : "最大化";
    maxBtn.title = label;
    maxBtn.setAttribute("aria-label", label);
    if (maxIcon) maxIcon.setAttribute("href", on ? "#i-win-restore" : "#i-win-max");
  };

  const syncMaximized = async () => {
    try {
      const winState = await shellApi.window_state();
      setMaximized(!!(winState && winState.maximized));
    } catch (err) {
      /* 读不到系统状态时保持现有图标,不打断操作 */
    }
  };
  syncMaximized();
  // 系统改了窗口状态(贴靠、Win+方向键、拖动还原)页面只收到 resize,回读一次换图标
  let resizeTimer = 0;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(syncMaximized, 80);
  });

  const minimizeBtn = document.getElementById("winMin");
  if (minimizeBtn) minimizeBtn.addEventListener("click", () => shellApi.minimize_window());

  const toggleMaximize = async () => {
    try {
      const winState = await shellApi.toggle_maximize();
      setMaximized(!!(winState && winState.maximized));
    } catch (err) {
      /* 切换失败时图标不动,窗口仍在 */
    }
  };
  if (maxBtn) maxBtn.addEventListener("click", toggleMaximize);

  const closeBtn = document.getElementById("winClose");
  if (closeBtn) {
    closeBtn.addEventListener("click", () => {
      // 统一走「退出」按钮的确认流程,避免点右上角 X 时绕过未保存提示
      const quitBtn = document.getElementById("quitBtn");
      if (quitBtn) quitBtn.click();
      else shellApi.quit();
    });
  }

  /* 按住顶栏空白移动超过阈值 → 交给系统移动循环。未超阈值就松手算点击,
     不调用主进程,双击时 dblclick 才能照常触发。 */
  let pending = null;
  const stopPending = () => {
    if (!pending) return;
    window.removeEventListener("mousemove", pending.move, true);
    window.removeEventListener("mouseup", pending.up, true);
    pending = null;
  };
  bar.addEventListener("mousedown", (ev) => {
    if (ev.button !== 0 || (ev.target.closest && ev.target.closest(".win-btn"))) return;
    if (ev.detail >= 2) return;
    stopPending();
    const startX = ev.screenX;
    const startY = ev.screenY;
    const move = (e) => {
      if (!(e.buttons & 1)) {
        stopPending();
        return;
      }
      if (Math.abs(e.screenX - startX) > DRAG_THRESHOLD
          || Math.abs(e.screenY - startY) > DRAG_THRESHOLD) {
        stopPending();
        shellApi.drag_window();
      }
    };
    const up = () => stopPending();
    pending = { move, up };
    window.addEventListener("mousemove", move, true);
    window.addEventListener("mouseup", up, true);
  });
  bar.addEventListener("dblclick", (ev) => {
    if (ev.target.closest && ev.target.closest(".win-btn")) return;
    toggleMaximize();
  });

  // 自绘顶栏绑定完成后才让主进程移除系统标题栏;失败时退回原生标题栏。
  if (typeof shellApi.ui_ready === "function") {
    const revert = () => {
      bar.hidden = true;
      document.body.classList.remove("has-titlebar");
      delete bar.dataset.ready;
    };
    Promise.resolve(shellApi.ui_ready())
      .then((res) => { if (res && res.ok === false) revert(); })
      .catch(revert);
  }
}
