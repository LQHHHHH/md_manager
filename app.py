import json
import os
import re
import sqlite3
import threading
import time
from collections import Counter
from typing import Dict, Iterable, List, Tuple

from flask import Flask, jsonify, render_template, request
from markdown import markdown
import requests

APP_ROOT = os.path.abspath(os.path.dirname(__file__))
DATA_DIR = os.path.join(APP_ROOT, "data")
DB_PATH = os.path.join(DATA_DIR, "index.sqlite")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")

SCAN_LOCK = threading.Lock()

DEFAULT_CONFIG = {
    "root_paths": [],
    "scan_interval_sec": 300,
    "auto_tag": {
        "enabled": True,
        "include_path": True,
        "include_keywords": True,
        "max_keywords": 5,
        "max_total": 8,
    },
    "ai": {
        "enabled": False,
        "api_key": "",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "deepseek-ai/DeepSeek-V3",
        "auto_on_scan": False,
        "max_chars": 12000,
        "tags_max": 3,
        "timeout_sec": 45,
    },
}

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".obsidian",
    "node_modules",
    "__pycache__",
}

STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "are",
    "was",
    "were",
    "into",
    "your",
    "you",
    "but",
    "not",
    "can",
    "use",
    "using",
    "used",
    "when",
    "what",
    "how",
    "why",
    "where",
    "who",
    "which",
    "then",
    "than",
    "their",
    "them",
    "have",
    "has",
    "had",
    "will",
    "would",
    "could",
    "should",
    "also",
    "just",
    "about",
    "into",
    "over",
    "under",
    "after",
    "before",
    "between",
    "while",
    "does",
    "did",
    "done",
    "our",
    "out",
    "off",
    "etc",
}

try:
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer

    WATCHDOG_AVAILABLE = True
except Exception:
    WATCHDOG_AVAILABLE = False


app = Flask(__name__)


# -------------------------------
# Config
# -------------------------------

def merge_config(base: Dict, override: Dict) -> Dict:
    result = dict(base)
    for key, value in (override or {}).items():
        if isinstance(result.get(key), dict) and isinstance(value, dict):
            nested = dict(result[key])
            nested.update(value)
            result[key] = nested
        else:
            result[key] = value
    return result


def normalize_root_paths(paths: Iterable[str]) -> List[str]:
    cleaned: List[str] = []
    for path in paths:
        if not path:
            continue
        abs_path = os.path.abspath(os.path.expanduser(str(path).strip()))
        if abs_path and abs_path not in cleaned:
            cleaned.append(abs_path)
    return cleaned


def load_config() -> Dict:
    if not os.path.exists(CONFIG_PATH):
        return dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return dict(DEFAULT_CONFIG)

    cfg = merge_config(DEFAULT_CONFIG, data)
    if not cfg.get("root_paths") and data.get("root_path"):
        cfg["root_paths"] = [data.get("root_path")]
    cfg["root_paths"] = normalize_root_paths(cfg.get("root_paths", []))
    return cfg


def save_config(cfg: Dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)


# -------------------------------
# Database
# -------------------------------

def connect_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = connect_db()
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS docs (
            id INTEGER PRIMARY KEY,
            path TEXT UNIQUE NOT NULL,
            title TEXT,
            mtime REAL,
            size INTEGER,
            category TEXT,
            category_code TEXT,
            category_source TEXT DEFAULT 'ai',
            category_updated REAL
        )
        """
    )
    cur.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
            title, content, path, tokenize='porter'
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS tags (
            doc_id INTEGER NOT NULL,
            tag TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            UNIQUE(doc_id, tag)
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS tag_blocks (
            doc_id INTEGER NOT NULL,
            tag TEXT NOT NULL,
            UNIQUE(doc_id, tag)
        )
        """
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_tags_tag ON tags(tag)")

    cur.execute("PRAGMA table_info(docs)")
    doc_cols = {row["name"] for row in cur.fetchall()}
    if "category" not in doc_cols:
        cur.execute("ALTER TABLE docs ADD COLUMN category TEXT")
    if "category_code" not in doc_cols:
        cur.execute("ALTER TABLE docs ADD COLUMN category_code TEXT")
    if "category_source" not in doc_cols:
        cur.execute(
            "ALTER TABLE docs ADD COLUMN category_source TEXT DEFAULT 'ai'"
        )
    if "category_updated" not in doc_cols:
        cur.execute("ALTER TABLE docs ADD COLUMN category_updated REAL")

    cur.execute("PRAGMA table_info(tags)")
    cols = {row["name"] for row in cur.fetchall()}
    if "source" not in cols:
        cur.execute("ALTER TABLE tags ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")

    conn.commit()
    conn.close()


# -------------------------------
# Helpers
# -------------------------------

def is_markdown(filename: str) -> bool:
    lower = filename.lower()
    return lower.endswith((".md", ".markdown", ".mdown", ".mkd"))


def read_text(path: str) -> str:
    with open(path, "rb") as fh:
        data = fh.read()
    return data.decode("utf-8", errors="ignore")


def write_text(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def extract_title(text: str, path: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#!"):
            continue
        match = re.match(r"^#{1,6}\\s+(.+)", stripped)
        if match:
            title = match.group(1).strip()
            return title or os.path.basename(path)
    return os.path.basename(path)


def normalize_tag(tag: str) -> str:
    return re.sub(r"\s+", " ", tag.strip().lower())


def sanitize_fts_query(query: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+", query)
    tokens = [t for t in tokens if t]
    if not tokens:
        return ""
    return " AND ".join(tokens)


def tokenize_words(text: str) -> List[str]:
    words = re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", text.lower())
    return [w for w in words if w not in STOPWORDS]


def extract_keywords(text: str, max_keywords: int) -> List[str]:
    if max_keywords <= 0:
        return []
    counts = Counter(tokenize_words(text))
    if not counts:
        return []
    return [word for word, _ in counts.most_common(max_keywords)]


def path_tags(path: str, root_paths: List[str]) -> List[str]:
    for root in root_paths:
        if path == root or path.startswith(root + os.sep):
            rel = os.path.relpath(path, root)
            parts = rel.split(os.sep)[:-1]
            cleaned = [
                p
                for p in parts
                if p and not p.startswith(".") and len(p) <= 40 and p not in SKIP_DIRS
            ]
            return [normalize_tag(p) for p in cleaned[-2:]]
    return []


def compute_auto_tags(text: str, path: str, root_paths: List[str], cfg: Dict) -> List[str]:
    auto_cfg = cfg.get("auto_tag", {})
    if not auto_cfg.get("enabled", True):
        return []

    tags: List[str] = []
    seen = set()

    if auto_cfg.get("include_path", True):
        for tag in path_tags(path, root_paths):
            if tag and tag not in seen:
                tags.append(tag)
                seen.add(tag)

    if auto_cfg.get("include_keywords", True):
        max_keywords = int(auto_cfg.get("max_keywords", 5))
        for tag in extract_keywords(text, max_keywords):
            norm = normalize_tag(tag)
            if norm and norm not in seen:
                tags.append(norm)
                seen.add(norm)

    max_total = int(auto_cfg.get("max_total", 8))
    return tags[:max_total]


# -------------------------------
# AI classification
# -------------------------------


def ai_config(cfg: Dict) -> Dict:
    return cfg.get("ai", {}) if isinstance(cfg.get("ai"), dict) else {}


def ai_enabled(cfg: Dict) -> bool:
    ai_cfg = ai_config(cfg)
    return bool(ai_cfg.get("enabled")) and bool(ai_cfg.get("api_key")) and bool(
        ai_cfg.get("model")
    )


def normalize_base_url(base_url: str) -> str:
    base = (base_url or "").strip()
    if not base:
        return "https://api.siliconflow.cn"
    return base.rstrip("/")


def strip_json_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*", "", cleaned).strip()
        if cleaned.endswith("```"):
            cleaned = cleaned[: -3].strip()
    return cleaned


def parse_ai_payload(text: str) -> Dict:
    cleaned = strip_json_fence(text)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


def normalize_tags(tags: Iterable[str], max_tags: int) -> List[str]:
    output: List[str] = []
    seen = set()
    for raw in tags:
        tag = normalize_tag(str(raw))
        if not tag or tag in seen:
            continue
        output.append(tag)
        seen.add(tag)
        if len(output) >= max_tags:
            break
    return output


def category_code_from_text(text: str) -> str:
    if not text:
        return "GEN"
    code = re.sub(r"[^A-Za-z0-9]+", "", text.upper())
    return code[:6] or "GEN"


def build_ai_prompt(text: str, path: str, cfg: Dict) -> Dict:
    ai_cfg = ai_config(cfg)
    max_chars = int(ai_cfg.get("max_chars", 12000))
    tags_max = int(ai_cfg.get("tags_max", 8))
    content = text[:max_chars]

    system_prompt = (
        "You are a classifier for a local Markdown library. "
        "Return ONLY valid JSON with keys: category, category_code, tags. "
        f"tags must be an array of exactly {tags_max} short lowercase tags. "
        "category is a short label. category_code is a short uppercase code (2-6 chars). "
        "If unsure, use category 'general', category_code 'GEN', tags ['general']."
    )

    user_prompt = (
        "File path:\\n"
        f"{path}\\n\\n"
        "File content (may be truncated):\\n"
        f"{content}"
    )

    return {
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
        "max_tokens": 400,
    }


def call_ai_classify(text: str, path: str, cfg: Dict) -> Dict:
    ai_cfg = ai_config(cfg)
    base_url = normalize_base_url(ai_cfg.get("base_url", ""))
    model = ai_cfg.get("model")
    api_key = ai_cfg.get("api_key")
    timeout = int(ai_cfg.get("timeout_sec", 45))

    payload = build_ai_prompt(text, path, cfg)
    payload["model"] = model

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    if base_url.endswith("/v1"):
        url = f"{base_url}/chat/completions"
    else:
        url = f"{base_url}/v1/chat/completions"
    response = requests.post(url, headers=headers, json=payload, timeout=timeout)
    response.raise_for_status()
    data = response.json()

    content = (
        data.get("choices", [{}])[0]
        .get("message", {})
        .get("content", "")
        .strip()
    )
    if not content:
        raise ValueError("Empty AI response")

    result = parse_ai_payload(content)
    tags_max = int(ai_cfg.get("tags_max", 8))

    tags = result.get("tags", [])
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    tags = normalize_tags(tags, tags_max)
    if not tags:
        tags = ["general"]

    category = str(result.get("category", "")).strip() or "general"
    category_code = str(result.get("category_code", "")).strip()
    if not category_code:
        category_code = category_code_from_text(category)

    return {
        "category": category,
        "category_code": category_code,
        "tags": tags,
    }


def should_ai_on_scan(cfg: Dict) -> bool:
    ai_cfg = ai_config(cfg)
    return ai_enabled(cfg) and bool(ai_cfg.get("auto_on_scan"))


def safe_ai_classify(text: str, path: str, cfg: Dict) -> Dict:
    try:
        return call_ai_classify(text, path, cfg)
    except Exception:
        return {}


# -------------------------------
# Tagging helpers
# -------------------------------

def clear_auto_tags(cur: sqlite3.Cursor, doc_id: int) -> None:
    cur.execute("DELETE FROM tags WHERE doc_id=? AND source='auto'", (doc_id,))


def apply_auto_tags(
    cur: sqlite3.Cursor, doc_id: int, text: str, path: str, root_paths: List[str], cfg: Dict
) -> None:
    auto_cfg = cfg.get("auto_tag", {})
    if not auto_cfg.get("enabled", True):
        return

    cur.execute("SELECT tag FROM tag_blocks WHERE doc_id=?", (doc_id,))
    blocked = {row["tag"] for row in cur.fetchall()}

    for tag in compute_auto_tags(text, path, root_paths, cfg):
        if not tag or tag in blocked:
            continue
        cur.execute(
            "INSERT OR IGNORE INTO tags(doc_id, tag, source) VALUES (?, ?, 'auto')",
            (doc_id, tag),
        )


def clear_ai_tags(cur: sqlite3.Cursor, doc_id: int) -> None:
    cur.execute("DELETE FROM tags WHERE doc_id=? AND source='ai'", (doc_id,))


def apply_ai_tags(cur: sqlite3.Cursor, doc_id: int, tags: Iterable[str]) -> None:
    cur.execute("SELECT tag FROM tag_blocks WHERE doc_id=?", (doc_id,))
    blocked = {row["tag"] for row in cur.fetchall()}
    for tag in tags:
        if not tag or tag in blocked:
            continue
        cur.execute(
            "INSERT OR IGNORE INTO tags(doc_id, tag, source) VALUES (?, ?, 'ai')",
            (doc_id, tag),
        )


def update_category(
    cur: sqlite3.Cursor,
    doc_id: int,
    category: str,
    category_code: str,
    source: str = "ai",
) -> None:
    cur.execute(
        "UPDATE docs SET category=?, category_code=?, category_source=?, category_updated=? WHERE id=?",
        (category, category_code, source, time.time(), doc_id),
    )


# -------------------------------
# Scanning
# -------------------------------

def scan_root(root_path: str, cfg: Dict, root_paths: List[str]) -> Dict[str, int]:
    if not root_path or not os.path.isdir(root_path):
        return {"new": 0, "updated": 0, "removed": 0, "error": 1}

    with SCAN_LOCK:
        conn = connect_db()
        cur = conn.cursor()
        cur.execute("SELECT id, path, mtime, size FROM docs")
        existing: Dict[str, Tuple[int, float, int]] = {
            row["path"]: (row["id"], row["mtime"], row["size"]) for row in cur.fetchall()
        }

        seen = set()
        new_count = 0
        updated_count = 0

        for dirpath, dirnames, filenames in os.walk(root_path):
            dirnames[:] = [
                d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS
            ]
            for filename in filenames:
                if not is_markdown(filename):
                    continue
                path = os.path.join(dirpath, filename)
                try:
                    stat = os.stat(path)
                except OSError:
                    continue

                mtime = stat.st_mtime
                size = stat.st_size
                seen.add(path)

                prev = existing.get(path)
                if prev and prev[1] == mtime and prev[2] == size:
                    continue

                try:
                    text = read_text(path)
                except OSError:
                    continue

                title = extract_title(text, path)
                ai_result = safe_ai_classify(text, path, cfg) if should_ai_on_scan(cfg) else {}

                if prev:
                    doc_id = prev[0]
                    cur.execute(
                        "UPDATE docs SET title=?, mtime=?, size=? WHERE id=?",
                        (title, mtime, size, doc_id),
                    )
                    cur.execute("DELETE FROM docs_fts WHERE rowid=?", (doc_id,))
                    cur.execute(
                        "INSERT INTO docs_fts(rowid, title, content, path) VALUES (?, ?, ?, ?)",
                        (doc_id, title, text, path),
                    )
                    clear_auto_tags(cur, doc_id)
                    apply_auto_tags(cur, doc_id, text, path, root_paths, cfg)
                    if ai_result:
                        clear_ai_tags(cur, doc_id)
                        apply_ai_tags(cur, doc_id, ai_result.get("tags", []))
                        update_category(
                            cur,
                            doc_id,
                            ai_result.get("category", "general"),
                            ai_result.get("category_code", "GEN"),
                        )
                    updated_count += 1
                else:
                    cur.execute(
                        "INSERT INTO docs(path, title, mtime, size) VALUES (?, ?, ?, ?)",
                        (path, title, mtime, size),
                    )
                    doc_id = cur.lastrowid
                    cur.execute(
                        "INSERT INTO docs_fts(rowid, title, content, path) VALUES (?, ?, ?, ?)",
                        (doc_id, title, text, path),
                    )
                    apply_auto_tags(cur, doc_id, text, path, root_paths, cfg)
                    if ai_result:
                        apply_ai_tags(cur, doc_id, ai_result.get("tags", []))
                        update_category(
                            cur,
                            doc_id,
                            ai_result.get("category", "general"),
                            ai_result.get("category_code", "GEN"),
                        )
                    new_count += 1

        missing = set(existing.keys()) - seen
        for path in missing:
            doc_id = existing[path][0]
            cur.execute("DELETE FROM docs WHERE id=?", (doc_id,))
            cur.execute("DELETE FROM docs_fts WHERE rowid=?", (doc_id,))
            cur.execute("DELETE FROM tags WHERE doc_id=?", (doc_id,))
            cur.execute("DELETE FROM tag_blocks WHERE doc_id=?", (doc_id,))

        conn.commit()
        conn.close()

    return {"new": new_count, "updated": updated_count, "removed": len(missing)}


def scan_roots(root_paths: List[str], cfg: Dict) -> Dict[str, int]:
    total = {"new": 0, "updated": 0, "removed": 0, "error": 0}
    for root in root_paths:
        if not os.path.isdir(root):
            total["error"] += 1
            continue
        counts = scan_root(root, cfg, root_paths)
        total["new"] += counts.get("new", 0)
        total["updated"] += counts.get("updated", 0)
        total["removed"] += counts.get("removed", 0)
        total["error"] += counts.get("error", 0)
    return total


# -------------------------------
# Watcher (optional)
# -------------------------------


def upsert_single_path(path: str, cfg: Dict, root_paths: List[str]) -> None:
    if not path or not is_markdown(path):
        return

    try:
        stat = os.stat(path)
    except OSError:
        return

    with SCAN_LOCK:
        conn = connect_db()
        cur = conn.cursor()
        cur.execute("SELECT id, mtime, size FROM docs WHERE path=?", (path,))
        prev = cur.fetchone()
        mtime = stat.st_mtime
        size = stat.st_size

        if prev and prev["mtime"] == mtime and prev["size"] == size:
            conn.close()
            return

        try:
            text = read_text(path)
        except OSError:
            conn.close()
            return

        title = extract_title(text, path)
        ai_result = safe_ai_classify(text, path, cfg) if should_ai_on_scan(cfg) else {}

        if prev:
            doc_id = prev["id"]
            cur.execute(
                "UPDATE docs SET title=?, mtime=?, size=? WHERE id=?",
                (title, mtime, size, doc_id),
            )
            cur.execute("DELETE FROM docs_fts WHERE rowid=?", (doc_id,))
            cur.execute(
                "INSERT INTO docs_fts(rowid, title, content, path) VALUES (?, ?, ?, ?)",
                (doc_id, title, text, path),
            )
            clear_auto_tags(cur, doc_id)
            apply_auto_tags(cur, doc_id, text, path, root_paths, cfg)
            if ai_result:
                clear_ai_tags(cur, doc_id)
                apply_ai_tags(cur, doc_id, ai_result.get("tags", []))
                update_category(
                    cur,
                    doc_id,
                    ai_result.get("category", "general"),
                    ai_result.get("category_code", "GEN"),
                )
        else:
            cur.execute(
                "INSERT INTO docs(path, title, mtime, size) VALUES (?, ?, ?, ?)",
                (path, title, mtime, size),
            )
            doc_id = cur.lastrowid
            cur.execute(
                "INSERT INTO docs_fts(rowid, title, content, path) VALUES (?, ?, ?, ?)",
                (doc_id, title, text, path),
            )
            apply_auto_tags(cur, doc_id, text, path, root_paths, cfg)
            if ai_result:
                apply_ai_tags(cur, doc_id, ai_result.get("tags", []))
                update_category(
                    cur,
                    doc_id,
                    ai_result.get("category", "general"),
                    ai_result.get("category_code", "GEN"),
                )

        conn.commit()
        conn.close()


def delete_single_path(path: str) -> None:
    with SCAN_LOCK:
        conn = connect_db()
        cur = conn.cursor()
        cur.execute("SELECT id FROM docs WHERE path=?", (path,))
        row = cur.fetchone()
        if row:
            doc_id = row["id"]
            cur.execute("DELETE FROM docs WHERE id=?", (doc_id,))
            cur.execute("DELETE FROM docs_fts WHERE rowid=?", (doc_id,))
            cur.execute("DELETE FROM tags WHERE doc_id=?", (doc_id,))
            cur.execute("DELETE FROM tag_blocks WHERE doc_id=?", (doc_id,))
        conn.commit()
        conn.close()


class MarkdownEventHandler(FileSystemEventHandler):
    def __init__(self, root_paths: List[str], cfg: Dict) -> None:
        super().__init__()
        self.root_paths = root_paths
        self.cfg = cfg

    def on_created(self, event):
        if event.is_directory:
            return
        upsert_single_path(event.src_path, self.cfg, self.root_paths)

    def on_modified(self, event):
        if event.is_directory:
            return
        upsert_single_path(event.src_path, self.cfg, self.root_paths)

    def on_moved(self, event):
        if event.is_directory:
            return
        delete_single_path(event.src_path)
        upsert_single_path(event.dest_path, self.cfg, self.root_paths)

    def on_deleted(self, event):
        if event.is_directory:
            return
        delete_single_path(event.src_path)


class WatchManager:
    def __init__(self) -> None:
        self.observer = None
        self.roots: List[str] = []

    def start(self, root_paths: List[str], cfg: Dict) -> None:
        if not WATCHDOG_AVAILABLE:
            return
        self.stop()
        roots = [p for p in root_paths if os.path.isdir(p)]
        if not roots:
            return
        handler = MarkdownEventHandler(roots, cfg)
        observer = Observer()
        for root in roots:
            observer.schedule(handler, root, recursive=True)
        observer.daemon = True
        observer.start()
        self.observer = observer
        self.roots = roots

    def stop(self) -> None:
        if self.observer:
            self.observer.stop()
            self.observer.join(timeout=2)
            self.observer = None
            self.roots = []


WATCH_MANAGER = WatchManager()

AI_JOB_LOCK = threading.Lock()
AI_JOB_STATE = {
    "status": "idle",
    "total": 0,
    "processed": 0,
    "classified": 0,
    "failed": 0,
    "errors": [],
    "started_at": None,
    "finished_at": None,
}


# -------------------------------
# Background scan loop
# -------------------------------

def start_background_scanner() -> None:
    def loop() -> None:
        while True:
            cfg = load_config()
            interval = int(cfg.get("scan_interval_sec", 300))
            roots = cfg.get("root_paths", [])
            if roots:
                scan_roots(roots, cfg)
            time.sleep(max(interval, 30))

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()


# -------------------------------
# Routes
# -------------------------------


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/config", methods=["GET", "POST"])
def api_config():
    if request.method == "GET":
        return jsonify(load_config())

    data = request.get_json(force=True, silent=True) or {}
    raw_paths = data.get("root_paths")
    if raw_paths is None:
        raw_paths = [data.get("root_path", "")]

    root_paths = normalize_root_paths(raw_paths)
    invalid = [p for p in root_paths if not os.path.isdir(p)]
    if not root_paths or invalid:
        return (
            jsonify({"error": f"Invalid paths: {', '.join(invalid) or 'none'}"}),
            400,
        )

    cfg = load_config()
    cfg["root_paths"] = root_paths
    auto_tag = data.get("auto_tag")
    if isinstance(auto_tag, dict):
        cfg["auto_tag"] = merge_config(cfg.get("auto_tag", {}), auto_tag)
    ai_cfg = data.get("ai")
    if isinstance(ai_cfg, dict):
        cfg["ai"] = merge_config(cfg.get("ai", {}), ai_cfg)
    save_config(cfg)

    counts = scan_roots(root_paths, cfg)
    WATCH_MANAGER.start(root_paths, cfg)
    return jsonify({"config": cfg, "scan": counts})


@app.route("/api/ai/config", methods=["POST"])
def api_ai_config():
    data = request.get_json(force=True, silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid payload"}), 400

    cfg = load_config()
    cfg["ai"] = merge_config(cfg.get("ai", {}), data)
    cfg["ai"]["base_url"] = normalize_base_url(cfg["ai"].get("base_url", ""))
    save_config(cfg)
    return jsonify(cfg["ai"])


@app.route("/api/rescan", methods=["POST"])
def api_rescan():
    cfg = load_config()
    root_paths = cfg.get("root_paths", [])
    if not root_paths:
        return jsonify({"error": "No root paths configured"}), 400
    counts = scan_roots(root_paths, cfg)
    return jsonify(counts)


@app.route("/api/tags", methods=["GET"])
def api_tags():
    conn = connect_db()
    cur = conn.cursor()
    cur.execute("SELECT tag, COUNT(*) as count FROM tags GROUP BY tag ORDER BY tag")
    rows = cur.fetchall()
    conn.close()
    return jsonify([{"tag": row["tag"], "count": row["count"]} for row in rows])


@app.route("/api/docs", methods=["GET"])
def api_docs():
    q = request.args.get("q", "").strip()
    tag = request.args.get("tag", "").strip() or None
    limit = min(int(request.args.get("limit", 50)), 200)
    offset = max(int(request.args.get("offset", 0)), 0)

    conn = connect_db()
    cur = conn.cursor()

    if q:
        fts_query = sanitize_fts_query(q)
        like_q = f"%{q}%"
        rows = []
        by_id: Dict[int, sqlite3.Row] = {}

        if fts_query:
            sql = (
                "SELECT docs.id, docs.path, docs.title, docs.mtime, docs.size, docs.category, docs.category_code, "
                "snippet(docs_fts, 1, '<mark>', '</mark>', '…', 12) AS snippet "
                "FROM docs_fts "
                "JOIN docs ON docs_fts.rowid = docs.id "
                "WHERE docs_fts MATCH ? "
                "AND (? IS NULL OR EXISTS(SELECT 1 FROM tags WHERE tags.doc_id = docs.id AND tags.tag = ?)) "
                "LIMIT ? OFFSET ?"
            )
            params = (fts_query, tag, tag, limit, offset)
            try:
                cur.execute(sql, params)
                rows = cur.fetchall()
            except sqlite3.OperationalError:
                rows = []

            for row in rows:
                by_id[row["id"]] = row

        sql = (
            "SELECT docs.id, docs.path, docs.title, docs.mtime, docs.size, docs.category, docs.category_code, '' AS snippet "
            "FROM docs "
            "WHERE (docs.category LIKE ? OR docs.category_code LIKE ? "
            "OR EXISTS(SELECT 1 FROM tags WHERE tags.doc_id = docs.id AND tags.tag LIKE ?)) "
            "AND (? IS NULL OR EXISTS(SELECT 1 FROM tags WHERE tags.doc_id = docs.id AND tags.tag = ?)) "
            "ORDER BY docs.mtime DESC "
            "LIMIT ? OFFSET ?"
        )
        params = (like_q, like_q, like_q, tag, tag, limit, offset)
        cur.execute(sql, params)
        rows = cur.fetchall()
        for row in rows:
            if row["id"] not in by_id:
                by_id[row["id"]] = row

        conn.close()
        merged = sorted(by_id.values(), key=lambda r: r["mtime"], reverse=True)
        return jsonify(
            [
                {
                    "id": row["id"],
                    "title": row["title"],
                    "path": row["path"],
                    "mtime": row["mtime"],
                    "size": row["size"],
                    "category": row["category"],
                    "category_code": row["category_code"],
                    "snippet": row["snippet"],
                }
                for row in merged
            ]
        )
    else:
        sql = (
            "SELECT docs.id, docs.path, docs.title, docs.mtime, docs.size, docs.category, docs.category_code, '' AS snippet "
            "FROM docs "
            "WHERE (? IS NULL OR EXISTS(SELECT 1 FROM tags WHERE tags.doc_id = docs.id AND tags.tag = ?)) "
            "ORDER BY docs.mtime DESC "
            "LIMIT ? OFFSET ?"
        )
        params = (tag, tag, limit, offset)

    cur.execute(sql, params)
    rows = cur.fetchall()
    conn.close()

    return jsonify(
        [
            {
                "id": row["id"],
                "title": row["title"],
                "path": row["path"],
                "mtime": row["mtime"],
                "size": row["size"],
                "category": row["category"],
                "category_code": row["category_code"],
                "snippet": row["snippet"],
            }
            for row in rows
        ]
    )


@app.route("/api/docs_grouped", methods=["GET"])
def api_docs_grouped():
    q = request.args.get("q", "").strip()
    tag = request.args.get("tag", "").strip() or None
    limit = min(int(request.args.get("limit", 500)), 2000)

    conn = connect_db()
    cur = conn.cursor()

    if q:
        fts_query = sanitize_fts_query(q)
        like_q = f"%{q}%"
        rows = []
        by_id: Dict[int, sqlite3.Row] = {}

        if fts_query:
            sql = (
                "SELECT docs.id, docs.path, docs.title, docs.mtime, docs.size, docs.category, docs.category_code, "
                "snippet(docs_fts, 1, '<mark>', '</mark>', '…', 12) AS snippet "
                "FROM docs_fts "
                "JOIN docs ON docs_fts.rowid = docs.id "
                "WHERE docs_fts MATCH ? "
                "AND (? IS NULL OR EXISTS(SELECT 1 FROM tags WHERE tags.doc_id = docs.id AND tags.tag = ?)) "
                "LIMIT ?"
            )
            params = (fts_query, tag, tag, limit)
            try:
                cur.execute(sql, params)
                rows = cur.fetchall()
            except sqlite3.OperationalError:
                rows = []

            for row in rows:
                by_id[row["id"]] = row

        sql = (
            "SELECT docs.id, docs.path, docs.title, docs.mtime, docs.size, docs.category, docs.category_code, '' AS snippet "
            "FROM docs "
            "WHERE (docs.category LIKE ? OR docs.category_code LIKE ? "
            "OR EXISTS(SELECT 1 FROM tags WHERE tags.doc_id = docs.id AND tags.tag LIKE ?)) "
            "AND (? IS NULL OR EXISTS(SELECT 1 FROM tags WHERE tags.doc_id = docs.id AND tags.tag = ?)) "
            "ORDER BY docs.mtime DESC "
            "LIMIT ?"
        )
        params = (like_q, like_q, like_q, tag, tag, limit)
        cur.execute(sql, params)
        rows = cur.fetchall()
        for row in rows:
            if row["id"] not in by_id:
                by_id[row["id"]] = row

        conn.close()
        rows = sorted(by_id.values(), key=lambda r: r["mtime"], reverse=True)
    else:
        sql = (
            "SELECT docs.id, docs.path, docs.title, docs.mtime, docs.size, docs.category, docs.category_code, '' AS snippet "
            "FROM docs "
            "WHERE (? IS NULL OR EXISTS(SELECT 1 FROM tags WHERE tags.doc_id = docs.id AND tags.tag = ?)) "
            "ORDER BY docs.mtime DESC "
            "LIMIT ?"
        )
        params = (tag, tag, limit)

        cur.execute(sql, params)
        rows = cur.fetchall()
        conn.close()

    grouped: Dict[str, Dict] = {}
    for row in rows:
        category = row["category"] or "Uncategorized"
        category_code = row["category_code"] or ""
        key = f"{category}||{category_code}"
        if key not in grouped:
            grouped[key] = {
                "category": category,
                "category_code": category_code,
                "count": 0,
                "docs": [],
            }
        grouped[key]["docs"].append(
            {
                "id": row["id"],
                "title": row["title"],
                "path": row["path"],
                "mtime": row["mtime"],
                "size": row["size"],
                "category": row["category"],
                "category_code": row["category_code"],
                "snippet": row["snippet"],
            }
        )
        grouped[key]["count"] += 1

    groups = sorted(
        grouped.values(),
        key=lambda g: (g["category"].lower(), g["category_code"].lower()),
    )
    return jsonify(groups)


@app.route("/api/doc/<int:doc_id>", methods=["GET"])
def api_doc(doc_id: int):
    conn = connect_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT id, path, title, mtime, size, category, category_code, category_source, category_updated FROM docs WHERE id=?",
        (doc_id,),
    )
    row = cur.fetchone()
    if not row:
        conn.close()
        return jsonify({"error": "Not found"}), 404

    path = row["path"]
    try:
        text = read_text(path)
    except OSError:
        conn.close()
        return jsonify({"error": "Failed to read file"}), 500

    cur.execute(
        "SELECT tag, source FROM tags WHERE doc_id=? ORDER BY tag", (doc_id,)
    )
    tags = [{"tag": r["tag"], "source": r["source"]} for r in cur.fetchall()]
    conn.close()

    html = markdown(text, extensions=["fenced_code", "tables", "toc"])

    return jsonify(
        {
            "id": row["id"],
            "title": row["title"],
            "path": path,
            "mtime": row["mtime"],
            "size": row["size"],
            "tags": tags,
            "category": row["category"],
            "category_code": row["category_code"],
            "category_source": row["category_source"],
            "category_updated": row["category_updated"],
            "content": text,
            "content_html": html,
        }
    )


@app.route("/api/doc/<int:doc_id>", methods=["PUT"])
def api_doc_update(doc_id: int):
    data = request.get_json(force=True, silent=True) or {}
    content = data.get("content")
    if content is None:
        return jsonify({"error": "Missing content"}), 400

    conn = connect_db()
    cur = conn.cursor()
    cur.execute("SELECT id, path FROM docs WHERE id=?", (doc_id,))
    row = cur.fetchone()
    if not row:
        conn.close()
        return jsonify({"error": "Not found"}), 404

    path = row["path"]
    try:
        write_text(path, content)
    except OSError:
        conn.close()
        return jsonify({"error": "Failed to write file"}), 500

    try:
        stat = os.stat(path)
        mtime = stat.st_mtime
        size = stat.st_size
    except OSError:
        conn.close()
        return jsonify({"error": "Failed to stat file"}), 500

    title = extract_title(content, path)
    cur.execute(
        "UPDATE docs SET title=?, mtime=?, size=? WHERE id=?",
        (title, mtime, size, doc_id),
    )
    cur.execute("DELETE FROM docs_fts WHERE rowid=?", (doc_id,))
    cur.execute(
        "INSERT INTO docs_fts(rowid, title, content, path) VALUES (?, ?, ?, ?)",
        (doc_id, title, content, path),
    )

    cfg = load_config()
    clear_auto_tags(cur, doc_id)
    apply_auto_tags(cur, doc_id, content, path, cfg.get("root_paths", []), cfg)
    ai_result = safe_ai_classify(content, path, cfg) if should_ai_on_scan(cfg) else {}
    if ai_result:
        clear_ai_tags(cur, doc_id)
        apply_ai_tags(cur, doc_id, ai_result.get("tags", []))
        update_category(
            cur,
            doc_id,
            ai_result.get("category", "general"),
            ai_result.get("category_code", "GEN"),
        )
    conn.commit()

    cur.execute("SELECT category, category_code, category_source, category_updated FROM docs WHERE id=?", (doc_id,))
    category_row = cur.fetchone()
    cur.execute(
        "SELECT tag, source FROM tags WHERE doc_id=? ORDER BY tag", (doc_id,)
    )
    tags = [{"tag": r["tag"], "source": r["source"]} for r in cur.fetchall()]
    conn.close()

    html = markdown(content, extensions=["fenced_code", "tables", "toc"])
    return jsonify(
        {
            "id": doc_id,
            "title": title,
            "path": path,
            "mtime": mtime,
            "size": size,
            "tags": tags,
            "category": category_row["category"],
            "category_code": category_row["category_code"],
            "category_source": category_row["category_source"],
            "category_updated": category_row["category_updated"],
            "content": content,
            "content_html": html,
        }
    )


@app.route("/api/render", methods=["POST"])
def api_render():
    data = request.get_json(force=True, silent=True) or {}
    content = data.get("content", "")
    html = markdown(str(content), extensions=["fenced_code", "tables", "toc"])
    return jsonify({"content_html": html})


@app.route("/api/doc/<int:doc_id>/tags", methods=["GET", "POST"])
def api_doc_tags(doc_id: int):
    conn = connect_db()
    cur = conn.cursor()

    if request.method == "GET":
        cur.execute(
            "SELECT tag, source FROM tags WHERE doc_id=? ORDER BY tag", (doc_id,)
        )
        rows = cur.fetchall()
        conn.close()
        return jsonify([{"tag": r["tag"], "source": r["source"]} for r in rows])

    data = request.get_json(force=True, silent=True) or {}
    tag = normalize_tag(str(data.get("tag", "")))
    if not tag:
        conn.close()
        return jsonify({"error": "Empty tag"}), 400

    cur.execute("INSERT OR IGNORE INTO tags(doc_id, tag, source) VALUES (?, ?, 'manual')", (doc_id, tag))
    cur.execute("UPDATE tags SET source='manual' WHERE doc_id=? AND tag=?", (doc_id, tag))
    cur.execute("DELETE FROM tag_blocks WHERE doc_id=? AND tag=?", (doc_id, tag))
    conn.commit()
    cur.execute(
        "SELECT tag, source FROM tags WHERE doc_id=? ORDER BY tag", (doc_id,)
    )
    rows = cur.fetchall()
    conn.close()
    return jsonify([{"tag": r["tag"], "source": r["source"]} for r in rows])


@app.route("/api/doc/<int:doc_id>/tags/<tag>", methods=["DELETE"])
def api_doc_tag_delete(doc_id: int, tag: str):
    tag = normalize_tag(tag)
    conn = connect_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM tags WHERE doc_id=? AND tag=?", (doc_id, tag))
    cur.execute("INSERT OR IGNORE INTO tag_blocks(doc_id, tag) VALUES (?, ?)", (doc_id, tag))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


# -------------------------------
# AI classification endpoints
# -------------------------------


@app.route("/api/ai/classify/<int:doc_id>", methods=["POST"])
def api_ai_classify(doc_id: int):
    cfg = load_config()
    if not ai_enabled(cfg):
        return jsonify({"error": "AI is not configured"}), 400

    conn = connect_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT id, path, title, mtime, size, category, category_code, category_source, category_updated FROM docs WHERE id=?",
        (doc_id,),
    )
    row = cur.fetchone()
    if not row:
        conn.close()
        return jsonify({"error": "Not found"}), 404

    path = row["path"]
    try:
        text = read_text(path)
    except OSError:
        conn.close()
        return jsonify({"error": "Failed to read file"}), 500

    try:
        result = call_ai_classify(text, path, cfg)
    except Exception as exc:
        conn.close()
        return jsonify({"error": f"AI request failed: {exc}"}), 500

    clear_ai_tags(cur, doc_id)
    apply_ai_tags(cur, doc_id, result.get("tags", []))
    update_category(
        cur,
        doc_id,
        result.get("category", "general"),
        result.get("category_code", "GEN"),
    )
    conn.commit()

    cur.execute(
        "SELECT tag, source FROM tags WHERE doc_id=? ORDER BY tag", (doc_id,)
    )
    tags = [{"tag": r["tag"], "source": r["source"]} for r in cur.fetchall()]
    cur.execute(
        "SELECT category, category_code, category_source, category_updated FROM docs WHERE id=?",
        (doc_id,),
    )
    cat = cur.fetchone()
    conn.close()

    html = markdown(text, extensions=["fenced_code", "tables", "toc"])
    return jsonify(
        {
            "id": row["id"],
            "title": row["title"],
            "path": row["path"],
            "mtime": row["mtime"],
            "size": row["size"],
            "tags": tags,
            "category": cat["category"] if cat else None,
            "category_code": cat["category_code"] if cat else None,
            "category_source": cat["category_source"] if cat else None,
            "category_updated": cat["category_updated"] if cat else None,
            "content": text,
            "content_html": html,
        }
    )


@app.route("/api/ai/classify_all", methods=["POST"])
def api_ai_classify_all():
    cfg = load_config()
    if not ai_enabled(cfg):
        return jsonify({"error": "AI is not configured"}), 400

    data = request.get_json(force=True, silent=True) or {}
    force = bool(data.get("force", False))
    limit = int(data.get("limit", 0)) if data.get("limit") else 0

    with AI_JOB_LOCK:
        if AI_JOB_STATE["status"] == "running":
            return jsonify({"error": "AI classify is already running"}), 409
        AI_JOB_STATE.update(
            {
                "status": "running",
                "total": 0,
                "processed": 0,
                "classified": 0,
                "failed": 0,
                "errors": [],
                "started_at": time.time(),
                "finished_at": None,
            }
        )

    def worker():
        conn = connect_db()
        cur = conn.cursor()
        cur.execute(
            "SELECT id, path, category, category_source FROM docs ORDER BY mtime DESC"
        )
        rows = cur.fetchall()

        targets = []
        for row in rows:
            if limit and len(targets) >= limit:
                break
            if not force and row["category"]:
                continue
            targets.append(row)

        with AI_JOB_LOCK:
            AI_JOB_STATE["total"] = len(targets)

        for row in targets:
            path = row["path"]
            try:
                text = read_text(path)
            except OSError:
                with AI_JOB_LOCK:
                    AI_JOB_STATE["failed"] += 1
                    if len(AI_JOB_STATE["errors"]) < 10:
                        AI_JOB_STATE["errors"].append(
                            {"path": path, "error": "read_failed"}
                        )
                    AI_JOB_STATE["processed"] += 1
                continue

            try:
                result = call_ai_classify(text, path, cfg)
            except Exception as exc:
                with AI_JOB_LOCK:
                    AI_JOB_STATE["failed"] += 1
                    if len(AI_JOB_STATE["errors"]) < 10:
                        AI_JOB_STATE["errors"].append(
                            {"path": path, "error": str(exc)}
                        )
                    AI_JOB_STATE["processed"] += 1
                continue

            clear_ai_tags(cur, row["id"])
            apply_ai_tags(cur, row["id"], result.get("tags", []))
            update_category(
                cur,
                row["id"],
                result.get("category", "general"),
                result.get("category_code", "GEN"),
            )
            conn.commit()
            with AI_JOB_LOCK:
                AI_JOB_STATE["classified"] += 1
                AI_JOB_STATE["processed"] += 1

        conn.close()
        with AI_JOB_LOCK:
            AI_JOB_STATE["status"] = "done"
            AI_JOB_STATE["finished_at"] = time.time()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()

    with AI_JOB_LOCK:
        return jsonify(dict(AI_JOB_STATE))


@app.route("/api/ai/classify_all/status", methods=["GET"])
def api_ai_classify_all_status():
    with AI_JOB_LOCK:
        return jsonify(dict(AI_JOB_STATE))


# -------------------------------
# Startup
# -------------------------------


def main() -> None:
    init_db()
    cfg = load_config()
    WATCH_MANAGER.start(cfg.get("root_paths", []), cfg)
    start_background_scanner()
    app.run(host="127.0.0.1", port=5178, debug=True)


if __name__ == "__main__":
    main()
