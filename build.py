"""SoundRoute · 编译 exe 脚本

用法：
    python build.py

说明：
    - 未安装 PyInstaller 时自动安装
    - 使用项目根目录的 SoundRoute.spec 打包（单文件、无控制台）
    - 产物：dist/SoundRoute.exe
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXE = ROOT / "dist" / "SoundRoute.exe"


def run(*args: str) -> int:
    print("$", " ".join(args))
    return subprocess.run(args, cwd=ROOT).returncode


def ensure_pyinstaller() -> None:
    try:
        import PyInstaller  # noqa: F401
        print("[ok] PyInstaller 已安装")
    except ImportError:
        print("[..] 正在安装 PyInstaller …")
        if run(sys.executable, "-m", "pip", "install", "pyinstaller") != 0:
            sys.exit("[x] PyInstaller 安装失败，请手动执行：python -m pip install pyinstaller")


def main() -> None:
    ensure_pyinstaller()
    spec = ROOT / "SoundRoute.spec"
    if not spec.exists():
        sys.exit("[x] 未找到 SoundRoute.spec")
    print("[..] 开始编译 …")
    rc = run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(spec))
    if rc != 0:
        sys.exit("[x] 编译失败")
    if not EXE.exists():
        sys.exit("[x] 编译结束但未找到 dist/SoundRoute.exe")
    print(f"[ok] 编译完成：{EXE}  ({EXE.stat().st_size / 1024 / 1024:.1f} MB)")


if __name__ == "__main__":
    main()
