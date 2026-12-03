"""tools/make_release.py —— 打两个发布包(都在 `data/preview/dist/` 下)。

1. **源码包** `Casebook-<版本>.zip`
   `git archive HEAD`,带 `Casebook/` 前缀;只保留运行需要的东西 ——
   开发者文档 / 占位目录靠 `.gitattributes` 的 `export-ignore` 挡掉,
   再塞一份中文 `安装说明.txt`(来自 `docs/install-text.txt`)。
2. **Windows 包** `Casebook-windows-x64.zip`
   桌面壳 onedir 产物整个目录(`Casebook-Desktop.exe` + `_internal/`)+
   `安装说明.txt` + `LICENSE` + `DISCLAIMER.md`,解压出来是一个 `Casebook` 文件夹,
   给不装 Python 的同学用。自带窗口,不依赖本机浏览器。

> 为什么是 onedir 而不是单文件:单文件包要先把自身解到临时目录,在受限环境里
> 会直接报 `Could not create temporary directory!`;目录版省掉这一步,也和
> pythonnet 的 .NET 运行时解析更合得来。

版本号取自 `app/version.py`(运行期与发布包共用一处),不在本脚本里另写一份。

```bash
python -m tools.build_exe --desktop --onedir   # 先出 onedir 桌面版
python -m tools.make_release                   # 再打两个包(会打印大小与 SHA-256)
```

上传与 Release 说明由发布流程负责(见 `docs/install.md`),本脚本只管出包。
"""

from __future__ import annotations

import hashlib
import subprocess
import zipfile
from pathlib import Path

from app import version

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "data" / "preview" / "dist"
TXT_SRC = ROOT / "docs" / "install-text.txt"
TXT_NAME = "安装说明.txt"
PREFIX = "Casebook"
DESKTOP_DIR = DIST / "Casebook-Desktop"
DESKTOP_EXE = DESKTOP_DIR / "Casebook-Desktop.exe"
VERSION = version.__version__


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _txt_bytes() -> bytes:
    """`安装说明.txt` 的字节内容。

    仓库里是 LF,但下载的人是拿记事本打开的 —— 统一转成 CRLF,
    免得老系统上整份文档挤成一行。
    """
    raw = TXT_SRC.read_bytes().replace(b"\r\n", b"\n")
    return raw.replace(b"\n", b"\r\n")


def _add_file(zip_path: Path, arcname: str, content: bytes) -> None:
    """往已有 zip 里加一个文件(git archive 不支持指定目标路径,只能改写一遍)。"""
    tmp = zip_path.with_name(zip_path.name + ".tmp")
    with zipfile.ZipFile(zip_path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        zout.writestr(arcname, content)
    tmp.replace(zip_path)


def build_source_zip() -> Path:
    out = DIST / f"{PREFIX}-{VERSION}.zip"
    out.unlink(missing_ok=True)
    subprocess.run(
        ["git", "archive", "--format=zip", f"--prefix={PREFIX}/", "-o", str(out), "HEAD"],
        cwd=str(ROOT),
        check=True,
    )
    _add_file(out, f"{PREFIX}/{TXT_NAME}", _txt_bytes())
    return out


def build_exe_zip() -> Path:
    out = DIST / f"{PREFIX}-windows-x64.zip"
    if not DESKTOP_EXE.is_file():
        raise FileNotFoundError(
            f"没有桌面版产物,先跑 python -m tools.build_exe --desktop --onedir:{DESKTOP_EXE}"
        )
    out.unlink(missing_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(DESKTOP_DIR.rglob("*")):
            if path.is_file():
                z.write(path, f"{PREFIX}/{path.relative_to(DESKTOP_DIR).as_posix()}")
        z.writestr(f"{PREFIX}/{TXT_NAME}", _txt_bytes())
        z.write(ROOT / "LICENSE", f"{PREFIX}/LICENSE")
        # 数据与工程免责声明:内置参数表随包分发,声明必须跟着走
        z.write(ROOT / "DISCLAIMER.md", f"{PREFIX}/DISCLAIMER.md")
    return out


def main() -> int:
    if not TXT_SRC.is_file():
        print("缺少中文说明:", TXT_SRC)
        return 1
    DIST.mkdir(parents=True, exist_ok=True)
    for path in (build_source_zip(), build_exe_zip()):
        size = path.stat().st_size
        print(f"{path.name}:{size:,} 字节(约 {size / 1024 / 1024:.2f} MB),SHA-256 {_sha256(path)}")
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
        roots = sorted({n.split("/")[1] for n in names if n.count("/") >= 1})
        print(f"  文件 {len(names)} 个;根目录下:{'、'.join(roots)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
