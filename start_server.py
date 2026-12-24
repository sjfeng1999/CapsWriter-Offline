# coding: utf-8
import sys
from multiprocessing import freeze_support
from core.server.app import CapsWriterServer

if __name__ == '__main__':
    # 启用对 PyInstaller 打包后的多进程支持
    freeze_support()
    
    if sys.platform == "darwin" and sys.argv[1:2] != ["--download-models"]:
        from macos.processes import SERVER_PID, claim_instance
        instance = claim_instance(SERVER_PID)
        if instance is None:
            raise SystemExit(0)

    CapsWriterServer().start()
