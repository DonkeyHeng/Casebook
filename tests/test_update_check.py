"""检查更新:`/releases/latest` 的重定向解析、版本比对与失败降级。

为什么要单独测
--------------
这段代码只在用户点侧栏「检查更新」时才跑,平时没有任何用例会走到它 —— GitHub
那边一旦换行为(302 改 301、路径加前缀、企业代理插一层),回归网不会响,用户
看到的是「检查更新失败」但没人知道为什么。这里把网络整个挡在外面:opener 换成
记录入参的假对象,失败分支用真实的异常类型(HTTPError / URLError / 超时)驱动。

口径提醒
--------
`has_update` 有三态:True(远端更新)/ False(已是最新或本地更新)/ None(版本号
不是三段数字,不猜)。失败时 `ok=False` 且 `has_update` 保持 None —— 页面据此
退化成「手动打开 Releases」,不能拿 False 冒充「已是最新」。
"""

from __future__ import annotations

import urllib.error
from datetime import datetime
from email.message import Message
from typing import Any

import pytest

from app import version
from app.api import update_check

TAG_PREFIX = version.TAG_URL_PREFIX


class _Response:
    """只实现 latest_tag() 用得到的两个成员:上下文管理与 headers。"""

    def __init__(self, headers: dict[str, str] | None = None) -> None:
        self.headers = dict(headers or {})

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


class _Opener:
    """opener.open() 的替身:记录每次调用的入参,按预设结果返回或抛异常。"""

    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.calls: list[tuple[Any, float | None]] = []

    def open(self, request: Any, timeout: float | None = None) -> Any:
        self.calls.append((request, timeout))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


@pytest.fixture
def install_opener(monkeypatch: pytest.MonkeyPatch):
    """把 build_opener() 换成假 opener;返回安装函数,方便用例读回请求入参。"""

    def install(outcome: Any) -> _Opener:
        fake = _Opener(outcome)
        monkeypatch.setattr(update_check.urllib.request, "build_opener", lambda *a, **k: fake)
        return fake

    return install


def _http_error(code: int, location: str | None = None) -> urllib.error.HTTPError:
    """构造与 urllib 真实抛出形状一致的 HTTPError(headers 要有 .get)。"""
    headers = Message()
    if location is not None:
        headers["Location"] = location
    return urllib.error.HTTPError(version.LATEST_URL, code, f"HTTP {code}", headers, None)


def _tag_url(tag: str) -> str:
    return f"{TAG_PREFIX}{tag}"


# ---------------------------------------------------------------- 版本号解析


@pytest.mark.parametrize(
    ("tag", "want"),
    [
        ("v1.3.0", (1, 3, 0)),
        ("1.10.0", (1, 10, 0)),
        ("v2.0.0", (2, 0, 0)),
        ("  v1.9.1  ", (1, 9, 1)),  # 前后空白先 strip,粘贴来的 tag 常见
    ],
)
def test_parse_version_accepts_three_part_tags(tag: str, want: tuple[int, int, int]) -> None:
    assert update_check.parse_version(tag) == want


@pytest.mark.parametrize(
    "tag",
    ["", None, "v1.3", "v1.3.0.1", "v1.3.0-rc1", "latest", "v1.3.x"],
)
def test_parse_version_rejects_other_shapes(tag: object) -> None:
    assert update_check.parse_version(tag) is None  # type: ignore[arg-type]


def test_parse_version_is_numeric_not_lexicographic() -> None:
    """1.10.0 必须大于 1.9.1:同一条链路上任意一处按字符串比就会判反。"""
    assert update_check.parse_version("v1.10.0") > update_check.parse_version("v1.9.1")
    assert update_check.parse_version("v2.0.0") > update_check.parse_version("v1.99.99")


# ---------------------------------------------------------------- 重定向读取


def test_latest_tag_requests_fixed_url_with_head(install_opener) -> None:
    opener = install_opener(_http_error(302, _tag_url("v1.10.0")))

    tag, url = update_check.latest_tag()

    assert (tag, url) == ("v1.10.0", _tag_url("v1.10.0"))
    assert len(opener.calls) == 1
    request, timeout = opener.calls[0]
    assert request.full_url == version.LATEST_URL  # 地址写死,不接受用户输入
    assert request.get_method() == "HEAD"  # 只要头,不拉页面正文
    assert request.get_header("User-agent") == f"Casebook/{version.__version__}"
    assert timeout == update_check.TIMEOUT_SECONDS == 5.0


def test_latest_tag_carries_no_local_data(install_opener) -> None:
    """隐私边界:请求头里除了 UA 不该出现 cookie 或工况相关内容。"""
    opener = install_opener(_http_response(_tag_url("v1.9.1")))

    update_check.latest_tag()

    request, _ = opener.calls[0]
    names = {name.lower() for name in request.headers}
    assert names == {"user-agent"}


def _http_response(location: str) -> _Response:
    return _Response({"Location": location})


def test_latest_tag_reads_location_from_plain_response(install_opener) -> None:
    """没走异常的那条路(200 + Location)也要能取到 tag。"""
    install_opener(_http_response(_tag_url("v1.9.1")))

    assert update_check.latest_tag()[0] == "v1.9.1"


def test_latest_tag_rejects_missing_location(install_opener) -> None:
    """响应在,但没带 Location:不能把空字符串当成"最新版就是这个"。"""
    install_opener(_Response({}))

    with pytest.raises(update_check.UpdateCheckError) as excinfo:
        update_check.latest_tag()

    assert "重定向格式不符合预期" in str(excinfo.value)


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_latest_tag_accepts_every_redirect_code(code: int, install_opener) -> None:
    install_opener(_http_error(code, _tag_url("v1.10.0")))

    assert update_check.latest_tag()[0] == "v1.10.0"


def test_latest_tag_strips_query_and_fragment(install_opener) -> None:
    install_opener(_http_error(302, _tag_url("v1.10.0") + "?from=releases#notes"))

    assert update_check.latest_tag()[0] == "v1.10.0"


def test_no_redirect_handler_refuses_to_follow() -> None:
    """自定义 handler 必须一律返回 None,否则 urllib 会把整页 Release HTML 拉回来。"""
    handler = update_check._NoRedirect()

    assert handler.redirect_request(None, None, 302, "Found", Message(), "https://x/y") is None


# ---------------------------------------------------------------- 失败分支


@pytest.mark.parametrize("code", [404, 500])
def test_latest_tag_raises_on_http_error(code: int, install_opener) -> None:
    install_opener(_http_error(code))

    with pytest.raises(update_check.UpdateCheckError) as excinfo:
        update_check.latest_tag()

    assert f"HTTP {code}" in str(excinfo.value)


@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.URLError("getaddrinfo failed"),  # DNS / 代理不通
        TimeoutError("timed out"),  # 超时(TimeoutError 是 OSError 子类)
        ConnectionResetError("connection reset"),
        OSError("network unreachable"),
        ValueError("unknown url type"),  # build_opener 之外的坏输入
    ],
)
def test_latest_tag_wraps_network_failures(failure: Exception, install_opener) -> None:
    """网络类异常统一折成 UpdateCheckError,消息里只留异常类型名。"""
    install_opener(failure)

    with pytest.raises(update_check.UpdateCheckError) as excinfo:
        update_check.latest_tag()

    message = str(excinfo.value)
    assert "无法连接 GitHub" in message
    assert type(failure).__name__ in message
    # 原始文本可能带本地代理 / 内网地址,不能回给页面
    assert str(failure) not in message
    assert excinfo.value.__cause__ is failure


def test_latest_tag_rejects_foreign_location(install_opener) -> None:
    """重定向必须落在本仓库的 /releases/tag/ 前缀下。"""
    install_opener(_http_error(302, "https://evil.example.com/v1.10.0"))

    with pytest.raises(update_check.UpdateCheckError) as excinfo:
        update_check.latest_tag()

    assert "重定向格式不符合预期" in str(excinfo.value)


@pytest.mark.parametrize("tag", ["bad tag", "v1.9.1;rm", "<script>", ""])
def test_latest_tag_rejects_illegal_tag(tag: str, install_opener) -> None:
    install_opener(_http_error(302, _tag_url(tag)))

    with pytest.raises(update_check.UpdateCheckError) as excinfo:
        update_check.latest_tag()

    assert "版本号格式不符合预期" in str(excinfo.value)


# ---------------------------------------------------------------- check() 结果


@pytest.mark.parametrize(
    ("local", "remote", "has_update"),
    [
        ("1.9.1", "1.10.0", True),  # 位次比较:10 > 9,不能按字符串
        ("1.9.1", "2.0.0", True),
        ("1.9.1", "1.9.1", False),  # 已是最新
        ("1.10.0", "1.9.1", False),  # 本地比远端新(本地开发版 / 回滚)
        ("2.0.0", "1.99.99", False),
    ],
)
def test_check_compares_versions(
    local: str, remote: str, has_update: bool, install_opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(version, "__version__", local)
    install_opener(_http_error(302, _tag_url(f"v{remote}")))

    result = update_check.check()

    assert result["ok"] is True
    assert result["current"] == local
    assert result["latest"] == f"v{remote}"
    assert result["has_update"] is has_update
    assert "message" not in result  # 能比对时不塞提示文案


def test_check_result_contract(install_opener) -> None:
    """页面按这套字段渲染,缺一个就会显示空白而不是报错。"""
    install_opener(_http_error(302, _tag_url("v1.10.0")))

    result = update_check.check()

    assert set(result) == {
        "ok",
        "current",
        "latest",
        "has_update",
        "release_url",
        "releases_url",
        "frozen",
        "checked_at",
    }
    assert result["current"] == version.__version__
    assert result["release_url"] == _tag_url("v1.10.0")
    assert result["releases_url"] == version.RELEASES_URL
    assert isinstance(result["frozen"], bool)
    # 时间戳要能重新解析,页面直接显示这一串
    assert datetime.fromisoformat(result["checked_at"]).tzinfo is not None


@pytest.mark.parametrize(
    "make_outcome",
    [
        lambda: _http_error(404),
        lambda: _http_error(500),
        lambda: urllib.error.URLError("getaddrinfo failed"),
        lambda: TimeoutError("timed out"),
        lambda: _http_error(302, "https://example.com/nope"),
        lambda: _http_error(302, _tag_url("bad tag")),
    ],
    ids=["http-404", "http-500", "dns", "timeout", "foreign-location", "illegal-tag"],
)
def test_check_degrades_quietly_on_failure(make_outcome, install_opener) -> None:
    """离线 / 超时 / 4xx·5xx / 响应异常:只给一句人话,不抛异常、不假装最新。"""
    install_opener(make_outcome())

    result = update_check.check()

    assert result["ok"] is False
    assert result["message"]  # 页面要显示的原因
    assert result["latest"] is None
    assert result["has_update"] is None  # 不能把失败降级成「已是最新」
    assert result["release_url"] is None
    assert result["current"] == version.__version__


def test_check_reports_unparseable_local_version(
    install_opener, monkeypatch: pytest.MonkeyPatch
) -> None:
    """本地版本不是三段数字(开发版写 `1.9` 之类):照常返回远端 tag,但说不比对。"""
    monkeypatch.setattr(version, "__version__", "1.9")
    install_opener(_http_error(302, _tag_url("v1.10.0")))

    result = update_check.check()

    assert result["ok"] is True
    assert result["latest"] == "v1.10.0"
    assert result["has_update"] is None
    assert "三段数字" in result["message"]


def test_check_reports_unparseable_remote_tag(install_opener) -> None:
    """tag 形状合法(字符集通过)但不是 x.y.z:同样只提示,不猜。"""
    install_opener(_http_error(302, _tag_url("release-2026")))

    result = update_check.check()

    assert result["latest"] == "release-2026"
    assert result["has_update"] is None
    assert "三段数字" in result["message"]
