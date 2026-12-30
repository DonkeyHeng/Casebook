"""tools/build_exe.py —— 打 Windows 单文件 exe(PyInstaller)。

两种产物:

* 默认:浏览器版 `data/preview/dist/Casebook.exe`(双击起服务 → 用 Edge 的 --app 窗口);
* `--desktop`:桌面壳版 `data/preview/dist/Casebook-Desktop.exe`(内置 WebView2 窗口,
  不依赖本机浏览器,入口 `app/desktop.py`)。

```bash
python -m tools.build_exe            # 浏览器版
python -m tools.build_exe --desktop  # 桌面壳版
python -m tools.build_exe --check    # 只检查 PyInstaller 装没装
```

版本资源与 Authenticode 签名:

* 版本号唯一来源是 `app/version.py` 的 `__version__`。打包前由
  `generate_version_file()` 生成 PyInstaller 的 `--version-file` 资源
  (FileVersion / ProductVersion / FileDescription / ProductName 等),
  exe 属性里看到的版本与程序内版本一致。
* 代码签名是可选的:未配置时只打印提示、构建照常完成。需要时用环境变量配置
  (`CASEBOOK_` 前缀优先,也认不带前缀的同名变量):

  ```bat
  set SIGNTOOL=C:\\Program Files (x86)\\Windows Kits\\10\\bin\\x64\\signtool.exe
  set CERT_PFX=D:\\certs\\casebook.pfx
  set CERT_PASSWORD=******
  set TIMESTAMP_URL=http://timestamp.digicert.com
  python -m tools.build_exe --desktop --onedir
  ```

  不想把 .pfx / 密码放进环境时,改用证书存储里的指纹:`set CERT_SHA1=<40 位指纹>`
  (此时不用 `CERT_PFX` / `CERT_PASSWORD`)。`TIMESTAMP_URL` 默认是 DigiCert 的
  RFC 3161 时间戳地址。签名命令固定带 `/fd sha256 /tr <时间戳> /td sha256`;
  证书与密码绝不写进仓库。加 `--require-sign` 则要求签名必须完成,配置不全或
  签名失败都会让构建失败(发版建议加)。

两个说明:

* PyInstaller 需要一个普通脚本当入口,而项目的入口是 `python -m app.api`
  (`app/api/__main__.py`),所以这里临时生成一个入口脚本,放在
  `data/preview/build/` 下(已被 `.gitignore` 覆盖),不打进仓库。
* 静态文件(`app/web`)、图标(`assets`)、示例工况库(`samples/`)都塞进包里;
  运行时 `app/paths.py` 会把只读资源指到解包目录,把 `data/` 指到 exe 旁边。
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app import version as app_version

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "data" / "preview" / "dist"
BUILD = ROOT / "data" / "preview" / "build"
EXE_NAME = "Casebook"
APP_NAME = "Casebook"
FILE_DESCRIPTION = "Casebook - Aspen Plus 工况本地管理与设计选型工具"
LEGAL_COPYRIGHT = "Copyright (c) Casebook contributors. Licensed under Apache-2.0."
DEFAULT_TIMESTAMP_URL = "http://timestamp.digicert.com"

ENTRY = '''# -*- coding: utf-8 -*-
"""PyInstaller 入口:默认 `python -m app.api`,带 `--mcp` 时走 MCP stdio(由 build_exe.py 生成)。"""
import sys

if "--mcp" in sys.argv[1:]:
    from app.mcp.server import main as mcp_main

    sys.exit(mcp_main([a for a in sys.argv[1:] if a != "--mcp"]))

from app.api.server import main

sys.exit(main())
'''

ENTRY_DESKTOP = '''# -*- coding: utf-8 -*-
"""PyInstaller 入口:等价于 `python -m app.desktop`(由 tools/build_exe.py 生成)。"""
import sys

from app.desktop import main

sys.exit(main())
'''


def parse_version_tuple(version: str) -> tuple[int, int, int, int]:
    """把 `1.13.0` / `1.13.0-rc.1` 解析成 Windows 文件版本用的 4 段整数。

    只取版本串开头的数字段,预发布后缀不进入文件版本;缺的段补 0。
    """
    match = re.match(r"^\s*v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?", str(version))
    if not match:
        raise ValueError(f"无法从版本号解析出数字段:{version!r}(应形如 1.13.0)")
    parts = [int(group) if group is not None else 0 for group in match.groups()]
    return (parts[0], parts[1], parts[2], parts[3])


def render_version_resource(
    version: str | None = None,
    *,
    exe_name: str = f"{EXE_NAME}.exe",
    description: str = FILE_DESCRIPTION,
    product_name: str = APP_NAME,
    company_name: str = APP_NAME,
    copyright_text: str = LEGAL_COPYRIGHT,
) -> str:
    """生成 PyInstaller `--version-file` 文本(Windows VS_VERSION_INFO 资源)。

    返回的是 PyInstaller 能 `eval` 的 `VSVersionInfo(...)` 表达式;版本号缺省取
    `app/version.py` 的 `__version__`,不另写一份。
    """
    version = app_version.__version__ if version is None else str(version)
    numbers = parse_version_tuple(version)
    file_version = ".".join(str(n) for n in numbers)
    internal_name = Path(exe_name).stem or product_name
    fields = [
        ("CompanyName", company_name),
        ("FileDescription", description),
        ("FileVersion", file_version),
        ("InternalName", internal_name),
        ("LegalCopyright", copyright_text),
        ("OriginalFilename", exe_name),
        ("ProductName", product_name),
        ("ProductVersion", version),
    ]
    lines = [
        "# UTF-8",
        "# -*- coding: utf-8 -*-",
        "# 由 tools/build_exe.py 根据 app/version.py 自动生成;请勿手工修改。",
        "VSVersionInfo(",
        "  ffi=FixedFileInfo(",
        f"    filevers={numbers!r},",
        f"    prodvers={numbers!r},",
        "    mask=0x3f,",
        "    flags=0x0,",
        "    OS=0x40004,",
        "    fileType=0x1,",
        "    subtype=0x0,",
        "    date=(0, 0),",
        "  ),",
        "  kids=[",
        "    StringFileInfo(",
        "      [",
        "        StringTable(",
        "          '040904B0',",
        "          [",
        *[f"            StringStruct({key!r}, {value!r})," for key, value in fields],
        "          ],",
        "        )",
        "      ]",
        "    ),",
        "    VarFileInfo([VarStruct('Translation', [1033, 1200])]),",
        "  ],",
        ")",
    ]
    return "\n".join(lines) + "\n"


def generate_version_file(
    path: str | Path,
    version: str | None = None,
    *,
    exe_name: str = f"{EXE_NAME}.exe",
    description: str = FILE_DESCRIPTION,
    product_name: str = APP_NAME,
    company_name: str = APP_NAME,
    copyright_text: str = LEGAL_COPYRIGHT,
) -> Path:
    """把版本资源写到 `path`(UTF-8),返回该路径。可单独单测,不依赖 PyInstaller。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        render_version_resource(
            version,
            exe_name=exe_name,
            description=description,
            product_name=product_name,
            company_name=company_name,
            copyright_text=copyright_text,
        ),
        encoding="utf-8",
    )
    return target


@dataclass(frozen=True)
class SigningConfig:
    """一次 Authenticode 签名所需的配置;证书与密码只来自环境变量,不进仓库。"""

    signtool: str
    cert_pfx: Path | None = None
    cert_password: str | None = None
    cert_sha1: str | None = None
    timestamp_url: str = DEFAULT_TIMESTAMP_URL

    def command(self, exe: str | Path) -> list[str]:
        """拼出 `signtool sign /fd sha256 /tr <URL> /td sha256 ... <exe>` 参数表。"""
        cmd = [
            self.signtool,
            "sign",
            "/fd",
            "sha256",
            "/tr",
            self.timestamp_url,
            "/td",
            "sha256",
        ]
        if self.cert_pfx is not None:
            cmd += ["/f", str(self.cert_pfx)]
            if self.cert_password:
                cmd += ["/p", self.cert_password]
        else:
            cmd += ["/sha1", self.cert_sha1 or ""]
        cmd.append(str(exe))
        return cmd

    def display_command(self, exe: str | Path) -> str:
        """打印用的命令行:`/p` 后的密码替换成 `***`,避免口令进日志。"""
        return redact_command(self.command(exe))


def redact_command(cmd: list[str]) -> str:
    """把 signtool 命令行里的 `/p <密码>` 脱敏后转成一行文本。"""
    masked: list[str] = []
    hide_next = False
    for token in cmd:
        if hide_next:
            masked.append("***")
            hide_next = False
        elif token.lower() == "/p":
            masked.append(token)
            hide_next = True
        else:
            masked.append(token)
    return subprocess.list2cmdline(masked)


def _env_value(environ: Mapping[str, str], name: str, *, strip: bool = True) -> str:
    """按 `CASEBOOK_<NAME>` → `<NAME>` 的顺序取环境变量;空值当作没设置。"""
    for key in (f"CASEBOOK_{name}", name):
        raw = environ.get(key)
        if raw is None:
            continue
        value = raw.strip() if strip else raw
        if value:
            return value
    return ""


def _resolve_signtool(raw: str) -> str | None:
    """把 SIGNTOOL 解析成可执行文件路径;空值则从 PATH 找 `signtool`。"""
    cleaned = raw.strip().strip('"')
    if cleaned:
        candidate = Path(cleaned).expanduser()
        if candidate.is_file():
            return str(candidate)
        return shutil.which(cleaned)
    return shutil.which("signtool")


def load_signing_config(
    environ: Mapping[str, str] | None = None,
) -> tuple[SigningConfig | None, str]:
    """从环境变量解析签名配置,返回 `(配置, 提示)`。

    没配任何签名变量 → `(None, 可选签名提示)`;只配了一半(只设了 SIGNTOOL、
    没有证书,或 pfx 文件不存在、找不到 signtool)→ `(None, 缺什么说明)`。
    这两种情况都只提示、不抛异常,普通构建继续;配置完整才返回 `SigningConfig`。
    """
    env = os.environ if environ is None else environ
    signtool_raw = _env_value(env, "SIGNTOOL")
    pfx_raw = _env_value(env, "CERT_PFX").strip('"')
    sha1_raw = _env_value(env, "CERT_SHA1").replace(" ", "")
    password = _env_value(env, "CERT_PASSWORD", strip=False) or None
    timestamp_raw = _env_value(env, "TIMESTAMP_URL")

    if not any((signtool_raw, pfx_raw, sha1_raw, password, timestamp_raw)):
        return None, (
            "提示:未配置 Authenticode 代码签名(可选:设置 CERT_PFX + CERT_PASSWORD "
            "或 CERT_SHA1,必要时设置 SIGNTOOL),本次产物不签名。"
        )

    if not pfx_raw and not sha1_raw:
        return None, (
            "提示:未签名 —— 缺少代码签名证书(设置 CERT_PFX 指向 .pfx 文件,"
            "或设置 CERT_SHA1 为证书指纹);构建继续。"
        )

    timestamp_url = timestamp_raw or DEFAULT_TIMESTAMP_URL
    if not re.match(r"^https?://\S+$", timestamp_url):
        return None, (
            f"提示:未签名 —— TIMESTAMP_URL 必须是 http(s) 地址,当前为 {timestamp_url!r};构建继续。"
        )

    pfx: Path | None = None
    if pfx_raw:
        pfx = Path(pfx_raw).expanduser()
        if not pfx.is_file():
            return None, f"提示:未签名 —— 找不到 CERT_PFX 指定的证书文件:{pfx};构建继续。"
        sha1_raw = ""

    signtool = _resolve_signtool(signtool_raw)
    if signtool is None:
        wanted = signtool_raw or "signtool"
        return None, (
            f"提示:未签名 —— 找不到 signtool({wanted});请设置 SIGNTOOL 为 signtool.exe "
            "的完整路径或把它加入 PATH;构建继续。"
        )

    config = SigningConfig(
        signtool=signtool,
        cert_pfx=pfx,
        cert_password=password if pfx is not None else None,
        cert_sha1=None if pfx is not None else sha1_raw,
        timestamp_url=timestamp_url,
    )
    return config, ""


def sign_executable(
    exe: str | Path,
    config: SigningConfig,
    *,
    runner: Callable[..., Any] = subprocess.run,
) -> int:
    """调用 signtool 给 exe 签名;返回 0 表示成功。`runner` 可替换,便于单测。"""
    cmd = config.command(exe)
    print("代码签名:", redact_command(cmd))
    try:
        proc = runner(cmd, check=False)
    except OSError as exc:
        print(f"签名失败:无法启动 signtool({exc});产物保持未签名。")
        return 1
    code = getattr(proc, "returncode", 1)
    if code == 0:
        print("Authenticode 签名完成(SHA-256 摘要 + RFC 3161 时间戳)。")
        return 0
    code = int(code) if isinstance(code, int) and code > 0 else 1
    print(f"签名失败:signtool 退出码 {code};产物保持未签名。")
    return code


def apply_signing(
    exe: str | Path,
    config: SigningConfig | None,
    *,
    require: bool = False,
    runner: Callable[..., Any] = subprocess.run,
) -> int:
    """按配置签名;未配置时返回 0(`require=True` 时返回 2 让构建失败)。"""
    if config is None:
        if require:
            print("--require-sign:代码签名未完成,构建失败。")
            return 2
        return 0
    return sign_executable(exe, config, runner=runner)


def _pyinstaller_ok() -> bool:
    try:
        out = subprocess.run(
            [sys.executable, "-m", "PyInstaller", "--version"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except Exception:
        return False
    if out.returncode != 0:
        return False
    print("PyInstaller:", out.stdout.strip())
    return True


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    desktop = "--desktop" in argv
    # 桌面壳默认不带控制台;打包出错排查时用 --console 打一个看得见报错的版本
    console = "--console" in argv
    # 排查打包问题时用 --onedir:产物是一整个目录(不压缩、退出不清临时目录),能逐个比对文件
    onedir = "--onedir" in argv
    # 发版时要求签名必须完成;普通构建不加这个开关,缺证书只提示不失败
    require_sign = "--require-sign" in argv
    if not _pyinstaller_ok():
        print("没有 PyInstaller。先装(只有开发需要,不进 requirements.txt):")
        print(f"    {sys.executable} -m pip install pyinstaller")
        return 1
    if desktop:
        try:
            import webview  # noqa: F401
        except Exception:
            print("桌面壳版还需要 pywebview(打进包里的窗口库):")
            print(f"    {sys.executable} -m pip install pywebview")
            return 1
    import importlib.util

    if importlib.util.find_spec("mcp") is None:
        print("缺少 MCP SDK(mcp==2.4.1)。先安装:")
        print(f"    {sys.executable} -m pip install -r requirements-mcp.txt")
        return 1
    if "--check" in argv:
        return 0

    sign_config, sign_notice = load_signing_config()
    if sign_notice:
        print(sign_notice)
    if require_sign and sign_config is None:
        print("--require-sign:签名配置不完整,构建终止。")
        return 2

    BUILD.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(parents=True, exist_ok=True)
    entry = BUILD / ("entry_desktop.py" if desktop else "entry.py")
    entry.write_text(ENTRY_DESKTOP if desktop else ENTRY, encoding="utf-8")
    name = f"{EXE_NAME}-Desktop" if desktop else EXE_NAME
    if desktop and console:
        name += "-console"
    version_text = app_version.__version__
    version_file = generate_version_file(BUILD / "version_info.txt", exe_name=f"{name}.exe")
    print(f"版本资源:v{version_text} → {version_file}")

    sep = os.pathsep  # Windows 上是 ';'
    args = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir" if onedir else "--onefile",
        # 浏览器版留控制台:起不来时错误要看得见。桌面壳版是窗口程序,日志落 desktop.log
        "--console" if (console or not desktop) else "--windowed",
        "--name",
        name,
        "--icon",
        str(ROOT / "assets" / "app-icon.ico"),
        "--version-file",
        str(version_file),
        "--add-data",
        f"{ROOT / 'app' / 'web'}{sep}app/web",
        "--add-data",
        f"{ROOT / 'assets'}{sep}assets",
        # 内置工程参数表(只含数值):管道与换热器选型的默认数据,缺了会退回"未录入"
        "--add-data",
        f"{ROOT / 'datasets'}{sep}datasets",
        "--add-data",
        f"{ROOT / 'samples' / 'case-23-error.db'}{sep}samples",
        # 标准表格式模板(只有表头与虚构示例值):「下载 CSV 模板」与填写提示词要读它
        "--add-data",
        f"{ROOT / 'samples' / 'pipe-standards-template'}{sep}samples/pipe-standards-template",
        # 两册《计算说明书》:管道页 / 泵页的「导出计算书」直接下发这两份 Word
        "--add-data",
        f"{ROOT / 'docs' / 'casebook-pipe-calc-manual.docx'}{sep}docs",
        "--add-data",
        f"{ROOT / 'docs' / 'casebook-pump-calc-manual.docx'}{sep}docs",
        # 显式收集全部 app 子模块:db 拆成子包、services 与 mcp 工具含函数内惰性 import
        "--collect-submodules",
        "app",
        # mcp.cli 依赖可选包 typer(缺了在 import 时 sys.exit(1)),不能整包 --collect-submodules mcp;
        # 改为收集运行期子包并显式排除 mcp.cli
        "--hidden-import",
        "mcp",
        "--exclude-module",
        "mcp.cli",
        *[
            flag
            for pkg in (
                "mcp.server",
                "mcp.client",
                "mcp.shared",
                "mcp.types",
                "mcp.extensions",
                "mcp.os",
            )
            for flag in ("--collect-submodules", pkg)
        ],
        "--collect-submodules",
        "mcp_types",
        "--paths",
        str(ROOT),
        "--distpath",
        str(DIST),
        "--workpath",
        str(BUILD),
        "--specpath",
        str(BUILD),
        str(entry),
    ]
    if desktop:
        # pywebview 的窗口后端与它的静态资源(js / WebView2 加载器)不是普通 import,
        # PyInstaller 的分析看不见,必须整包收进来
        args[args.index("--name") : args.index("--name")] = [
            "--collect-all",
            "webview",
            "--collect-all",
            "pythonnet",
            # clr_loader 是 pythonnet 的引导层:少了它,冻结后报
            # "Failed to resolve Python.Runtime.Loader.Initialize"
            "--collect-all",
            "clr_loader",
            "--copy-metadata",
            "pythonnet",
            "--copy-metadata",
            "clr-loader",
            "--hidden-import",
            "clr",
        ]
    print(f"打包中({name},第一次要 1–3 分钟)…")
    proc = subprocess.run(args, cwd=str(ROOT), check=False)
    if proc.returncode != 0:
        print("打包失败,退出码:", proc.returncode)
        return proc.returncode

    exe = (DIST / name / f"{name}.exe") if onedir else (DIST / f"{name}.exe")
    if not exe.is_file():
        print("没找到产物:", exe)
        return 1
    sign_code = apply_signing(exe, sign_config, require=require_sign)
    if sign_code != 0:
        print("签名阶段失败,构建中止:", exe)
        return sign_code
    blob = exe.read_bytes()
    print()
    print("产物:", exe)
    print("大小:%.1f MB" % (len(blob) / 1024 / 1024))
    print("SHA-256:", hashlib.sha256(blob).hexdigest().upper())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
