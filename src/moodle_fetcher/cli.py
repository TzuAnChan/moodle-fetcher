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

    sub.add_parser("status", help="顯示本機 store 與遠端同步狀態，並實際同步一次（不抓 Moodle）")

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
                try:
                    run_sync(config)
                except Exception:
                    logging.getLogger("moodle_fetcher").exception("這一輪同步失敗，下一輪再試")
                time.sleep(args.loop * 60)
        else:
            run_sync(config)
    elif args.command == "status":
        from .storage import open_store

        store = open_store(config)
        try:
            result = store.sync()
            print(f"裝置：{store.device_id}")
            print(f"本地項目數：{len(store.items())}")
            print(f"遠端：{'未設定（只在本機）' if not config.sync_url else config.sync_url}")
            if config.sync_url:
                print(f"加密金鑰指紋：{store.remote.cipher.fingerprint}（各台機器必須一致）")
                print(f"同步結果：{'OK' if result.ok else '失敗 - ' + str(result.error)}")
                print(f"這次推送 {result.pushed} 筆、拉取 {result.pulled} 筆")
            print(f"待同步：{store.pending_count()} 筆")
        finally:
            store.close()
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
