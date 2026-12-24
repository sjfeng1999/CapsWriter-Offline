#!/usr/bin/env python3
# coding: utf-8
"""
CapsWriter macOS 统一命令行管理入口（start / stop / restart / status / install / uninstall / doctor / logs / download）。
"""

from __future__ import annotations

import argparse
import os
import platform
import plistlib
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

STATE_DIR = Path.home() / '.capswriter' / 'state'
SERVER_PID = STATE_DIR / 'server.pid'
CLIENT_PID = STATE_DIR / 'client.pid'
LAUNCH_AGENTS = Path.home() / 'Library' / 'LaunchAgents'
SERVER_LABEL = 'com.sjfeng.capswriter.server'
CLIENT_LABEL = 'com.sjfeng.capswriter.client'
SERVER_PLIST = LAUNCH_AGENTS / f'{SERVER_LABEL}.plist'
CLIENT_PLIST = LAUNCH_AGENTS / f'{CLIENT_LABEL}.plist'


def _venv_python() -> Path:
    py = ROOT / '.venv' / 'bin' / 'python'
    return py if py.exists() else Path(sys.executable)


def _app_executable() -> Path:
    return ROOT / 'CapsWriter.app' / 'Contents' / 'MacOS' / 'CapsWriter'


def _server_addr_port() -> tuple[str, int]:
    from config_client import ClientConfig
    return str(ClientConfig.addr), int(ClientConfig.port)


def _port_open(host: str, port: int, timeout: float = 0.3) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _read_pid(path: Path) -> int | None:
    try:
        pid = int(path.read_text(encoding='utf-8').strip())
        os.kill(pid, 0)
        return pid
    except Exception:
        return None


def _kill_pid(pid: int, name: str, timeout: float = 5.0) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    try:
        os.kill(pid, signal.SIGKILL)
        print(f"已强制结束 {name} (PID {pid})")
    except ProcessLookupError:
        pass


def _find_orphan_pids(pattern: str) -> list[int]:
    res = subprocess.run(['pgrep', '-f', pattern], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        return []
    me = os.getpid()
    pids = []
    for line in res.stdout.splitlines():
        try:
            pid = int(line.strip())
            if pid != me:
                pids.append(pid)
        except ValueError:
            pass
    return pids


def _launchd_domain() -> str:
    return f"gui/{os.getuid()}"


def _is_launchd_installed() -> bool:
    return SERVER_PLIST.exists() or CLIENT_PLIST.exists()


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(['launchctl', *args], capture_output=True, text=True, check=False)


def cmd_start(args) -> int:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    log_dir = ROOT / 'logs'
    log_dir.mkdir(parents=True, exist_ok=True)
    host, port = _server_addr_port()

    start_server = not args.client_only
    start_client = not args.server_only

    if _is_launchd_installed() and not args.no_launchd:
        domain = _launchd_domain()
        if start_server and SERVER_PLIST.exists():
            _launchctl('bootstrap', domain, str(SERVER_PLIST))
            _launchctl('kickstart', '-k', f'{domain}/{SERVER_LABEL}')
            print(f"已通过 launchd 启动服务端 ({SERVER_LABEL})")
        if start_client and CLIENT_PLIST.exists():
            _launchctl('bootstrap', domain, str(CLIENT_PLIST))
            _launchctl('kickstart', '-k', f'{domain}/{CLIENT_LABEL}')
            print(f"已通过 launchd 启动客户端 ({CLIENT_LABEL})")
        return 0

    if start_server:
        existing = _read_pid(SERVER_PID)
        if existing:
            print(f"服务端已在运行 (PID {existing})")
        else:
            out_log = (log_dir / 'server_console.log').open('a', encoding='utf-8')
            proc = subprocess.Popen(
                [str(_venv_python()), str(ROOT / 'start_server.py')],
                cwd=str(ROOT),
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=out_log,
                stderr=subprocess.STDOUT,
            )
            out_log.close()
            SERVER_PID.write_text(str(proc.pid), encoding='utf-8')
            print(f"正在启动服务端 (PID {proc.pid})，加载模型可能需要数秒…")
            if args.wait:
                deadline = time.monotonic() + 60.0
                while time.monotonic() < deadline:
                    if _port_open(host, port):
                        print(f"✓ 服务端已就绪 ({host}:{port})")
                        break
                    if proc.poll() is not None:
                        print(f"✗ 服务端提前退出 (exit={proc.returncode})，请查看 logs/server_console.log")
                        return 1
                    time.sleep(0.5)
                else:
                    print(f"服务端仍在加载模型，可通过 capswriter logs server 查看进度")

    if start_client:
        existing = _read_pid(CLIENT_PID)
        if existing:
            print(f"客户端已在运行 (PID {existing})")
        else:
            app_bundle = ROOT / 'CapsWriter.app'
            app_exe = _app_executable()
            if app_bundle.exists() and app_exe.exists():
                # 通过 LaunchServices (open) 启动 .app，确保 macOS TCC 将权限归属到 CapsWriter.app 本身，而非当前终端/父进程
                res = subprocess.run(['open', str(app_bundle)], capture_output=True, text=True, check=False)
                if res.returncode != 0:
                    print(f"✗ 启动 CapsWriter.app 失败: {res.stderr.strip()}")
                    return 1
                deadline = time.monotonic() + 8.0
                pid = None
                while time.monotonic() < deadline:
                    pid = _read_pid(CLIENT_PID)
                    if pid:
                        break
                    time.sleep(0.2)
                if pid:
                    print(f"✓ 客户端已启动 (PID {pid}，菜单栏将显示 CapsWriter 图标)")
                else:
                    print("✓ 已请求系统启动 CapsWriter.app（菜单栏将显示 CapsWriter 图标）")
            else:
                out_log = (log_dir / 'client_console.log').open('a', encoding='utf-8')
                proc = subprocess.Popen(
                    [str(_venv_python()), str(ROOT / 'start_client_macos.py')],
                    cwd=str(ROOT),
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                    stdout=out_log,
                    stderr=subprocess.STDOUT,
                )
                out_log.close()
                print(f"✓ 客户端已启动 (PID {proc.pid}，菜单栏将显示 CapsWriter 图标)")

    return 0


def cmd_stop(args) -> int:
    stop_server = not args.client_only
    stop_client = not args.server_only

    if _is_launchd_installed():
        domain = _launchd_domain()
        if stop_client and CLIENT_PLIST.exists():
            _launchctl('bootout', f'{domain}/{CLIENT_LABEL}')
        if stop_server and SERVER_PLIST.exists():
            _launchctl('bootout', f'{domain}/{SERVER_LABEL}')

    if stop_client:
        pid = _read_pid(CLIENT_PID)
        if pid:
            _kill_pid(pid, '客户端')
            CLIENT_PID.unlink(missing_ok=True)
        for orphan in _find_orphan_pids(str(ROOT / 'CapsWriter.app/Contents/MacOS/CapsWriter')):
            _kill_pid(orphan, '客户端残留')
        for orphan in _find_orphan_pids(str(ROOT / 'start_client_macos.py')):
            _kill_pid(orphan, '客户端残留')
        print("客户端已停止")

    if stop_server:
        pid = _read_pid(SERVER_PID)
        if pid:
            _kill_pid(pid, '服务端')
            SERVER_PID.unlink(missing_ok=True)
        for orphan in _find_orphan_pids(str(ROOT / 'start_server.py')):
            _kill_pid(orphan, '服务端残留')
        print("服务端已停止")

    return 0


def cmd_restart(args) -> int:
    cmd_stop(args)
    time.sleep(0.5)
    return cmd_start(args)


def cmd_status(_args) -> int:
    host, port = _server_addr_port()
    spid = _read_pid(SERVER_PID)
    cpid = _read_pid(CLIENT_PID)
    listening = _port_open(host, port)
    print(f"仓库目录  : {ROOT}")
    print(f"服务端    : {'运行中 (PID ' + str(spid) + ')' if spid else '未由 PID 追踪'} | 端口 {host}:{port} {'已就绪' if listening else '未监听'}")
    print(f"客户端    : {'运行中 (PID ' + str(cpid) + ')' if cpid else '未运行'}")
    print(f"开机自启  : {'已安装 LaunchAgent' if _is_launchd_installed() else '未安装'}")
    return 0


def cmd_install(_args) -> int:
    LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
    log_dir = ROOT / 'logs'
    log_dir.mkdir(parents=True, exist_ok=True)

    server_cfg = {
        'Label': SERVER_LABEL,
        'ProgramArguments': [str(_venv_python()), str(ROOT / 'start_server.py')],
        'WorkingDirectory': str(ROOT),
        'RunAtLoad': True,
        'KeepAlive': {'SuccessfulExit': False},
        'StandardOutPath': str(log_dir / 'server_console.log'),
        'StandardErrorPath': str(log_dir / 'server_console.log'),
        'EnvironmentVariables': {'PATH': '/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin'},
    }
    app_exe = _app_executable()
    client_args = [str(app_exe)] if app_exe.exists() else [str(_venv_python()), str(ROOT / 'start_client_macos.py')]
    client_cfg = {
        'Label': CLIENT_LABEL,
        'ProgramArguments': client_args,
        'WorkingDirectory': str(ROOT),
        'RunAtLoad': True,
        'KeepAlive': {'SuccessfulExit': False},
        'StandardOutPath': str(log_dir / 'client_console.log'),
        'StandardErrorPath': str(log_dir / 'client_console.log'),
        'EnvironmentVariables': {'PATH': '/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin'},
    }

    with SERVER_PLIST.open('wb') as f:
        plistlib.dump(server_cfg, f)
    with CLIENT_PLIST.open('wb') as f:
        plistlib.dump(client_cfg, f)

    print(f"✓ 已写入 LaunchAgent:\n  - {SERVER_PLIST}\n  - {CLIENT_PLIST}")
    print("运行 `capswriter start` 立即启动并启用登录自启。")
    return 0


def cmd_uninstall(_args) -> int:
    domain = _launchd_domain()
    for label, plist in ((CLIENT_LABEL, CLIENT_PLIST), (SERVER_LABEL, SERVER_PLIST)):
        _launchctl('bootout', f'{domain}/{label}')
        if plist.exists():
            plist.unlink()
            print(f"已移除 {plist}")
    return 0


def cmd_logs(args) -> int:
    target = ROOT / 'logs' / ('server_console.log' if args.target == 'server' else 'client_console.log')
    latest = ROOT / 'logs' / ('server_latest.log' if args.target == 'server' else 'client_latest.log')
    chosen = latest if latest.exists() else target
    if not chosen.exists():
        print(f"尚无日志文件: {chosen}")
        return 1
    lines = chosen.read_text(encoding='utf-8', errors='replace').splitlines()
    print('\n'.join(lines[-args.lines:]))
    return 0


def cmd_reset_permissions(_args) -> int:
    bundle_id = 'com.sjfeng.capswriter.client'
    for service in ('Accessibility', 'ListenEvent'):
        res = subprocess.run(['tccutil', 'reset', service, bundle_id], capture_output=True, text=True, check=False)
        print(f"reset {service} ({bundle_id}): {'OK' if res.returncode == 0 else res.stderr.strip()}")
    print("已重置旧权限记录，请重新打开 CapsWriter.app 并重新勾选「辅助功能」和「输入监控」。")
    return 0


def cmd_download(args) -> int:
    from core.tools.model_store import main as store_main
    cli_args = [args.role, '--source', args.source]
    return int(store_main(cli_args))


def cmd_doctor(_args) -> int:
    ok = True

    def row(passed: bool, label: str, detail: str, warn: bool = False):
        nonlocal ok
        icon = '✓' if passed else ('!' if warn else '✗')
        if not passed and not warn:
            ok = False
        print(f"[{icon}] {label:<14} {detail}")

    arch = platform.machine()
    row(sys.platform == 'darwin' and arch == 'arm64', '硬件平台', f"{platform.platform()} ({arch})")

    venv_py = ROOT / '.venv' / 'bin' / 'python'
    row(venv_py.exists(), '虚拟环境', str(venv_py) if venv_py.exists() else '缺少 .venv，请运行 bash setup-macos.sh')

    # 关键 Python 包检查
    missing = []
    for mod in ('onnxruntime', 'gguf', 'numpy', 'sounddevice', 'websockets', 'Quartz', 'AppKit', 'AVFoundation', 'psutil'):
        try:
            __import__(mod)
        except Exception:
            missing.append(mod)
    row(not missing, 'Python 依赖', '全部就绪' if not missing else f"缺失: {', '.join(missing)}")

    # llama.cpp Metal 动态库检查
    bin_dir = ROOT / 'core' / 'server' / 'engines' / 'llama' / 'bin'
    req_libs = ['libllama.dylib', 'libggml.dylib', 'libggml-base.dylib', 'libggml-metal.dylib']
    miss_libs = [name for name in req_libs if not (bin_dir / name).exists()]
    row(not miss_libs, 'llama.cpp 库', f"Metal 就绪 ({bin_dir})" if not miss_libs else f"缺失: {', '.join(miss_libs)}")

    # 模型文件检查
    from core.tools.model_store import MANIFEST
    for m in MANIFEST['files']:
        p = ROOT / m['path']
        exists = p.is_file() and p.stat().st_size == m['size']
        detail = (
            f"{p.name} ({m['size'] / 1e9:.2f} GB)"
            if exists
            else f"缺失 {p.name} -> 运行 ./download-models.sh {m['role']}"
        )
        row(exists, f"模型 ({m['role']})", detail, warn=(m['role'] == 'correction'))

    # CapsWriter.app 检查
    app_dir = ROOT / 'CapsWriter.app'
    if app_dir.exists():
        sig = subprocess.run(['codesign', '--verify', '--deep', '--strict', str(app_dir)], capture_output=True, text=True)
        row(sig.returncode == 0, 'CapsWriter.app', '已构建且签名有效' if sig.returncode == 0 else sig.stderr.strip())
    else:
        row(False, 'CapsWriter.app', '尚未构建，请运行 bash macos/build_launcher.sh', warn=True)

    # 权限状态检查（反映当前进程；授权需授予 CapsWriter.app 或所用终端）
    try:
        from core.client.shortcut.macos_listener import is_accessibility_trusted
        ax = is_accessibility_trusted(prompt=False)
        row(ax, '辅助功能权限', '当前进程已授权' if ax else '未对当前进程授权（若通过 CapsWriter.app 运行请确认在系统设置中勾选 CapsWriter）', warn=True)
    except Exception:
        pass

    try:
        import Quartz
        if hasattr(Quartz, 'CGPreflightListenEventAccess'):
            im = bool(Quartz.CGPreflightListenEventAccess())
            row(im, '输入监控权限', '当前进程已授权' if im else '未对当前进程授权（需在系统设置 → 输入监控中勾选 CapsWriter）', warn=True)
    except Exception:
        pass

    try:
        import AVFoundation as avf
        st = avf.AVCaptureDevice.authorizationStatusForMediaType_(avf.AVMediaTypeAudio)
        labels = {0: '未询问（首次启动弹窗）', 1: '受限', 2: '已拒绝', 3: '已授权'}
        row(st == 3, '麦克风权限', labels.get(st, str(st)), warn=(st == 0))
    except Exception:
        pass

    # Fn / Globe 键系统设置检查
    fn_pref = subprocess.run(
        ['defaults', 'read', 'com.apple.HIToolbox', 'AppleFnUsageType'],
        capture_output=True, text=True, check=False,
    )
    fn_val = fn_pref.stdout.strip() if fn_pref.returncode == 0 else ''
    fn_map = {'0': '不执行任何操作（推荐）', '1': '更改输入法', '2': '显示表情与符号', '3': '开始听写'}
    row(fn_val == '0', 'Fn/🌐 键设置', fn_map.get(fn_val, f'当前值={fn_val or "默认"}，建议设为「不执行任何操作」'), warn=True)

    host, port = _server_addr_port()
    row(_port_open(host, port), '服务状态', f"{host}:{port} 已监听" if _port_open(host, port) else f"{host}:{port} 未启动（运行 capswriter start）", warn=True)
    return 0 if ok else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='capswriter', description='CapsWriter macOS 离线听写管理工具')
    sub = parser.add_subparsers(dest='command', required=True)

    p_start = sub.add_parser('start', help='启动服务端与客户端')
    p_start.add_argument('--server-only', action='store_true')
    p_start.add_argument('--client-only', action='store_true')
    p_start.add_argument('--no-launchd', action='store_true')
    p_start.add_argument('--no-wait', dest='wait', action='store_false', default=True)
    p_start.set_defaults(func=cmd_start)

    p_stop = sub.add_parser('stop', help='停止服务端与客户端')
    p_stop.add_argument('--server-only', action='store_true')
    p_stop.add_argument('--client-only', action='store_true')
    p_stop.set_defaults(func=cmd_stop)

    p_restart = sub.add_parser('restart', help='重启服务端与客户端')
    p_restart.add_argument('--server-only', action='store_true')
    p_restart.add_argument('--client-only', action='store_true')
    p_restart.add_argument('--no-launchd', action='store_true')
    p_restart.add_argument('--no-wait', dest='wait', action='store_false', default=True)
    p_restart.set_defaults(func=cmd_restart)

    sub.add_parser('status', help='查看运行状态').set_defaults(func=cmd_status)
    sub.add_parser('install', help='注册登录自启 (launchd)').set_defaults(func=cmd_install)
    sub.add_parser('uninstall', help='取消登录自启 (launchd)').set_defaults(func=cmd_uninstall)
    sub.add_parser('reset-permissions', help='重置 CapsWriter.app 的辅助功能与输入监控旧权限记录').set_defaults(func=cmd_reset_permissions)
    sub.add_parser('doctor', help='检查环境、模型、Metal 库与 macOS 权限').set_defaults(func=cmd_doctor)

    p_logs = sub.add_parser('logs', help='查看最近日志')
    p_logs.add_argument('target', nargs='?', choices=['server', 'client'], default='server')
    p_logs.add_argument('-n', '--lines', type=int, default=60)
    p_logs.set_defaults(func=cmd_logs)

    p_dl = sub.add_parser('download', help='下载或续传 Qwen3-ASR / 校正模型')
    p_dl.add_argument('role', nargs='?', choices=['all', 'asr', 'correction'], default='all')
    p_dl.add_argument('--source', choices=['auto', 'modelscope', 'huggingface', 'github'], default='auto')
    p_dl.set_defaults(func=cmd_download)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == '__main__':
    raise SystemExit(main())
