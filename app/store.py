"""磁盘存储：会话 / 轮次 / 版本。没有数据库，JSON + 目录即真理。"""

import json
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import config


def _now() -> float:
    return time.time()


def _write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, ensure_ascii=False, indent=2)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(data, encoding="utf-8")
    # Windows 上 os.replace 会撞到"别人正在读这个文件"→ WinError 5，
    # 而前端每收一条事件就轮询一次 turn json，必然撞车。退避重试，最后降级为直写。
    for _ in range(25):
        try:
            tmp.replace(p)
            return
        except PermissionError:
            time.sleep(0.02)
        except OSError:
            time.sleep(0.02)
    try:
        p.write_text(data, encoding="utf-8")
    except Exception:
        pass
    try:
        tmp.unlink()
    except Exception:
        pass


def _read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


# ---------------- 会话 ----------------

def sdir(sid: str) -> Path:
    return config.SESSIONS / sid


def create_session(title: str = "新会话") -> dict:
    sid = "s" + uuid.uuid4().hex[:8]
    d = sdir(sid)
    for sub in ("turns", "versions", "app", "uploads"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    meta = {
        "id": sid, "title": title or "新会话",
        "created_at": _now(), "updated_at": _now(),
        "turns": 0, "versions": 0,
    }
    _write_json(d / "meta.json", meta)
    return meta


def get_meta(sid: str) -> dict | None:
    return _read_json(sdir(sid) / "meta.json")


def save_meta(meta: dict) -> None:
    meta["updated_at"] = _now()
    _write_json(sdir(meta["id"]) / "meta.json", meta)


def list_sessions() -> list[dict]:
    if not config.SESSIONS.exists():
        return []
    out = []
    for d in config.SESSIONS.iterdir():
        if not d.is_dir():
            continue
        m = _read_json(d / "meta.json")
        if m:
            m["has_thumb"] = (d / "thumb.png").exists()
            out.append(m)
    out.sort(key=lambda m: m.get("updated_at", 0), reverse=True)
    return out


def delete_session(sid: str) -> bool:
    d = sdir(sid)
    if not d.exists():
        return False
    shutil.rmtree(d, ignore_errors=True)
    return True


# ---------------- 轮次 ----------------

def turn_path(sid: str, n: int) -> Path:
    return sdir(sid) / "turns" / f"{n:03d}.json"


def save_turn(sid: str, turn: dict) -> None:
    _write_json(turn_path(sid, turn["n"]), turn)


def get_turn(sid: str, n: int) -> dict | None:
    return _read_json(turn_path(sid, n))


def list_turns(sid: str) -> list[dict]:
    d = sdir(sid) / "turns"
    if not d.exists():
        return []
    turns = []
    for p in sorted(d.glob("*.json")):
        t = _read_json(p)
        if t:
            turns.append(t)
    turns.sort(key=lambda t: t["n"])
    return turns


def next_turn_no(sid: str) -> int:
    d = sdir(sid) / "turns"
    d.mkdir(parents=True, exist_ok=True)
    return len(list(d.glob("*.json"))) + 1


def append_event(sid: str, n: int, evt: dict) -> None:
    p = sdir(sid) / "turns" / f"{n:03d}.events.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(evt, ensure_ascii=False) + "\n")


# ---------------- 版本 ----------------

def app_dir(sid: str) -> Path:
    d = sdir(sid) / "app"
    d.mkdir(parents=True, exist_ok=True)
    return d


def snapshot_version(sid: str, n: int) -> int:
    """把工作目录整体落到 versions/v{n}/。返回新版本号；无效产物返回 0。"""
    src = app_dir(sid)
    html = src / "index.html"
    if not html.exists() or html.stat().st_size < 40:
        return 0
    dst = sdir(sid) / "versions" / f"v{n}"
    if dst.exists():
        shutil.rmtree(dst, ignore_errors=True)
    # 只带走产物本体：排除引擎运行目录与快照备份，别把运行时垃圾打进版本
    ignore = shutil.ignore_patterns(".skill-engine", "*.bak", "__pycache__", ".git")
    shutil.copytree(src, dst, ignore=ignore)
    meta = get_meta(sid) or {}
    meta["versions"] = max(int(meta.get("versions", 0)), n)
    save_meta(meta)
    return n


def version_dir(sid: str, v: int) -> Path:
    return sdir(sid) / "versions" / f"v{v}"


def lint_path(sid: str, v: int) -> Path:
    d = sdir(sid) / "lint"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"v{v}.json"


def save_lint(sid: str, v: int, items: list[dict]) -> None:
    try:
        _write_json(lint_path(sid, v), items)
    except Exception:
        pass


def read_lint(sid: str, v: int) -> list[dict]:
    data = _read_json(lint_path(sid, v), [])
    return data if isinstance(data, list) else []


LANG = {".html": "html", ".css": "css", ".js": "js", ".json": "json",
        ".md": "md", ".svg": "html", ".txt": "txt"}


def list_files(sid: str, v: int) -> list[dict]:
    """版本目录下的产物文件清单（跳过引擎运行时目录）。"""
    base = version_dir(sid, v)
    if not base.exists():
        return []
    out = []
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(base).as_posix()
        if rel.startswith(".") or "/." in rel:
            continue
        out.append({
            "name": rel,
            "size": p.stat().st_size,
            "lang": LANG.get(p.suffix.lower(), "txt"),
        })
    return out


def read_version_file(sid: str, v: int, name: str) -> str:
    base = version_dir(sid, v).resolve()
    target = (base / name).resolve()
    if not str(target).startswith(str(base)):     # 防目录穿越
        return ""
    try:
        return target.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def source_of(sid: str, v: int, name: str = "index.html") -> str:
    return read_version_file(sid, v, name)


def write_version_file(sid: str, v: int, name: str, text: str) -> None:
    base = version_dir(sid, v).resolve()
    target = (base / name).resolve()
    if not str(target).startswith(str(base)):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


# ---------------- 附件（会话级临时资源，不进版本快照） ----------------

def upload_dir(sid: str) -> Path:
    d = sdir(sid) / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def next_upload_seq(sid: str) -> int:
    d = upload_dir(sid)
    nums = []
    for p in d.iterdir():
        head = p.name.split("-", 1)[0]
        if head.isdigit():
            nums.append(int(head))
    return (max(nums) + 1) if nums else 1


# ---------------- 生成应用的托管数据（同源 :8001 读写） ----------------

_DATA_LOCK = threading.RLock()   # 可重入：data_add/put/delete 会嵌套调用 data_list/data_save


def appdata_dir(sid: str) -> Path:
    d = sdir(sid) / "appdata"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _col_path(sid: str, col: str) -> Path:
    return appdata_dir(sid) / f"{col}.json"


def data_list(sid: str, col: str) -> list[dict]:
    with _DATA_LOCK:
        obj = _read_json(_col_path(sid, col), None) or {"items": []}
    items = obj.get("items") if isinstance(obj, dict) else None
    return items if isinstance(items, list) else []


def data_save(sid: str, col: str, items: list[dict]) -> None:
    with _DATA_LOCK:
        _write_json(_col_path(sid, col), {"items": items})


def data_add(sid: str, col: str, item: dict) -> dict:
    with _DATA_LOCK:
        items = data_list(sid, col)
        rec = dict(item)
        rec["id"] = str(item.get("id") or uuid.uuid4().hex[:8])
        rec.setdefault("created_at", _now())
        items.append(rec)
        data_save(sid, col, items)
        return rec


def data_put(sid: str, col: str, item_id: str, item: dict) -> dict | None:
    with _DATA_LOCK:
        items = data_list(sid, col)
        for i, old in enumerate(items):
            if str(old.get("id")) == str(item_id):
                rec = {**old, **item, "id": item_id, "updated_at": _now()}
                items[i] = rec
                data_save(sid, col, items)
                return rec
        return None


def data_delete(sid: str, col: str, item_id: str) -> bool:
    with _DATA_LOCK:
        items = data_list(sid, col)
        keep = [x for x in items if str(x.get("id")) != str(item_id)]
        if len(keep) == len(items):
            return False
        data_save(sid, col, keep)
        return True


# ---------------- 发布（publish.json） ----------------

PUBLISH_FILE = "publish.json"


def get_publish(sid: str) -> dict | None:
    return _read_json(sdir(sid) / PUBLISH_FILE)


def save_publish(sid: str, info: dict) -> dict:
    info["updated_at"] = _now()
    info.setdefault("views", 0)
    _write_json(sdir(sid) / PUBLISH_FILE, info)
    return info


def find_by_slug(slug: str) -> dict | None:
    """slug → 会话。会话数量很少，直接扫目录。"""
    if not config.SESSIONS.exists():
        return None
    for meta in list_sessions():
        pub = get_publish(meta["id"])
        if pub and pub.get("slug") == slug:
            return {"sid": meta["id"], **pub}
    return None


def latest_version(sid: str) -> int:
    meta = get_meta(sid) or {}
    return int(meta.get("versions", 0))
