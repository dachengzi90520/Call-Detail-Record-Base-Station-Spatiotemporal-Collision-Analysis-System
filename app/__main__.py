"""入口分发：带 --cli 参数时走命令行管道，否则启动科技风图形界面。"""

from __future__ import annotations

import sys


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--cli" in args:
        index = args.index("--cli")
        cli_args = args[:index] + args[index + 1:]
        try:
            from app.pipeline import cli_main
        except ImportError as exc:
            sys.stderr.write("分析引擎尚未就绪（缺少 app.pipeline）：%s\n" % exc)
            return 2
        result = cli_main(cli_args)
        return int(result) if isinstance(result, int) else 0

    from app.gui.main_window import launch

    launch()
    return 0


if __name__ == "__main__":
    sys.exit(main())
