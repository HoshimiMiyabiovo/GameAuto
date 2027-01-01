"""沙箱兼容的临时目录垫片（2026-11-22，只影响测试进程）。

背景：DSH workspace-write 沙箱下，Python tempfile.mkdtemp() /
TemporaryDirectory() 用 mode=0700 建目录 → 写出的是**受保护 DACL**（丢掉继承），
沙箱受限令牌拿不到任何授权 → 目录建完自己立刻写不进、读不了、删不掉
（WinError 5 / PermissionError，连 icacls 都 Access is denied）。
实测约 40 个套件在本机因此假红（suite_tool_manager / suite_sign_resilience /
suite_flow_diagnostics_annotate / suite_monthly_auto_schedule …）。

机制对照（受限令牌，工作区内实测）：
  os.mkdir(p) / os.mkdir(p, 0o755) / os.makedirs(p)  → 继承授权，可写可读可删
  os.mkdir(p, 0o700) / tempfile.mkdtemp()            → 受保护 DACL，全被拒
  tempfile.mkstemp / NamedTemporaryFile（文件）       → 正常（文件不受影响）

第二件事（2026-12-10）：临时根回退到 cwd。tempfile.gettempdir() 的候选表最后
一项就是 os.getcwd()——TEMP/TMP 缺失或都不可写时，mkdtemp / TemporaryDirectory /
mkstemp 全建进当前目录；直跑套件不经 conftest 的 _pin_real_tempdir，于是项目根
堆出 69 个 tmp* 文件和 40 个 ga_*/wb_* 目录。install() 顺手把回退的临时根钉到
可写目录（现有用户临时目录优先，兜底仓库 .temp，已 gitignore）。

做法：整体替换 tempfile.mkdtemp 为「默认权限 os.mkdir + 随机名重试」版。
TemporaryDirectory.__init__ 走模块全局 mkdtemp，一处替换两者全覆盖；
文件类 API（mkstemp/NamedTemporaryFile）不动。幂等：重复 install() 只装一次。
（3.12/3.13 的 stdlib 没有 _mkdtemp_inner 内部函数，别找它——直接换 mkdtemp。）

接线（两条路都要，缺一就有套件漏网）：
  ① tests/conftest.py 顶部 install() —— 覆盖 pytest tests；
  ② 每个用到 tempfile 的 suite_*.py 在 sys.path.insert 之后
     from sandbox_temp import install; install() —— 覆盖 python tests/suite_x.py
     直跑（sitecustomize 在 site 初始化阶段执行，早于脚本目录进 sys.path，
     实测不生效，别走那条路）。

回归：tests/suite_sandbox_temp_shim_20261122.py。
"""

from __future__ import annotations

import errno
import os
import sys
import tempfile
from pathlib import Path
import contextlib

_PROJECT_ROOT = Path(__file__).resolve().parents[1]

_installed = False
_orig_mkdtemp = None


def _probe_writable(directory: str) -> bool:
    """文件探针确认目录可写（文件类 API 不受 0700 目录坑影响）。

    2026-12-12 实锤：不能用 tempfile.mkstemp——本机 TEMP 目录对 python 令牌
    写入 Errno 13（目录 DACL 只读），但 ``os.access(dir, W_OK)`` 误报 True，
    CPython 3.12+ 的 ``_mkstemp_inner`` 在 Windows 上遇 PermissionError 且
    access 判定可写时会**继续换名重试**（最多 TMP_MAX ≈ 1 万次），表现为
    install() 挂死 60s+。这里改成一次性 ``os.open`` 直写：没有任何重试循环，
    拒绝/挂不住的差异全部收敛成一次系统调用（成功 / FileExistsError / 立即
    OSError）。
    """
    probe = os.path.join(directory, ".wprobe_ga_shim")
    fd = None
    try:
        fd = os.open(probe, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        return True
    except FileExistsError:
        # 上次异常退出残留的同名探针：清掉后重建一次，仍失败按不可写。
        try:
            os.unlink(probe)
        except OSError:
            return False
        try:
            fd = os.open(probe, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            return True
        except OSError:
            return False
    except OSError:
        return False
    finally:
        if fd is not None:
            with contextlib.suppress(OSError):
                os.close(fd)
            with contextlib.suppress(OSError):
                os.unlink(probe)


def _pin_away_from_cwd(gettempdir=None, cwd=None):
    r"""临时根回退到 cwd 时改钉到可写目录，避免临时产物落进仓库根。

    候选：TEMP / TMP / %LOCALAPPDATA%\Temp / %SYSTEMROOT%\Temp（必须是已存在
    且可写的目录，不替系统凭空创建），兜底仓库 .temp（gitignore，允许存在）。
    返回选中的目录；没有可写候选返回 None（保持原状，绝不抛异常）。
    """
    gettempdir = gettempdir or tempfile.gettempdir
    cwd = cwd or os.getcwd
    try:
        current = os.path.abspath(gettempdir())
        workdir = os.path.abspath(cwd())
    except OSError:
        return None
    if os.path.normcase(current) != os.path.normcase(workdir):
        return None  # 没回退，不动平台/调用方的临时根设置

    candidates = [
        (os.environ.get("TEMP"), False),
        (os.environ.get("TMP"), False),
    ]
    if os.name == "nt":
        candidates += [
            (os.path.expandvars(r"%LOCALAPPDATA%\Temp"), False),
            (os.path.expandvars(r"%SYSTEMROOT%\Temp"), False),
        ]
    candidates.append((str(_PROJECT_ROOT / ".temp"), True))

    seen = set()
    workdir_key = os.path.normcase(workdir)
    for cand, create in candidates:
        if not cand or "%" in cand:  # expandvars 没展开说明环境变量不存在
            continue
        try:
            cand = os.path.abspath(cand)
        except OSError:
            continue
        key = os.path.normcase(cand)
        if key in seen or key == workdir_key:
            continue
        seen.add(key)
        try:
            if create:
                os.makedirs(cand, exist_ok=True)  # 不带 mode：继承父目录授权
            elif not os.path.isdir(cand):
                continue
        except OSError:
            continue
        if _probe_writable(cand):
            tempfile.tempdir = cand
            return cand
    return None


def _sandbox_mkdtemp(suffix=None, prefix=None, dir=None):
    """默认权限建目录版 mkdtemp（签名与标准库一致，含 bytes 参数支持）。

    不用 0700：os.mkdir 不带 mode → 继承父目录授权，沙箱令牌可写。
    随机名 + 重名重试沿用标准库语义（_sanitize_params/_get_candidate_names/TMP_MAX）。
    """
    prefix, suffix, dir, output_type = tempfile._sanitize_params(prefix, suffix, dir)
    names = tempfile._get_candidate_names()
    if output_type is bytes:
        names = map(os.fsencode, names)
    permission_retries = 0
    for _ in range(tempfile.TMP_MAX):
        name = next(names)
        file = os.path.join(dir, prefix + name + suffix)
        sys.audit("tempfile.mkdtemp", file)
        try:
            os.mkdir(file)  # 不带 mode：继承授权，沙箱可写（0700 正是事故源）
        except FileExistsError:
            continue
        except PermissionError:
            # Windows 上重名目录也可能报 PermissionError；父目录可写就换名重试。
            # 2026-12-12 加限次：os.access(W_OK) 误报时这里原本会空转 TMP_MAX
            # （≈1 万次）次，与 _probe_writable 的 mkstemp 挂死同根因。
            permission_retries += 1
            if (
                os.name == "nt"
                and permission_retries < 100
                and os.path.isdir(dir)
                and os.access(dir, os.W_OK)
            ):
                continue
            raise
        return os.path.abspath(file)
    raise FileExistsError(errno.EEXIST, "No usable temporary directory name found")


def _ensure_windows_system_drive() -> None:
    """沙箱缺失 SystemDrive 时从 Windows 目录推导，防 Shell/propsys 在 cwd 建 %SystemDrive%。"""
    if os.name != "nt" or os.environ.get("SYSTEMDRIVE"):
        return
    sys_root = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or ""
    if not sys_root:
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.kernel32.GetWindowsDirectoryW(buf, len(buf)):
                sys_root = buf.value
        except OSError:
            sys_root = ""
    drive, _ = os.path.splitdrive(sys_root)
    if drive:
        os.environ["SYSTEMDRIVE"] = drive


def install() -> bool:
    """给 tempfile 装上沙箱兼容垫片；已装过返回 False。绝不抛异常。"""
    global _installed, _orig_mkdtemp
    if _installed:
        return False
    _ensure_windows_system_drive()
    _pin_away_from_cwd()  # 先钉临时根，再换 mkdtemp
    _orig_mkdtemp = tempfile.mkdtemp
    tempfile.mkdtemp = _sandbox_mkdtemp
    _installed = True
    return True


def uninstall() -> None:
    """还原（测试断言用；生产进程从不 install）。"""
    global _installed, _orig_mkdtemp
    if _installed and _orig_mkdtemp is not None:
        tempfile.mkdtemp = _orig_mkdtemp
    _installed = False
    _orig_mkdtemp = None
