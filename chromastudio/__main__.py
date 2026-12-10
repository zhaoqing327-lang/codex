"""仅启动 ChromaStudio Web 服务（不拉起 ComfyUI、不打开浏览器）：python -m chromastudio"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from .config import ConfigError, load_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m chromastudio", description="ChromaStudio Web 服务")
    parser.add_argument("--config", help="配置文件路径（默认 ./config.json）")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"[ChromaStudio] {exc}", file=sys.stderr)
        return 2

    from .server import PortInUse, serve

    try:
        asyncio.run(serve(config))
    except KeyboardInterrupt:
        pass
    except PortInUse as exc:
        print(f"[ChromaStudio] 端口 {exc.port} 已被占用，请关闭占用程序或修改 config.json 中的 app_port。",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
