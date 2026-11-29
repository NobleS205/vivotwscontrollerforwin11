"""桌面快捷方式（v3.33）：解压后双击桌面图标就能用，不必再点 run.bat。

两条触发路径，共用同一份实现：

1. `build.bat` 打包完成后 → `python -m ui.shortcut VivoPodsCC.exe`；
2. EXE 每次启动 → `ensure_desktop_shortcut()` 检查一遍（首次 / 换了目录时补上）。

几个刻意的取舍：

- **用 PowerShell 的 `WScript.Shell`**，不依赖 pywin32 / 第三方库。`-Command`
  内联脚本不受执行策略（ExecutionPolicy）限制，组策略只锁 .ps1 文件。
- **桌面目录读注册表**：OneDrive 会把桌面重定向到 `...\\OneDrive\\桌面`，
  直接拼 `%USERPROFILE%\\Desktop` 会建到一个用户根本看不到的目录里。
- **不重复打扰**：快捷方式还在、且指向当前 exe 就什么都不做；用户自己删掉了
  就记在配置里，下次不再自动冒出来（换了目录 / 重新解压会重新建）。
- 本模块**不 import PySide6**，`python -m ui.shortcut` 走命令行时不拖 Qt。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

IS_WINDOWS = sys.platform == "win32"

#: 桌面上的快捷方式文件名（用户看到的图标名）
LNK_NAME = "VivoPods Controller.lnk"
#: 快捷方式「属性 → 备注」
DESCRIPTION = "vivo / iQOO 与华为耳机的桌面控制台"

#: 打包成 console=False 后，任何子进程都会闪一下黑框，必须显式隐藏
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

#: 注册表里桌面路径的两种存法：Shell Folders 已展开，User Shell Folders 常带变量
_DESKTOP_KEYS = (
    r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
    r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
)


# --------------------------------------------------------------------------- #
# 路径
# --------------------------------------------------------------------------- #
def exe_path() -> str:
    """当前可执行文件；源码运行（python app.py）返回空串。

    源码运行时 `sys.executable` 是 python.exe，拿它建快捷方式只会得到
    一个「双击弹 Python 黑框」的图标，所以这里直接返回空。
    """
    if not getattr(sys, "frozen", False):
        return ""
    try:
        return os.path.abspath(sys.executable)
    except Exception:
        return ""


def desktop_dir() -> str:
    """桌面目录：优先注册表（兼容 OneDrive / 自定义位置），再退回用户目录。"""
    if IS_WINDOWS:
        for key_path in _DESKTOP_KEYS:
            try:
                import winreg

                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                    value, _ = winreg.QueryValueEx(key, "Desktop")
                path = os.path.expandvars(str(value)).strip()
                if path:
                    return path
            except Exception:
                continue
    profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    return os.path.join(profile, "Desktop")


def lnk_path(name: str = LNK_NAME) -> str:
    return os.path.join(desktop_dir(), name)


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(
        os.path.normpath(b))


# --------------------------------------------------------------------------- #
# PowerShell
# --------------------------------------------------------------------------- #
_PS_TEMPLATE = """
$ErrorActionPreference = 'Stop'
$lnk = @LNK@
$exe = @EXE@
$w = New-Object -ComObject WScript.Shell
$write = $true
if (-not @FORCE@ -and (Test-Path -LiteralPath $lnk)) {
  try {
    if ($w.CreateShortcut($lnk).TargetPath -ieq $exe) { $write = $false }
  } catch { }
}
if ($write) {
  $s = $w.CreateShortcut($lnk)
  $s.TargetPath = $exe
  $s.WorkingDirectory = @WORKDIR@
  $s.IconLocation = ($exe + ',0')
  $s.Description = @DESC@
  $s.Save()
  Write-Output 'created'
} else {
  Write-Output 'exists'
}
"""


def _ps_quote(text: str) -> str:
    """PowerShell 单引号字符串：内部单引号写两遍。"""
    return "'" + str(text).replace("'", "''") + "'"


def _powershell_exe() -> str:
    found = shutil.which("powershell") or shutil.which("powershell.exe")
    if found:
        return found
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    return os.path.join(root, "System32", "WindowsPowerShell", "v1.0",
                        "powershell.exe")


def _run_powershell(script: str, timeout: float = 30.0) -> tuple[bool, str]:
    exe = _powershell_exe()
    if not exe or not os.path.isfile(exe):
        return False, "找不到 powershell.exe"
    try:
        proc = subprocess.run(
            [exe, "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=_CREATE_NO_WINDOW)
    except Exception as exc:
        return False, f"调用 PowerShell 失败：{exc}"
    if proc.returncode != 0:
        err = (proc.stderr or "").strip()
        return False, err or f"PowerShell 退出码 {proc.returncode}"
    return True, (proc.stdout or "").strip() or "ok"


# --------------------------------------------------------------------------- #
# 创建
# --------------------------------------------------------------------------- #
def create_shortcut(exe: str = "", force: bool = False) -> tuple[bool, str]:
    """在桌面建 / 修正一个指向 `exe` 的快捷方式。

    `force=False` 时，若快捷方式已存在且目标一致就原样保留（不动用户手工
    改过的图标位置、固定到任务栏等）。返回 `(是否成功, 说明)`。
    """
    if not IS_WINDOWS:
        return False, "仅 Windows 支持"
    target = os.path.abspath(exe or exe_path())
    if not target or not os.path.isfile(target):
        return False, f"找不到可执行文件：{target}"

    link = lnk_path()
    try:
        os.makedirs(os.path.dirname(link), exist_ok=True)
    except Exception:
        pass

    script = (
        _PS_TEMPLATE
        .replace("@LNK@", _ps_quote(link))
        .replace("@EXE@", _ps_quote(target))
        .replace("@WORKDIR@", _ps_quote(os.path.dirname(target)))
        .replace("@DESC@", _ps_quote(DESCRIPTION))
        .replace("@FORCE@", "$true" if force else "$false")
    )
    ok, msg = _run_powershell(script)
    if not ok:
        return False, msg
    if not os.path.exists(link):
        return False, f"快捷方式未生成：{link}"
    return True, msg


def ensure_desktop_shortcut(prev_target: str = "") -> str:
    """启动时检查桌面快捷方式，返回应写回配置的目标路径（空串 = 不适用）。

    决策顺序：

    - 快捷方式存在 → 由 `create_shortcut` 判断要不要改指（换目录时会改）；
    - 快捷方式不存在，且配置里记着同一个 exe → 用户自己删的，尊重，不重建；
    - 其余 → 新建。
    """
    if not IS_WINDOWS:
        return ""
    target = exe_path()
    if not target or not os.path.isfile(target):
        return ""
    if not os.path.exists(lnk_path()) and prev_target and _same(prev_target, target):
        return prev_target
    ok, _ = create_shortcut(target)
    return target if ok else prev_target


# --------------------------------------------------------------------------- #
# 命令行：build.bat 打包完调用
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    target = args[0] if args else exe_path()
    if not target:
        print("usage: python -m ui.shortcut <path-to-exe>")
        return 2
    ok, msg = create_shortcut(target, force=True)
    print(f"{'OK' if ok else 'FAIL'}: {lnk_path()} -> {os.path.abspath(target)}"
          f"  [{msg}]")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
