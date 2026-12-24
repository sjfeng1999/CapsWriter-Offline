"""由运行中的实例持有文件锁，停止命令只操作仍持锁的同一进程。"""
import fcntl
import json
import os
from pathlib import Path

import psutil


ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = Path.home() / ".capswriter" / "state"
CLIENT_PID = STATE_DIR / "client.pid"
SERVER_PID = STATE_DIR / "server.pid"


def claim_instance(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None

    process = psutil.Process()
    handle.truncate(0)
    json.dump([process.pid, process.create_time(), process.exe(), str(ROOT)], handle)
    handle.flush()
    return handle


def running_instance(path):
    try:
        with path.open(encoding="utf-8") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                pid, created, exe, root = json.load(handle)
            else:
                return None
        if root != str(ROOT) or pid <= 1 or pid == os.getpid():
            return None
        process = psutil.Process(pid)
        if process.uids().effective != os.geteuid() or process.create_time() != created or process.exe() != exe:
            return None
        app = ROOT / "CapsWriter.app/Contents/MacOS/CapsWriter"
        if path == CLIENT_PID and Path(exe).resolve() == app.resolve():
            return process
        script = ROOT / ("start_server.py" if path == SERVER_PID else "start_client_macos.py")
        args = process.cmdline()
        if len(args) >= 2 and Path(exe).name.lower().startswith("python"):
            if (Path(process.cwd()) / args[1]).resolve() == script:
                return process
    except (OSError, ValueError, TypeError, psutil.Error):
        pass
    return None


def stop_instance(path):
    process = running_instance(path)
    if process is None:
        return
    try:
        process.terminate()
        try:
            process.wait(timeout=5)
        except psutil.TimeoutExpired:
            if running_instance(path) == process:
                process.kill()
                process.wait(timeout=2)
    except psutil.NoSuchProcess:
        pass
