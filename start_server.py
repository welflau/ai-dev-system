import argparse
import os
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="启动 ADS 后端")
    parser.add_argument("--port", type=int, help="覆盖配置中的端口")
    args = parser.parse_args()
    if args.port is not None:
        if not 1 <= args.port <= 65535:
            parser.error("--port 必须在 1 到 65535 之间")
        os.environ["PORT"] = str(args.port)

    backend = Path(__file__).resolve().parent / "backend"
    sys.path.insert(0, str(backend))
    os.chdir(backend)

    import uvicorn
    from config import settings
    from main import app

    uvicorn.run(app, host=settings.HOST, port=settings.PORT, reload=False)


if __name__ == "__main__":
    main()
