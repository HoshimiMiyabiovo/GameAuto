"""子会话 agent 的脚本入口。

由宿主（launcher.py，直接投进程进子会话）或启动文件夹快捷方式拉起：

    pythonw.exe <src>/game_auto/runtime/child_session/agent.py --project <项目目录>

三种模式（对齐上游 agent.py）：
- 普通模式：确认自己在子会话里后常驻服务（agent_server.run）；
- --launch-in-session <id>：SYSTEM 一次性计划任务的实体——由 SYSTEM 启动后把
  agent 投进指定会话（launcher.launch_in_session）；
- --launch-helper <id>：宿主侧临时提权 helper——代为创建上面那个 SYSTEM 任务。

启动日志先于一切导入写 ``agent-boot.log``：登录瞬间崩溃永远不是静默的。
"""

import argparse
import os
import sys
import time
import traceback

# agent.py 会以脚本方式运行（pythonw <文件路径>），此刻 game_auto 包不可导入，
# 需要先把 src 根放进 sys.path：here = <src>/game_auto/runtime/child_session
_HERE = os.path.dirname(os.path.abspath(__file__))
_SRC_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))


def _boot_log(message: str) -> None:
    """任何正式导入之前就落盘的启动日志（写不进也不抛）。"""
    try:
        folder = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'),
                              'game_auto', 'child_session')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'agent-boot.log'), 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + f'pid={os.getpid()} ' + message + '\n')
    except OSError:
        pass  # 日志设施自身失败只能静默（此刻还没有任何其它输出渠道）


def _bootstrap(project_dir: str) -> None:
    """让 game_auto 包在脚本模式下可导入；pythonw 无控制台时补 stdout/stderr。"""
    if sys.stdout is None or sys.stderr is None:
        devnull = open(os.devnull, 'w', encoding='utf-8')  # noqa: SIM115 pythonw 无控制台，进程退出即关
        sys.stdout = sys.stdout or devnull
        sys.stderr = sys.stderr or devnull
    # 以文件方式运行会把本目录放到 sys.path[0]，里面的模块名（agent/protocol…）
    # 会遮蔽顶层同名模块，必须移除（上游踩过的坑）
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != _HERE]
    for path in (_SRC_ROOT, project_dir):
        if path and path not in sys.path:
            sys.path.insert(0, path)
    os.chdir(project_dir)


def main(argv=None):
    parser = argparse.ArgumentParser(description='game_auto child-session agent')
    parser.add_argument('--project', required=True)
    parser.add_argument('--elevated', action='store_true', help='internal: this is the elevated relaunch')
    parser.add_argument('--any-session', action='store_true', help='testing: run outside a child session')
    parser.add_argument('--launch-in-session', type=int, default=None,
                        help='internal: SYSTEM helper mode to spawn the agent inside the given session id')
    parser.add_argument('--launch-helper', type=int, default=None,
                        help='internal: elevated host helper mode to schedule the one-shot SYSTEM launch')
    parser.add_argument('--no-elevate', action='store_true',
                        help='internal: do not request linked elevated token when spawning into the child session')
    args = parser.parse_args(argv)
    project_dir = os.path.abspath(args.project)
    _boot_log(f'start {sys.executable} project={project_dir} elevated_flag={args.elevated} '
              f'launch_in_session={args.launch_in_session} launch_helper={args.launch_helper}')
    try:
        _bootstrap(project_dir)
        if args.launch_in_session is not None:
            from game_auto.runtime.child_session import host, launcher
            deadline = time.monotonic() + 12.0
            ok, msg = False, 'not attempted'
            # 子会话刚登录时用户 shell 尚未就绪，锚进程令牌可能拿不到，轮询到超时
            while time.monotonic() < deadline:
                ok, _pid, msg = launcher.launch_in_session(
                    args.launch_in_session,
                    host._pythonw(),
                    launcher._agent_launch_args(project_dir, elevate=not args.no_elevate),
                    working_dir=project_dir,
                    elevate=not args.no_elevate,
                )
                if ok:
                    break
                time.sleep(0.4)
            _boot_log(f'launch-in-session result ok={ok} msg={msg}')
            return 0 if ok else 1
        if args.launch_helper is not None:
            from game_auto.runtime.child_session import launcher
            ok, msg = launcher.launch_via_system_task(
                args.launch_helper, project_dir, elevate=not args.no_elevate)
            _boot_log(f'launch-helper result ok={ok} msg={msg}')
            return 0 if ok else 1
        from game_auto.runtime.child_session.agent_server import run
        return run(project_dir, elevated_relaunch=args.elevated, any_session=args.any_session)
    except BaseException:
        _boot_log('crashed:\n' + traceback.format_exc())
        raise


if __name__ == '__main__':
    sys.exit(main())
