"""桌面壳窗口几何存档:物理像素到逻辑像素的换算与可见性兜底。"""

from app import desktop, winframe


class _FakeWindow:
    """_install_frame / ui_ready 只用到 native 与句柄;native=None 让回调同步执行。"""

    native = None


def test_logical_window_state_at_150_percent_dpi():
    placement = {"x": 60, "y": 60, "w": 1524, "h": 1035, "maximized": False}
    assert desktop._logical_window_state(placement, 1.5) == {
        "x": 40,
        "y": 40,
        "w": 1016,
        "h": 690,
        "maximized": False,
    }


def test_logical_window_state_keeps_96_dpi_as_is():
    placement = {"x": 101, "y": 203, "w": 1280, "h": 820, "maximized": True}
    assert desktop._logical_window_state(placement, 1.0) == {
        "x": 101,
        "y": 203,
        "w": 1280,
        "h": 820,
        "maximized": True,
    }


def test_logical_window_state_rounds_fractional_dpi():
    # 125% 缩放:pywebview 以 1.25 回乘,换算后应回到接近原始逻辑值。
    placement = {"x": 50, "y": 0, "w": 1600, "h": 1000, "maximized": False}
    state = desktop._logical_window_state(placement, 1.25)
    assert state == {"x": 40, "y": 0, "w": 1280, "h": 800, "maximized": False}


def test_logical_window_state_falls_back_to_unit_scale():
    placement = {"x": 10, "y": 20, "w": 1100, "h": 700, "maximized": False}
    assert desktop._logical_window_state(placement, 0)["w"] == 1100


def test_clamp_rect_to_work_brings_offscreen_window_back():
    # 换过显示器后旧坐标落在屏幕左侧外:整个窗口夹回工作区,尺寸不变
    assert winframe._clamp_rect_to_work(
        {"x": -300, "y": -100, "w": 1280, "h": 820}, (0, 0, 1920, 1040)
    ) == {
        "x": 0,
        "y": 0,
        "w": 1280,
        "h": 820,
    }


def test_clamp_rect_to_work_shrinks_oversized_window_first():
    # 窗口比新显示器工作区还大:先收尺寸再夹位置,避免右边/下边仍出界
    assert winframe._clamp_rect_to_work(
        {"x": 100, "y": 50, "w": 2400, "h": 1200}, (0, 0, 1920, 1040)
    ) == {
        "x": 0,
        "y": 0,
        "w": 1920,
        "h": 1040,
    }


def test_clamp_rect_to_work_keeps_inside_window_unchanged():
    rect = {"x": 100, "y": 80, "w": 1280, "h": 820}
    assert winframe._clamp_rect_to_work(rect, (0, 0, 1920, 1040)) == rect


def test_install_frame_reports_success(monkeypatch):
    monkeypatch.setattr(desktop.sys, "platform", "win32")
    monkeypatch.setattr(desktop, "_window_hwnd", lambda _window: 123)
    monkeypatch.setattr(desktop.winframe, "remove_caption", bool)
    assert desktop._install_frame(_FakeWindow()) is True


def test_install_frame_reports_failure(monkeypatch):
    messages: list[str] = []
    monkeypatch.setattr(desktop.sys, "platform", "win32")
    monkeypatch.setattr(desktop, "_window_hwnd", lambda _window: 123)
    monkeypatch.setattr(desktop.winframe, "remove_caption", lambda _hwnd: False)
    assert desktop._install_frame(_FakeWindow(), log=messages.append) is False
    assert any("保持系统标题栏" in m for m in messages)


def test_ui_ready_passes_through_frame_result(monkeypatch):
    # 移除系统标题栏失败时必须回报 ok=False,页面才会撤掉自绘顶栏,避免双标题栏
    monkeypatch.setattr(desktop.sys, "platform", "win32")
    for result in (True, False):
        monkeypatch.setattr(desktop, "_install_frame", lambda _window, log=None, r=result: r)
        api = desktop.Api("http://127.0.0.1:1")
        api.attach(_FakeWindow())
        assert api.ui_ready() == {"ok": result}
