from __future__ import annotations

import argparse
import ast
import json
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from .config import WatchConfig
from .storage import append_jsonl, load_state, save_state

SPACE_DYNAMIC_API_URL = "https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/space"
LEGACY_DYNAMIC_API_URL = "https://api.vc.bilibili.com/dynamic_svr/v1/dynamic_svr/space_history"
DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
    "Referer": "https://space.bilibili.com/",
}


class BilibiliAPIError(RuntimeError):
    pass


def build_session(cookie: str | None = None) -> requests.Session:
    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)
    if cookie:
        session.headers["Cookie"] = cookie
    return session


def fetch_dynamics(session: requests.Session, uid: int) -> list[dict[str, Any]]:
    modern_error: Exception | None = None

    try:
        response = session.get(SPACE_DYNAMIC_API_URL, params={"host_mid": uid}, timeout=20)
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") == 0:
            items = payload.get("data", {}).get("items", [])
            if isinstance(items, list):
                return [{"source": "modern", "item": item} for item in items]
        modern_error = BilibiliAPIError(f"Modern API 返回异常: {payload}")
    except Exception as exc:  # noqa: BLE001
        modern_error = exc

    response = session.get(LEGACY_DYNAMIC_API_URL, params={"host_uid": uid}, timeout=20)
    response.raise_for_status()
    payload = response.json()
    if payload.get("code") != 0:
        raise BilibiliAPIError(
            f"Legacy API 返回异常: {payload}; modern_error={modern_error}"
        )

    cards = payload.get("data", {}).get("cards") or []
    if not isinstance(cards, list):
        raise BilibiliAPIError("Legacy API cards 字段格式异常")
    return [{"source": "legacy", "item": item} for item in cards]


def parse_modern_dynamic(item: dict[str, Any]) -> dict[str, Any]:
    modules = item.get("modules", {})
    module_author = modules.get("module_author", {})
    module_dynamic = modules.get("module_dynamic", {})
    module_stat = modules.get("module_stat", {})

    desc = module_dynamic.get("desc") or {}
    major = module_dynamic.get("major") or {}

    dynamic_id = str(item.get("id_str") or item.get("id") or "")
    publish_ts = module_author.get("pub_ts")
    publish_time = None
    if isinstance(publish_ts, (int, float)):
        publish_time = datetime.fromtimestamp(publish_ts, tz=timezone.utc).astimezone().isoformat()

    paragraphs = []
    rich_text_nodes = desc.get("rich_text_nodes") or []
    if isinstance(rich_text_nodes, list) and rich_text_nodes:
        for node in rich_text_nodes:
            text = node.get("text")
            if text:
                paragraphs.append(text)
    elif desc.get("text"):
        paragraphs.append(desc.get("text"))

    return {
        "dynamic_id": dynamic_id,
        "type": item.get("type"),
        "visible": item.get("visible"),
        "publish_ts": publish_ts,
        "publish_time": publish_time,
        "author_mid": module_author.get("mid"),
        "author_name": module_author.get("name"),
        "author_pub_action": module_author.get("pub_action"),
        "text": "\n".join(paragraphs).strip(),
        "major_type": major.get("type"),
        "like": module_stat.get("like", {}).get("count"),
        "comment": module_stat.get("comment", {}).get("count"),
        "forward": module_stat.get("forward", {}).get("count"),
        "raw": item,
        "captured_at": datetime.now().astimezone().isoformat(),
        "api_source": "modern",
    }


def _safe_load_legacy_json(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        try:
            return ast.literal_eval(raw)
        except Exception:  # noqa: BLE001
            return {}


def parse_legacy_dynamic(item: dict[str, Any]) -> dict[str, Any]:
    card = _safe_load_legacy_json(item.get("card"))
    desc = item.get("desc") or {}
    user_profile = item.get("user_profile") or {}
    info = user_profile.get("info") or {}

    dynamic_id = str(desc.get("dynamic_id_str") or desc.get("dynamic_id") or item.get("id") or "")
    publish_ts = desc.get("timestamp")
    publish_time = None
    if isinstance(publish_ts, (int, float)):
        publish_time = datetime.fromtimestamp(publish_ts, tz=timezone.utc).astimezone().isoformat()

    text = ""
    item_type = str(desc.get("type") or "")
    if isinstance(card, dict):
        text = (
            card.get("item", {}).get("description")
            or card.get("item", {}).get("content")
            or card.get("title")
            or card.get("dynamic")
            or ""
        )

    return {
        "dynamic_id": dynamic_id,
        "type": item_type,
        "visible": item.get("visible", 1),
        "publish_ts": publish_ts,
        "publish_time": publish_time,
        "author_mid": info.get("uid") or desc.get("uid"),
        "author_name": info.get("uname"),
        "author_pub_action": desc.get("user_profile", {}).get("info", {}).get("uname"),
        "text": text.strip(),
        "major_type": card.get("desc") if isinstance(card, dict) else None,
        "like": item.get("like"),
        "comment": item.get("comment"),
        "forward": item.get("repost"),
        "raw": item,
        "captured_at": datetime.now().astimezone().isoformat(),
        "api_source": "legacy",
    }


def parse_dynamic(wrapped_item: dict[str, Any]) -> dict[str, Any]:
    source = wrapped_item.get("source")
    item = wrapped_item.get("item") or {}
    if source == "modern":
        return parse_modern_dynamic(item)
    if source == "legacy":
        return parse_legacy_dynamic(item)
    raise BilibiliAPIError(f"未知动态数据来源: {source}")


def dynamic_sort_key(item: dict[str, Any]) -> int:
    dynamic_id = item.get("dynamic_id") or item.get("id_str") or item.get("id") or "0"
    try:
        return int(str(dynamic_id))
    except (TypeError, ValueError):
        return 0


def collect_new_dynamics(items: list[dict[str, Any]], last_seen_dynamic_id: str) -> list[dict[str, Any]]:
    try:
        last_seen = int(last_seen_dynamic_id)
    except (TypeError, ValueError):
        last_seen = 0

    parsed_items = [parse_dynamic(item) for item in items]
    new_items = [item for item in parsed_items if dynamic_sort_key(item) > last_seen]
    new_items.sort(key=dynamic_sort_key)
    return new_items


def run_once(config: WatchConfig) -> int:
    config.ensure_dirs()
    state = load_state(config.state_file)
    session = build_session(config.cookie)

    items = fetch_dynamics(session, config.uid)
    new_items = collect_new_dynamics(items, str(state.get("last_seen_dynamic_id", "0")))

    if not new_items:
        print(f"[{datetime.now().astimezone().isoformat()}] 没有检测到新动态")
        return 0

    last_seen = str(state.get("last_seen_dynamic_id", "0"))
    for item in new_items:
        append_jsonl(config.dynamics_file, item)
        last_seen = item["dynamic_id"]
        preview = item.get("text") or "<无文本内容>"
        preview = preview[:80].replace("\n", " ")
        print(
            f"新动态: id={item['dynamic_id']} source={item.get('api_source')} time={item.get('publish_time')} text={preview}"
        )

    state["last_seen_dynamic_id"] = last_seen
    save_state(config.state_file, state)
    print(f"已写入 {len(new_items)} 条新动态，最新 dynamic_id={last_seen}")
    return len(new_items)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="轮询 B 站 UP 主动态")
    parser.add_argument("--uid", type=int, required=True, help="UP 主 UID")
    parser.add_argument("--interval", type=int, default=60, help="轮询间隔（秒）")
    parser.add_argument("--data-dir", default="data", help="状态与输出数据目录")
    parser.add_argument("--cookie", default=None, help="B 站 Cookie，可选")
    parser.add_argument("--once", action="store_true", help="只执行一次")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    config = WatchConfig(
        uid=args.uid,
        interval_seconds=args.interval,
        data_dir=Path(args.data_dir),
        cookie=args.cookie,
    )

    if args.once:
        try:
            run_once(config)
            return 0
        except Exception as exc:  # noqa: BLE001
            print(f"执行失败: {exc}", file=sys.stderr)
            return 1

    while True:
        try:
            run_once(config)
        except Exception as exc:  # noqa: BLE001
            error_record = {
                "error": str(exc),
                "captured_at": datetime.now().astimezone().isoformat(),
            }
            config.ensure_dirs()
            with (config.data_dir / "errors.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(error_record, ensure_ascii=False) + "\n")
            print(f"执行失败: {exc}", file=sys.stderr)

        sleep_seconds = max(10, config.interval_seconds + random.randint(-5, 5))
        time.sleep(sleep_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
