import argparse
import json
import logging
import time

from .auth import AlreadyRunningError, SessionExpiredError, login_interactive, moodle_session
from .config import load_config
from .fetcher import run_sync


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="moodle-fetcher")
    parser.add_argument("-c", "--config", default="config.yaml", help="設定檔路徑")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("login", help="跳出瀏覽器視窗手動登入，儲存 SSO session")

    sync_parser = sub.add_parser("sync", help="抓一次資料並寫進 Todo.md")
    sync_parser.add_argument(
        "--loop", type=int, metavar="MINUTES", default=None,
        help="每 N 分鐘重複同步一次（不指定就只跑一次）",
    )

    debug_parser = sub.add_parser("debug", help="呼叫單一 ajax methodname，印出原始 JSON（除錯用）")
    debug_parser.add_argument("methodname")
    debug_parser.add_argument("--args", default="{}", help="JSON 格式的參數")

    args = parser.parse_args()
    _setup_logging()
    config = load_config(args.config)

    if args.command == "login":
        try:
            login_interactive(config)
        except AlreadyRunningError as e:
            print(str(e))
    elif args.command == "sync":
        if args.loop:
            while True:
                run_sync(config)
                time.sleep(args.loop * 60)
        else:
            run_sync(config)
    elif args.command == "debug":
        from pathlib import Path

        from . import ajax_client

        try:
            with moodle_session(config, headless=True) as session:
                data = ajax_client.call(session, args.methodname, json.loads(args.args))
                out_path = Path("debug_output.json")
                out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"已寫入 {out_path.resolve()}")
        except (SessionExpiredError, AlreadyRunningError) as e:
            print(str(e))
