"""构建脚本:EXE 版本资源生成与可选 Authenticode 签名。

版本号来自 app/version.py,不依赖网络或真实证书;签名用假 runner 验证参数与脱敏。
"""

from __future__ import annotations

import ast
import contextlib
import io
from pathlib import Path
from types import SimpleNamespace

from app import version as app_version
from tests._harness import check, check_eq, skip
from tools import build_exe


def test_build_exe_parse_version_tuple() -> None:
    """版本串转 Windows 文件版本 4 段整数:缺段补 0,预发布后缀不进数字段。"""
    check_eq("版本:三段补成四段", build_exe.parse_version_tuple("1.13.0"), (1, 13, 0, 0))
    check_eq("版本:四段保留", build_exe.parse_version_tuple("2.0.1.7"), (2, 0, 1, 7))
    check_eq(
        "版本:预发布后缀不进文件版本",
        build_exe.parse_version_tuple("1.13.0-rc.1"),
        (1, 13, 0, 0),
    )
    check_eq("版本:两段也能解析", build_exe.parse_version_tuple("3.4"), (3, 4, 0, 0))
    raised = False
    try:
        build_exe.parse_version_tuple("not-a-version")
    except ValueError:
        raised = True
    check("版本:无法解析时抛 ValueError", raised)


def test_build_exe_version_resource(tmp_path: Path) -> None:
    """生成 VS_VERSION_INFO 文本:固定信息、字符串表、语言与翻译都齐全且语法合法。"""
    text = build_exe.render_version_resource("2.7.1", exe_name="Casebook-Desktop.exe")
    ast.parse(text)
    expected_bits = [
        "VSVersionInfo(",
        "FixedFileInfo(",
        "filevers=(2, 7, 1, 0)",
        "prodvers=(2, 7, 1, 0)",
        "OS=0x40004",
        "fileType=0x1",
        "'040904B0'",
        "StringStruct('FileVersion', '2.7.1.0')",
        "StringStruct('ProductVersion', '2.7.1')",
        "StringStruct('FileDescription'",
        "StringStruct('ProductName', 'Casebook')",
        "StringStruct('OriginalFilename', 'Casebook-Desktop.exe')",
        "StringStruct('InternalName', 'Casebook-Desktop')",
        "StringStruct('CompanyName', 'Casebook')",
        "StringStruct('LegalCopyright'",
        "VarStruct('Translation', [1033, 1200])",
    ]
    for bit in expected_bits:
        check(f"版本资源:包含 {bit}", bit in text, text[:200])

    out = build_exe.generate_version_file(
        tmp_path / "nested" / "version_info.txt", "2.7.1", exe_name="Casebook-Desktop.exe"
    )
    check("版本资源:生成文件返回路径", out == tmp_path / "nested" / "version_info.txt")
    check_eq("版本资源:写入 UTF-8 文本", out.read_text(encoding="utf-8"), text)

    try:
        from PyInstaller.utils.win32.versioninfo import load_version_info_from_text_file
    except Exception:
        skip("PyInstaller 可解析生成的版本资源", "未安装 PyInstaller")
        return
    info = load_version_info_from_text_file(str(out))
    table = info.kids[0].kids[0]
    check_eq("版本资源:StringTable 语言", table.name, "040904B0")
    fields = {s.name: s.val for s in table.kids}
    check_eq("版本资源:FileVersion 字段", fields["FileVersion"], "2.7.1.0")
    check_eq("版本资源:ProductVersion 字段", fields["ProductVersion"], "2.7.1")
    check_eq("版本资源:FileDescription 字段", fields["FileDescription"], build_exe.FILE_DESCRIPTION)
    check_eq("版本资源:ProductName 字段", fields["ProductName"], "Casebook")
    check_eq("版本资源:OriginalFilename 字段", fields["OriginalFilename"], "Casebook-Desktop.exe")
    ffi = info.ffi
    check_eq("版本资源:fileVersionMS", ffi.fileVersionMS, (2 << 16) | 7)
    check_eq("版本资源:fileVersionLS", ffi.fileVersionLS, (1 << 16) | 0)
    check_eq("版本资源:fileOS", ffi.fileOS, 0x40004)
    check_eq("版本资源:fileType", ffi.fileType, 1)
    check_eq("版本资源:Translation", info.kids[1].kids[0].kids, [1033, 1200])


def test_build_exe_version_defaults_to_app_version(tmp_path: Path) -> None:
    """不传版本号时从 app/version.py 取值,且不改写版本号本身。"""
    current = app_version.__version__
    text = build_exe.render_version_resource()
    numbers = build_exe.parse_version_tuple(current)
    file_version = ".".join(str(n) for n in numbers)
    check(
        f"版本资源:默认取 app.version({current})",
        f"StringStruct('ProductVersion', {current!r})" in text,
    )
    check(
        f"版本资源:FileVersion 由当前版本派生({file_version})",
        f"StringStruct('FileVersion', {file_version!r})" in text,
    )
    check("版本资源:filevers 由当前版本派生", f"filevers={numbers!r}" in text)
    path = build_exe.generate_version_file(tmp_path / "version_info.txt")
    check_eq("版本资源:默认生成文件与之相同", path.read_text(encoding="utf-8"), text)


def test_build_exe_signing_command() -> None:
    """signtool 参数:/fd sha256 /tr 时间戳 /td sha256,PFX 与指纹两种证书来源。"""
    pfx = Path("C:/certs/demo.pfx")
    config = build_exe.SigningConfig(
        signtool=r"C:\Tools\signtool.exe",
        cert_pfx=pfx,
        cert_password="top-secret-pw",
        timestamp_url="http://timestamp.example.test",
    )
    cmd = config.command("data/preview/dist/Casebook-Desktop.exe")
    check_eq("签名:首项是 signtool", cmd[0], r"C:\Tools\signtool.exe")
    check_eq("签名:子命令是 sign", cmd[1], "sign")
    check("签名:带 /fd sha256", "/fd" in cmd and cmd[cmd.index("/fd") + 1] == "sha256")
    check_eq("签名:带 /tr 时间戳", cmd[cmd.index("/tr") + 1], "http://timestamp.example.test")
    check("签名:带 /td sha256", "/td" in cmd and cmd[cmd.index("/td") + 1] == "sha256")
    check_eq("签名:PFX 路径", cmd[cmd.index("/f") + 1], str(pfx))
    check_eq("签名:密码参数", cmd[cmd.index("/p") + 1], "top-secret-pw")
    check_eq("签名:最后是待签 exe", cmd[-1], "data/preview/dist/Casebook-Desktop.exe")

    display = config.display_command("data/preview/dist/Casebook-Desktop.exe")
    check("签名:打印命令隐藏密码", "top-secret-pw" not in display and "***" in display, display)
    check("签名:打印命令保留 /p 标记", "/p" in display, display)

    no_pw = build_exe.SigningConfig(signtool="signtool.exe", cert_pfx=pfx)
    cmd_no_pw = no_pw.command("Casebook.exe")
    check("签名:无密码时不加 /p", "/p" not in cmd_no_pw)
    check_eq(
        "签名:默认时间戳地址",
        cmd_no_pw[cmd_no_pw.index("/tr") + 1],
        build_exe.DEFAULT_TIMESTAMP_URL,
    )

    thumbprint = "AB" * 20
    config2 = build_exe.SigningConfig(signtool="signtool.exe", cert_sha1=thumbprint)
    cmd2 = config2.command("Casebook.exe")
    check("签名:指纹模式不加 /f", "/f" not in cmd2)
    check("签名:指纹模式不加 /p", "/p" not in cmd2)
    check_eq("签名:指纹模式用 /sha1", cmd2[cmd2.index("/sha1") + 1], thumbprint)
    check("签名:指纹模式仍带 /fd /tr /td", all(flag in cmd2 for flag in ("/fd", "/tr", "/td")))


def test_build_exe_signing_env(tmp_path: Path) -> None:
    """环境变量解析:没配/缺证书只提示不抛异常;配置完整才启用;密码不写进提示。"""
    pfx = tmp_path / "demo.pfx"
    pfx.write_bytes(b"not-a-real-cert")
    signtool = tmp_path / "signtool.exe"
    signtool.write_bytes(b"")

    config, notice = build_exe.load_signing_config({})
    check("签名环境:空配置不启用", config is None)
    check("签名环境:空配置给出可选提示", "可选" in notice and "CERT_PFX" in notice, notice)

    config, notice = build_exe.load_signing_config({"SIGNTOOL": str(signtool)})
    check("签名环境:只给 SIGNTOOL 不启用", config is None)
    check(
        "签名环境:缺证书提示点名 CERT_PFX/CERT_SHA1",
        "CERT_PFX" in notice and "CERT_SHA1" in notice,
        notice,
    )

    config, notice = build_exe.load_signing_config(
        {"CERT_PFX": str(tmp_path / "missing.pfx"), "SIGNTOOL": str(signtool)}
    )
    check("签名环境:证书文件不存在时不启用", config is None)
    check("签名环境:提示找不到证书文件", "找不到" in notice and "CERT_PFX" in notice, notice)

    config, notice = build_exe.load_signing_config(
        {"CERT_PFX": str(pfx), "SIGNTOOL": str(tmp_path / "missing-signtool.exe")}
    )
    check("签名环境:找不到 signtool 时不启用", config is None)
    check("签名环境:提示找不到 signtool", "signtool" in notice, notice)

    env = {
        "SIGNTOOL": str(signtool),
        "CERT_PFX": str(pfx),
        "CERT_PASSWORD": "pw-123",
        "TIMESTAMP_URL": "https://tsa.example.test",
    }
    config, notice = build_exe.load_signing_config(env)
    check_eq("签名环境:完整 PFX 配置启用", config is not None, True)
    check_eq("签名环境:完整配置无提示", notice, "")
    assert config is not None
    check_eq("签名环境:PFX 路径", config.cert_pfx, pfx)
    check_eq("签名环境:密码进入配置", config.cert_password, "pw-123")
    check_eq("签名环境:自定义时间戳", config.timestamp_url, "https://tsa.example.test")
    cmd = config.command("Casebook.exe")
    check_eq("签名环境:命令带 /p", cmd[cmd.index("/p") + 1], "pw-123")

    config, notice = build_exe.load_signing_config(
        {"CERT_PFX": str(pfx), "SIGNTOOL": str(signtool)}
    )
    assert config is not None
    check("签名环境:不设密码也能启用 PFX", config.cert_password is None)
    check("签名环境:不设密码时命令无 /p", "/p" not in config.command("Casebook.exe"))

    prefixed = {
        "CASEBOOK_CERT_PFX": str(pfx),
        "CASEBOOK_SIGNTOOL": str(signtool),
        "CERT_PFX": str(tmp_path / "missing.pfx"),
    }
    config, notice = build_exe.load_signing_config(prefixed)
    check_eq("签名环境:CASEBOOK_ 前缀优先", config is not None and config.cert_pfx == pfx, True)
    check_eq("签名环境:前缀配置无提示", notice, "")

    config, notice = build_exe.load_signing_config(
        {
            "CERT_SHA1": " ".join(["AB"] * 20),
            "SIGNTOOL": str(signtool),
            "CERT_PASSWORD": "ignored-pw",
        }
    )
    check_eq("签名环境:指纹模式可启用", config is not None, True)
    assert config is not None
    check_eq("签名环境:指纹去空格归一化", config.cert_sha1, "AB" * 20)
    check_eq("签名环境:指纹模式不启用 PFX", config.cert_pfx, None)
    check_eq("签名环境:指纹模式不带密码", config.cert_password, None)
    check("签名环境:指纹模式命令用 /sha1", "/sha1" in config.command("Casebook.exe"))

    config, notice = build_exe.load_signing_config(
        {"CERT_PFX": str(pfx), "SIGNTOOL": str(signtool), "TIMESTAMP_URL": "ftp://bad"}
    )
    check("签名环境:非法时间戳不启用", config is None)
    check("签名环境:非法时间戳给出提示", "TIMESTAMP_URL" in notice, notice)
    check("签名环境:提示不泄露密码", "ignored-pw" not in notice and "pw-123" not in notice, notice)


def test_build_exe_signing_runner() -> None:
    """签名执行:成功/失败/启动异常的退出码,日志脱敏,缺配置时普通构建不失败。"""
    calls: list[list[str]] = []

    def ok_runner(cmd: list[str], check: bool = False) -> SimpleNamespace:
        calls.append(list(cmd))
        return SimpleNamespace(returncode=0)

    config = build_exe.SigningConfig(
        signtool="signtool.exe",
        cert_pfx=Path("C:/certs/demo.pfx"),
        cert_password="s3cr3t-pw",
    )
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = build_exe.sign_executable("Casebook.exe", config, runner=ok_runner)
    check_eq("签名执行:成功返回 0", code, 0)
    check_eq("签名执行:调用一次 signtool", len(calls), 1)
    check("签名执行:传入完整命令", calls and calls[0][-1] == "Casebook.exe")
    logged = out.getvalue()
    check("签名执行:日志不出现密码", "s3cr3t-pw" not in logged, logged)
    check("签名执行:日志出现脱敏标记", "***" in logged, logged)

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = build_exe.sign_executable(
            "Casebook.exe",
            config,
            runner=lambda cmd, check=False: SimpleNamespace(returncode=5),
        )
    check_eq("签名执行:失败返回 signtool 退出码", code, 5)
    check("签名执行:失败时说明原因", "退出码 5" in out.getvalue(), out.getvalue())

    def boom(cmd: list[str], check: bool = False) -> SimpleNamespace:
        raise OSError("signtool not runnable")

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = build_exe.sign_executable("Casebook.exe", config, runner=boom)
    check_eq("签名执行:启动失败返回 1", code, 1)
    check("签名执行:启动失败有清晰提示", "无法启动 signtool" in out.getvalue(), out.getvalue())

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = build_exe.apply_signing("Casebook.exe", None, require=False, runner=ok_runner)
    check_eq("签名执行:未配置时普通构建不失败", code, 0)
    check_eq("签名执行:未配置时不调用 runner", len(calls), 1)

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = build_exe.apply_signing("Casebook.exe", None, require=True, runner=ok_runner)
    check("签名执行:--require-sign 缺配置时返回非 0", code != 0)
    check("签名执行:--require-sign 缺配置时说明", "require-sign" in out.getvalue(), out.getvalue())

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = build_exe.apply_signing("Casebook.exe", config, require=False, runner=ok_runner)
    check_eq("签名执行:配置完整时调用签名", code, 0)
    check_eq("签名执行:apply_signing 也调用 runner", len(calls), 2)
