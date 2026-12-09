"""话单基站时空碰撞分析系统 V2.0.1　© 2026 济宁经侦 田成

项目根入口：双击本文件或在终端执行 python main.py 启动科技风图形界面。
带 --cli 参数时转发给 app.pipeline.cli_main。
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# 开发期第三方依赖目录（打包为 exe 后由 PyInstaller 接管，此段自动失效）
for _extra in (os.path.join(ROOT, ".pkgs"),):
    if os.path.isdir(_extra) and _extra not in sys.path:
        sys.path.append(_extra)


def main(argv=None) -> int:
    from app.__main__ import main as dispatch

    return dispatch(argv)


if __name__ == "__main__":
    sys.exit(main())
