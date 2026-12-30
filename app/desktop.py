"""app/desktop.py —— 桌面壳:内置 WebView2 窗口,不需要本机浏览器。

为什么单独一个入口
------------------
`python -m app.api` 的界面是"Edge 的 --app 窗口"(见 app/api/window.py);这个入口
把窗口换成 pywebview(Windows 上就是系统自带的 WebView2 运行时)。页面、HTTP 接口、
数据库、Aspen 读取全部复用,一行不改 —— 换的只是"谁画这个窗口"。

几处必须自己处理,因为浏览器替我们做过:
  1. 端口:不再固定 8000,让系统挑空闲端口,和浏览器模式可以同时开着;
  2. 下载:WebView 里没有"下载栏",导出文件改由主进程写进 data/exports/ 并打开文件夹
     (`Api.save_export`);页面侧 `static/download.js` 检测到桥接才走这条路;
  3. 关窗即退:窗口关掉要停掉后台 HTTP 服务,否则进程会挂着;
  4. 首次启动最大化:没有窗口存档时直接铺满屏幕,之后按上次的尺寸/位置恢复
     (窗口几何存在 `<data-dir>/window.json`,删掉它就回到"首次启动");
  5. 顶栏:窗口不要系统标题栏,由页面自绘(static/titlebar.js 的拖动与三个按钮),
     窗口的缩放 / 贴靠 / 最大化仍走系统,见 app/winframe.py 与 Api 的 drag_window 等。

跑法:
    python -m app.desktop                 # 开窗口
    python -m app.desktop --smoke         # 隐藏窗口自检:打印页面标题与桥接状态后退出
    python -m app.desktop --debug         # 打开 WebView 开发者工具

窗口起不来(极少见,通常是 Win10 太老没装 WebView2 运行时)时自动退回浏览器窗口,
和现在的 start.cmd 表现一致,不会变成"双击没反应"。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from app import paths, winframe

#: 延迟导入:app.api 一导入就会把 data/ 下的路径算成模块常量,
#: 所以必须等 --data-dir 设好再 import(见 run())
srv = None


def state_path() -> str:
    """窗口几何文件的位置;`--data-dir` 改过 data/ 之后要现算,不能在导入时定死。"""
    return str(paths.data_dir("window.json"))


def _logical_window_state(placement: dict, scale: float) -> dict:
    """把 GetWindowPlacement 的物理像素几何换回 pywebview 记账用的逻辑像素。

    pywebview 创建窗口时会把 width/height/x/y 乘以当前显示器的 DPI 缩放,
    若把物理像素直接写回 window.json,在 125%/150% 缩放下每次启动窗口都会再放大一圈。
    """
    factor = scale if scale and scale > 0 else 1.0

    def logical(value: float) -> int:
        return int(round(value / factor))

    return {
        "x": logical(placement["x"]),
        "y": logical(placement["y"]),
        "w": logical(placement["w"]),
        "h": logical(placement["h"]),
        "maximized": bool(placement["maximized"]),
    }


# Windows 文件名里不能出现的字符;只取末段,防止页面传 "../" 之类
_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

#: 单次导出经主进程落盘的大小上限;防止异常响应把内存/磁盘吃满。
_MAX_EXPORT_BYTES = 64 * 1024 * 1024


def _same_origin(url: str, base_url: str) -> bool:
    """url 与桌面壳自己的服务同 scheme/host/port。"""
    left = urllib.parse.urlsplit(url)
    right = urllib.parse.urlsplit(base_url)
    return (left.scheme, left.netloc) == (right.scheme, right.netloc)


def _local_api_path(raw: str) -> tuple[str, str]:
    """校验导出地址:只接受指向本机 /api/ 的相对路径,返回 (path, query)。

    拒绝协议相对地址(//host)、绝对 URL、反斜杠、路径穿越与百分号编码的穿越,
    这样页面的任何输入都不能让主进程替它请求外部站点或任意本地路径。
    """
    text = str(raw or "")
    if not text.startswith("/") or text.startswith("//"):
        raise ValueError("只允许导出本机接口(相对路径 /api/…)")
    if "\\" in text or any(ch in text for ch in "\r\n\t\x00"):
        raise ValueError("导出地址含非法字符")
    parts = urllib.parse.urlsplit(text)
    if parts.scheme or parts.netloc or ".." in parts.path.split("/"):
        raise ValueError("只允许导出本机接口(相对路径 /api/…)")
    decoded = urllib.parse.unquote(parts.path)
    if "\\" in decoded or ".." in decoded.split("/") or not decoded.startswith("/api/"):
        raise ValueError("只允许导出本机接口(相对路径 /api/…)")
    return decoded, parts.query


class _LocalOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """导出请求若被重定向,只允许留在本机同一服务上,否则拒绝。"""

    def __init__(self, base_url: str) -> None:
        super().__init__()
        self.base_url = base_url

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if not _same_origin(target, self.base_url):
            raise ValueError("拒绝重定向到非本机地址")
        try:
            _local_api_path(urllib.parse.urlsplit(target).path)
        except ValueError as exc:
            raise ValueError("拒绝重定向到非导出接口") from exc
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _safe_name(name: str) -> str:
    """把响应头里的文件名压成安全的单段名字(不改中文,Windows 支持)。"""
    base = _BAD_NAME.sub("_", Path(str(name or "")).name).strip(" .")
    return (base or "export")[:120]


def _unique(folder: Path, name: str) -> Path:
    """同名不覆盖:第二次导出同一份报告时存成 `xxx (2).docx`。"""
    path = folder / name
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    index = 2
    while True:
        candidate = folder / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
        index += 1


class Api:
    """暴露给页面的少量主进程能力:存导出文件、开外链、窗口控制(拖动 / 最小化 / 最大化 / 关闭)。

    浏览器模式下这些方法不存在:前端 `download.js` 退回原来的跳转下载,
    `titlebar.js` 不显示自绘顶栏。
    """

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self._window = None

    def attach(self, window) -> None:
        """窗口建好后再挂上来:`quit()` 要销毁的就是它。"""
        self._window = window

    def quit(self) -> dict:
        """页面点「退出」→ 由主进程销毁窗口。

        WebView 里页面不是脚本打开的,`window.close()` 关不掉自己,只能退化成一张
        "已退出"白页;所以这件事交给主进程做。放到 Timer 里而不是当场调用:
        这里是 pywebview 的桥接线程,直接销毁窗口会和 GUI 线程互相等。
        """
        window = self._window
        if window is None:
            return {"ok": False, "error": "窗口还没就绪"}
        threading.Timer(0.2, window.destroy).start()
        return {"ok": True}

    def ui_ready(self) -> dict:
        """页面自绘顶栏已经绑定完成,这时才移除系统标题栏。

        页面脚本失败时不会调用这里,系统标题栏原样保留,用户仍能关闭窗口。
        """
        window = self._window
        if window is None or sys.platform != "win32":
            return {"ok": False}
        # 只有系统标题栏真的移除成功才报告 ok;页面据此决定保留还是撤掉自绘顶栏
        return {"ok": _install_frame(window, log=print)}

    def drag_window(self) -> dict:
        """顶栏按下并移动后由页面调用:交给系统移动循环(拖动 / 贴靠 / 从最大化拖回)。

        ReleaseCapture 只对调用线程自己的窗口生效,必须在 GUI 线程上执行(见 _invoke_gui)。
        """
        window = self._window
        if window is None or sys.platform != "win32":
            return {"ok": False}
        result = {"ok": False}

        def start() -> None:
            hwnd = _window_hwnd(window)
            if hwnd:
                result["ok"] = winframe.start_drag(hwnd)

        try:
            _invoke_gui(window, start)
        except Exception:
            return {"ok": False}
        return result

    def minimize_window(self) -> dict:
        """顶栏的最小化按钮。"""
        window = self._window
        if window is None:
            return {"ok": False}
        window.minimize()
        return {"ok": True}

    def toggle_maximize(self) -> dict:
        """顶栏的最大化 / 还原按钮(双击顶栏同一条路);返回切换后的状态给页面换图标。"""
        window = self._window
        if window is None:
            return {"ok": False, "maximized": False}
        hwnd = _window_hwnd(window) if sys.platform == "win32" else 0
        zoomed = winframe.is_zoomed(hwnd)
        if zoomed:
            window.restore()
        else:
            window.maximize()
        # 状态切换经 GUI 线程同步完成;稍等一拍再读系统状态,页面不用自己猜
        time.sleep(0.05)
        return {"ok": True, "maximized": winframe.is_zoomed(hwnd) if hwnd else not zoomed}

    def window_state(self) -> dict:
        """页面在窗口尺寸变化后回读最大化状态,用来切换「最大化 / 还原」图标。"""
        window = self._window
        hwnd = _window_hwnd(window) if window is not None else 0
        if hwnd and sys.platform == "win32":
            return {"maximized": winframe.is_zoomed(hwnd)}
        return {"maximized": bool(getattr(window, "maximized", False))}

    def save_export(self, url: str) -> dict:
        """按页面给的相对地址取回文件 → 写进 data/exports/ → 打开所在文件夹。

        走本机 HTTP 取,而不是让页面把字节传过来:导出文件本来就是服务端生成的,
        少一次 base64 转码,大文件也不会卡住页面。
        """
        try:
            path, query = _local_api_path(url)
            full = self.base_url + path + (("?" + query) if query else "")
            opener = urllib.request.build_opener(_LocalOnlyRedirect(self.base_url))
            with opener.open(full, timeout=300) as resp:  # noqa: S310 —— 地址已限定本机 /api/
                final = resp.geturl()
                if not _same_origin(final, self.base_url) or not urllib.parse.urlsplit(
                    final
                ).path.startswith("/api/"):
                    raise ValueError("响应来自非本机接口")
                chunks = []
                total = 0
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > _MAX_EXPORT_BYTES:
                        limit_mb = _MAX_EXPORT_BYTES // (1024 * 1024)
                        raise ValueError(f"导出文件超过 {limit_mb} MB 上限")
                    chunks.append(chunk)
                blob = b"".join(chunks)
                name = self._name_from(resp.headers, final)
            folder = paths.data_dir("exports")
            folder.mkdir(parents=True, exist_ok=True)
            path = _unique(folder, name)
            path.write_bytes(blob)
            if sys.platform == "win32":
                os.startfile(str(folder))  # noqa: S606 —— 打开资源管理器,不执行内容
            return {"ok": True, "path": str(path), "bytes": len(blob)}
        except Exception as exc:  # 网络 / 磁盘 / 权限都可能,一律回给页面显示
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def open_external(self, url: str) -> dict:
        """外链(如中联选型)交给系统默认浏览器:WebView 里点开就困在窗口里了。"""
        import webbrowser

        target = str(url or "")
        if not target.lower().startswith(("http://", "https://")):
            return {"ok": False, "error": "只允许 http/https"}
        webbrowser.open(target)
        return {"ok": True}

    @staticmethod
    def _name_from(headers, full: str) -> str:
        """文件名优先取 Content-Disposition(服务端定的),没有再退回 URL 末段。"""
        disposition = headers.get("Content-Disposition", "") or ""
        match = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", disposition)
        if match:
            return _safe_name(urllib.parse.unquote(match.group(1)))
        return _safe_name(Path(urllib.parse.urlparse(full).path).name or "export")


# ---------------------------------------------------------------- 自绘顶栏
def _window_hwnd(window) -> int:
    """取 pywebview 窗口(Windows 上就是 WinForms 窗体)的 Win32 句柄。"""
    native = getattr(window, "native", None)
    handle = getattr(native, "Handle", None)
    if handle is None:
        return 0
    return int(handle.ToInt32())


def _invoke_gui(window, fn) -> None:
    """把回调切到窗口的 GUI 线程执行。

    pywebview 的 shown 回调与 JS 桥接调用都在临时线程里跑(webview/event.py、
    webview/util.py),而 SetWindowSubclass、ReleaseCapture 这类 Win32 调用必须在创建
    窗口的 GUI 线程上做(跨线程实测 SetWindowSubclass 返回 0、窗口拖不动)。
    """
    native = getattr(window, "native", None)
    if native is not None and getattr(native, "InvokeRequired", False):
        from System import Action

        native.Invoke(Action(fn))
    else:
        fn()


def _install_frame(window, log=None) -> bool:
    """窗口显示后去掉系统标题栏,保留原生缩放边框;页面顶栏由 static/titlebar.js 绘制。

    返回系统标题栏是否真的移除成功。失败时只是退回系统标题栏,窗口照常可用,
    并且调用方(ui_ready)必须报告失败,页面才会撤掉自绘顶栏,避免出现两条标题栏。
    """
    say = log or (lambda _m: None)
    if sys.platform != "win32":
        return False
    result = {"ok": False}

    def apply() -> None:
        try:
            hwnd = _window_hwnd(window)
            if hwnd and winframe.remove_caption(hwnd):
                result["ok"] = True
            else:
                say("[窗口] 自绘顶栏没装上,保持系统标题栏")
        except Exception as exc:
            say(f"[窗口] 自绘顶栏没装上({type(exc).__name__}: {exc}),保持系统标题栏")

    try:
        _invoke_gui(window, apply)
    except Exception as exc:
        say(f"[窗口] 自绘顶栏没装上({type(exc).__name__}: {exc}),保持系统标题栏")
    return bool(result["ok"])


def _fallback(base: str, httpd, smoke: bool = False) -> int:
    """WebView 起不来时退回浏览器窗口:行为与 start.cmd 一致,别让用户看到没反应。

    自检(`--smoke`)时不开窗口:browser 窗口要人手动关,自动化会一直挂着。
    """
    if smoke:
        print("自检失败:WebView 窗口没起来,且 --smoke 下不退回浏览器窗口")
        httpd.shutdown()
        httpd.server_close()
        return 2
    httpd.shutdown()  # 先停掉后台线程里的 serve_forever,否则下面不能再起一轮
    mode = srv.open_ui(base + "/", app_window=True, state=srv.win.load_state(state_path()))
    print(f"已退回浏览器窗口({mode}):{base}")
    srv.win.start_watch(srv.WINDOW_KEY, state_path(), on_closed=httpd.shutdown, log=print)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def _alert(msg: str) -> None:
    """桌面壳的错误弹窗:不复用 server 那个"仅无控制台才弹"的判断(这里永远无控制台)。"""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, msg, "Casebook", 0x10)
    except Exception:
        pass


def run(db_path: str, port: int = 0, debug: bool = False, smoke: bool = False) -> int:
    global srv
    if srv is None:
        from app.api import server as _server

        srv = _server
    try:
        import webview
    except Exception as exc:
        msg = f"桌面模式需要 pywebview,但导入失败:\n\n{exc}"
        print(msg)
        if not smoke:
            _alert(msg)
        return 1

    httpd = srv.build_server(db_path, "127.0.0.1", port)
    real_port = httpd.server_address[1]
    base = f"http://127.0.0.1:{real_port}"
    api = Api(base)
    threading.Thread(target=httpd.serve_forever, name="casebook-http", daemon=True).start()
    print(f"Casebook(桌面壳)已启动:{base}")
    print(f"工况库:{os.path.abspath(db_path)}")

    state = srv.win.load_state(state_path())
    # 首次启动(还没有窗口存档)默认最大化,不要停在 1280×820 的小窗里;
    # 之后按上次记下的尺寸/位置恢复。存档是空 dict 或没有 w 都算首次。
    first_open = not state or not state.get("w")
    window = webview.create_window(
        # 标题只给任务栏悬停与 Alt+Tab 用:窗口显示后系统标题栏会被去掉,顶栏由页面自绘
        srv.WINDOW_KEY,
        base + "/",
        js_api=api,
        width=int(state.get("w") or 1280),
        height=int(state.get("h") or 820),
        x=state.get("x"),
        y=state.get("y"),
        min_size=(1000, 640),
        text_select=True,
        hidden=smoke,
        # --smoke 是隐藏窗口自检,不参与最大化(部分 WebView2 版本对 hidden+maximized 会报错)
        maximized=(not smoke) and (True if first_open else bool(state.get("maximized"))),
    )
    api.attach(window)  # 桥接里的 quit() 靠它关窗

    def keep_window_visible(*_args) -> None:
        """显示后一次性把存档恢复出的窗口夹回可见工作区(GUI 线程执行)。

        不在写入存档时夹:那会把多屏/临时移出屏幕的合法位置永久改写。
        """
        try:
            _invoke_gui(window, lambda: winframe.ensure_visible(_window_hwnd(window)))
        except Exception as exc:
            print(f"[窗口] 可见位置校正失败({type(exc).__name__}: {exc}),保持原位置")

    if not smoke:
        window.events.shown += keep_window_visible

    # 系统标题栏等页面顶栏绑定后经 ui_ready() 再移除(见 titlebar.js),
    # 页面脚本没跑起来时保留原生标题栏作为退路。
    def remember(*_args, maximized: bool | None = None) -> None:
        """窗口尺寸/位置变了就记下来,下次原样恢复(浏览器模式下是 window.py 干这事)。

        `maximized` 显式传入时以它为准(最大化/还原事件);否则读窗口当前状态。
        只写 False 会把「最大化」这个事实丢掉,下次就又开成普通大窗。
        """
        try:
            hwnd = _window_hwnd(window)
            placement = winframe.window_placement(hwnd)
            if placement and placement["w"] > 200 and placement["h"] > 100:
                # 最大化时窗口外框是整块屏幕,要存的是还原后的常规矩形
                # 用常规矩形所属显示器的 DPI:副屏最大化时当前窗口的 DPI 可能属于另一块屏
                saved = _logical_window_state(placement, winframe.dpi_scale(hwnd, placement))
                x, y = saved["x"], saved["y"]
                width, height = saved["w"], saved["h"]
                zoomed = placement["maximized"] if maximized is None else maximized
            else:
                width, height = int(window.width), int(window.height)
                x, y = window.x, window.y
                zoomed = (
                    bool(getattr(window, "maximized", False)) if maximized is None else maximized
                )
            if width > 200 and height > 100:
                srv.win.save_state(
                    state_path(),
                    {
                        "x": x,
                        "y": y,
                        "w": width,
                        "h": height,
                        "maximized": zoomed,
                    },
                )
        except Exception:
            pass

    if not smoke:
        window.events.resized += remember
        window.events.moved += remember
        # 最大化/还原也要落盘:不然「首次启动全屏」只生效一次,下次又缩回去
        if hasattr(window.events, "maximized"):
            window.events.maximized += lambda *a: remember(maximized=True)
        if hasattr(window.events, "restored"):
            window.events.restored += lambda *a: remember(maximized=False)

    def on_closed() -> None:
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    window.events.closed += on_closed

    if smoke:

        def probe() -> None:
            """隐藏窗口自检:等页面标题出来 → 看桥接方法在不在 → 关窗退出。"""
            deadline = time.time() + 25
            title = None
            while time.time() < deadline:
                try:
                    title = window.evaluate_js("document.title")
                    if title:
                        break
                except Exception:
                    pass
                time.sleep(0.5)
            bridged = False
            try:
                bridged = bool(
                    window.evaluate_js(
                        "!!(window.pywebview && window.pywebview.api"
                        " && window.pywebview.api.save_export"
                        " && window.pywebview.api.quit"
                        " && window.pywebview.api.ui_ready)"
                    )
                )
            except Exception:
                pass
            print(json.dumps({"title": title, "bridge": bridged}, ensure_ascii=False))
            try:
                window.destroy()
            except Exception:
                pass

        threading.Thread(target=probe, name="casebook-smoke", daemon=True).start()

    try:
        webview.start(
            debug=debug,
            private_mode=False,  # 留出 localStorage 的可能;私有模式每次启动都像新用户
            storage_path=str(paths.data_dir("webview")),
        )
    except Exception as exc:
        print(f"窗口起不来(多半是缺 WebView2 运行时):{exc}")
        return _fallback(base, httpd, smoke)
    finally:
        httpd.shutdown()
    httpd.server_close()
    if smoke:
        # 自检还要确认"关窗后服务真的退了",否则下次双击会多一个后台进程
        import socket

        closed = True
        try:
            with socket.create_connection(("127.0.0.1", real_port), timeout=2):
                closed = False
        except OSError:
            closed = True
        print(json.dumps({"port_closed": closed}, ensure_ascii=False))
    return 0


class _Tee:
    """把 print 同时写进日志文件。窗口程序没有控制台,不写文件就等于没有日志。

    有控制台(源码跑 / --console 打包的排查版)时照样往屏幕输出一份,方便直接看。
    """

    def __init__(self, path, echo=None) -> None:
        self.path = path
        self.echo = echo
        path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = path.open("a", encoding="utf-8", buffering=1)
        self.fh.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} 启动 =====\n")

    def write(self, text) -> None:
        self.fh.write(text)
        if self.echo is not None:
            try:
                self.echo.write(text)
            except Exception:
                pass

    def flush(self) -> None:
        try:
            self.fh.flush()
        except Exception:
            pass
        if self.echo is not None:
            try:
                self.echo.flush()
            except Exception:
                pass


def _setup_log() -> None:
    """桌面壳一律留日志(源码跑也是在 data/desktop.log):白屏/闪退时只能靠它。"""
    tee = _Tee(paths.data_dir("desktop.log"), echo=sys.stdout)
    sys.stdout = tee
    sys.stderr = tee


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if "--mcp" in raw_argv:
        # 极早分流:不进入 _setup_log / run,不 import webview 或 app.api,不弹 messagebox
        from app.mcp.server import main as mcp_main

        return mcp_main([a for a in raw_argv if a != "--mcp"])

    parser = argparse.ArgumentParser(description="Casebook 桌面壳(内置窗口,不依赖浏览器)")
    parser.add_argument(
        "--data-dir",
        default=None,
        help="data/ 目录(默认在 exe 旁边);打包版指向仓库 data/ 就能复用标准表",
    )
    parser.add_argument("--db", default=None, help="工况库路径(默认 <data-dir>/cases.db)")
    parser.add_argument("--port", type=int, default=0, help="0 = 让系统挑一个空闲端口")
    parser.add_argument("--debug", action="store_true", help="打开 WebView 开发者工具")
    parser.add_argument("--smoke", action="store_true", help="隐藏窗口自检后退出")
    args = parser.parse_args(argv)

    if args.data_dir:
        paths.set_data_dir(args.data_dir)

    # 打包成 --windowed 后没有控制台,日志必须落文件,否则出错就是"窗口一闪没了"
    _setup_log()
    db_path = args.db or str(paths.data_dir("cases.db"))
    return run(db_path, args.port, args.debug, args.smoke)


if __name__ == "__main__":
    raise SystemExit(main())
