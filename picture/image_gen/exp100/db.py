"""exp100 的 SQLite 状态：runs / items / attempts / settings。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Iterable

from . import DB_PATH, EXP100_ROOT


def seed_for(key: str, index: int = 0) -> int:
    raw = hashlib.sha256(f"{key}:{index}".encode("utf-8")).hexdigest()[:8]
    return int(raw, 16)

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY,
  stage TEXT NOT NULL,
  style TEXT NOT NULL,
  words_file TEXT,
  config_json TEXT NOT NULL,
  chosen_style TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  word TEXT NOT NULL,
  stem TEXT NOT NULL,
  meaning_zh TEXT,
  meaning_en TEXT,
  sentence TEXT,
  pos TEXT,
  theme TEXT,
  style TEXT NOT NULL,
  engine TEXT NOT NULL,
  prompt_en TEXT,
  negative_en TEXT,
  rationale_zh TEXT,
  prompt_source TEXT,
  prompt_status TEXT NOT NULL DEFAULT 'missing',
  status TEXT NOT NULL DEFAULT 'pending',
  accepted_attempt_id INTEGER,
  accepted_rel TEXT,
  accepted_at TEXT,
  last_error TEXT,
  attempt_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(run_id, seq)
);
CREATE TABLE IF NOT EXISTS attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  item_id INTEGER NOT NULL,
  attempt_no INTEGER NOT NULL,
  mode TEXT NOT NULL,
  seed INTEGER,
  engine TEXT NOT NULL,
  width INTEGER,
  height INTEGER,
  prompt_en TEXT,
  prompt_final TEXT,
  negative_en TEXT,
  rationale_zh TEXT,
  feedback TEXT,
  image_rel TEXT,
  status TEXT NOT NULL DEFAULT 'queued',
  error TEXT,
  elapsed REAL,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  UNIQUE(item_id, attempt_no)
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE TABLE IF NOT EXISTS library_units (
  unit_key TEXT NOT NULL,
  style TEXT NOT NULL,
  run_id TEXT NOT NULL,
  book_code TEXT NOT NULL,
  book_name TEXT,
  level TEXT NOT NULL,
  unit_id TEXT NOT NULL,
  unit_no INTEGER NOT NULL,
  unit_index INTEGER NOT NULL,
  theme TEXT,
  word_count INTEGER NOT NULL,
  words_json TEXT NOT NULL,
  prompt_status TEXT NOT NULL DEFAULT 'pending',
  image_status TEXT NOT NULL DEFAULT 'pending',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(unit_key, style)
);
CREATE INDEX IF NOT EXISTS idx_items_run_status ON items(run_id, status, seq);
CREATE INDEX IF NOT EXISTS idx_attempts_item ON attempts(item_id, status, id);
CREATE INDEX IF NOT EXISTS idx_attempts_run_status ON attempts(run_id, status, id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_attempts_active
  ON attempts(item_id) WHERE status IN ('queued', 'generating');
CREATE INDEX IF NOT EXISTS idx_library_units_order
  ON library_units(style, unit_index);
CREATE UNIQUE INDEX IF NOT EXISTS idx_library_units_run
  ON library_units(style, run_id);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    EXP100_ROOT.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.executescript(SCHEMA)
    return conn


def dict_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


# ---------------------------------------------------------------- runs

def create_run(
    conn: sqlite3.Connection,
    run_id: str,
    stage: str,
    style: str,
    words_file: str | None,
    config: dict,
) -> bool:
    ts = now()
    cur = conn.execute(
        "INSERT OR IGNORE INTO runs(run_id,stage,style,words_file,config_json,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?)",
        (run_id, stage, style, words_file, json.dumps(config, ensure_ascii=False), ts, ts),
    )
    conn.commit()
    return cur.rowcount == 1


def get_run(conn: sqlite3.Connection, run_id: str) -> dict | None:
    return dict_row(conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone())


def list_runs(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM runs ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


def set_chosen_style(conn: sqlite3.Connection, run_id: str, style: str) -> None:
    conn.execute(
        "UPDATE runs SET chosen_style=?, updated_at=? WHERE run_id=?",
        (style, now(), run_id),
    )
    conn.commit()


# ---------------------------------------------------------------- library units

def upsert_library_units(conn: sqlite3.Connection, units: Iterable[dict]) -> int:
    """写入单元元数据；不改已有单元的状态。"""
    ts = now()
    n = 0
    with conn:
        for u in units:
            conn.execute(
                "INSERT INTO library_units(unit_key,style,run_id,book_code,book_name,level,unit_id,"
                "unit_no,unit_index,theme,word_count,words_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(unit_key,style) DO UPDATE SET "
                "run_id=excluded.run_id, book_code=excluded.book_code, book_name=excluded.book_name, "
                "level=excluded.level, unit_id=excluded.unit_id, unit_no=excluded.unit_no, "
                "unit_index=excluded.unit_index, theme=excluded.theme, word_count=excluded.word_count, "
                "words_json=excluded.words_json, updated_at=excluded.updated_at",
                (
                    u["unit_key"],
                    u["style"],
                    u["run_id"],
                    u["book_code"],
                    u.get("book_name") or "",
                    u["level"],
                    u["unit_id"],
                    int(u["unit_no"]),
                    int(u["unit_index"]),
                    u.get("theme") or "uncategorized",
                    int(u["word_count"]),
                    u["words_json"],
                    ts,
                    ts,
                ),
            )
            n += 1
    return n


def list_library_units(conn: sqlite3.Connection, style: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM library_units WHERE style=? ORDER BY unit_index", (style,)
    ).fetchall()
    return [dict(r) for r in rows]


def get_library_unit(conn: sqlite3.Connection, style: str, unit_key: str) -> dict | None:
    return dict_row(
        conn.execute(
            "SELECT * FROM library_units WHERE style=? AND unit_key=?",
            (style, unit_key),
        ).fetchone()
    )


def set_library_unit_prompt_status(conn: sqlite3.Connection, style: str, unit_key: str, status: str) -> None:
    conn.execute(
        "UPDATE library_units SET prompt_status=?, updated_at=? WHERE style=? AND unit_key=?",
        (status, now(), style, unit_key),
    )
    conn.commit()


def set_library_unit_image_status(conn: sqlite3.Connection, style: str, unit_key: str, status: str) -> None:
    conn.execute(
        "UPDATE library_units SET image_status=?, updated_at=? WHERE style=? AND unit_key=?",
        (status, now(), style, unit_key),
    )
    conn.commit()


def library_progress(conn: sqlite3.Connection, style: str) -> dict[str, dict]:
    rows = conn.execute(
        "SELECT u.run_id, COUNT(i.id) AS total, "
        "SUM(CASE WHEN i.prompt_status='ready' THEN 1 ELSE 0 END) AS prompts_ready, "
        "SUM(CASE WHEN i.prompt_status='error' THEN 1 ELSE 0 END) AS prompts_error, "
        "SUM(CASE WHEN i.status='accepted' THEN 1 ELSE 0 END) AS accepted, "
        "SUM(CASE WHEN i.status='error' THEN 1 ELSE 0 END) AS errors, "
        "SUM(CASE WHEN EXISTS("
        "  SELECT 1 FROM attempts a WHERE a.item_id=i.id AND a.status IN ('generated','accepted')"
        ") THEN 1 ELSE 0 END) AS images_ready, "
        "SUM(CASE WHEN EXISTS("
        "  SELECT 1 FROM attempts a WHERE a.item_id=i.id AND a.status IN ('queued','generating')"
        ") THEN 1 ELSE 0 END) AS generating "
        "FROM library_units u JOIN items i ON i.run_id=u.run_id "
        "WHERE u.style=? GROUP BY u.run_id",
        (style,),
    ).fetchall()
    out: dict[str, dict] = {}
    for r in rows:
        d = {k: int(r[k] or 0) for k in r.keys() if k != "run_id"}
        d["run_id"] = str(r["run_id"])
        out[d["run_id"]] = d
    return out


# ---------------------------------------------------------------- items

def add_items(conn: sqlite3.Connection, run_id: str, entries: Iterable[dict]) -> int:
    ts = now()
    made = 0
    for e in entries:
        cur = conn.execute(
            "INSERT OR IGNORE INTO items(run_id,seq,word,stem,meaning_zh,meaning_en,sentence,pos,theme,"
            "style,engine,status,prompt_status,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,'pending','missing',?,?)",
            (
                run_id,
                int(e["seq"]),
                e["word"],
                e["stem"],
                e.get("meaning_zh") or "",
                e.get("meaning_en") or "",
                e.get("sentence") or "",
                e.get("pos") or "",
                e.get("theme") or "",
                e["style"],
                e["engine"],
                ts,
                ts,
            ),
        )
        made += cur.rowcount
    conn.commit()
    return made


def get_items(
    conn: sqlite3.Connection,
    run_id: str,
    status: str | None = None,
    q: str | None = None,
) -> list[dict]:
    sql = "SELECT * FROM items WHERE run_id=?"
    args: list[Any] = [run_id]
    if status and status != "all":
        sql += " AND status=?"
        args.append(status)
    if q:
        sql += " AND word LIKE ?"
        args.append(f"%{q}%")
    sql += " ORDER BY seq, style"
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def get_item(conn: sqlite3.Connection, item_id: int) -> dict | None:
    return dict_row(conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone())


def set_item_prompt(
    conn: sqlite3.Connection,
    item_id: int,
    prompt_en: str,
    negative_en: str,
    rationale_zh: str,
    source: str,
) -> None:
    conn.execute(
        "UPDATE items SET prompt_en=?, negative_en=?, rationale_zh=?, prompt_source=?, "
        "prompt_status='ready', last_error=NULL, "
        "status=CASE WHEN status IN ('pending','error') THEN 'ready' ELSE status END, updated_at=? "
        "WHERE id=?",
        (prompt_en, negative_en or "", rationale_zh or "", source, now(), item_id),
    )
    conn.commit()


def set_prompt_error(conn: sqlite3.Connection, item_id: int, error: str) -> None:
    conn.execute(
        "UPDATE items SET prompt_status='error', last_error=?, updated_at=? WHERE id=?",
        (error[:1000], now(), item_id),
    )
    conn.commit()


def set_item_status(conn: sqlite3.Connection, item_id: int, status: str, error: str | None = None) -> None:
    conn.execute(
        "UPDATE items SET status=?, last_error=?, updated_at=? WHERE id=?",
        (status, error[:1000] if error else None, now(), item_id),
    )
    conn.commit()


# ---------------------------------------------------------------- attempts

def create_attempt(
    conn: sqlite3.Connection,
    item_id: int,
    mode: str,
    seed: int | None,
    engine: str,
    width: int,
    height: int,
    prompt_en: str,
    prompt_final: str,
    negative_en: str,
    rationale_zh: str,
    feedback: str = "",
) -> int:
    ts = now()
    with conn:
        active = conn.execute(
            "SELECT id FROM attempts WHERE item_id=? AND status IN ('queued','generating') LIMIT 1",
            (item_id,),
        ).fetchone()
        if active is not None:
            raise ValueError(f"item {item_id} 已有生成中的任务")
        conn.execute(
            "UPDATE items SET attempt_count=attempt_count+1, status='queued', updated_at=? WHERE id=?",
            (ts, item_id),
        )
        row = conn.execute("SELECT attempt_count, run_id, word FROM items WHERE id=?", (item_id,)).fetchone()
        if row is None:
            raise ValueError(f"item {item_id} not found")
        attempt_no = int(row["attempt_count"])
        seed_value = int(seed) if seed is not None else seed_for(str(row["word"]), attempt_no - 1)
        try:
            cur = conn.execute(
                "INSERT INTO attempts(run_id,item_id,attempt_no,mode,seed,engine,width,height,prompt_en,"
                "prompt_final,negative_en,rationale_zh,feedback,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'queued',?)",
                (
                    row["run_id"],
                    item_id,
                    attempt_no,
                    mode,
                    seed_value,
                    engine,
                    int(width),
                    int(height),
                    prompt_en,
                    prompt_final,
                    negative_en or "",
                    rationale_zh or "",
                    feedback or "",
                    ts,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"item {item_id} 已有生成中的任务") from exc
        conn.execute("UPDATE items SET last_error=NULL WHERE id=?", (item_id,))
        return int(cur.lastrowid)


def get_attempt(conn: sqlite3.Connection, attempt_id: int) -> dict | None:
    return dict_row(conn.execute("SELECT * FROM attempts WHERE id=?", (attempt_id,)).fetchone())


def list_attempts(conn: sqlite3.Connection, item_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM attempts WHERE item_id=? ORDER BY attempt_no DESC", (item_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def latest_attempt(conn: sqlite3.Connection, item_id: int) -> dict | None:
    return dict_row(
        conn.execute("SELECT * FROM attempts WHERE item_id=? ORDER BY attempt_no DESC LIMIT 1", (item_id,)).fetchone()
    )


def latest_ready_attempt(conn: sqlite3.Connection, item_id: int) -> dict | None:
    return dict_row(
        conn.execute(
            "SELECT * FROM attempts WHERE item_id=? AND status IN ('generated','accepted') "
            "ORDER BY attempt_no DESC LIMIT 1",
            (item_id,),
        ).fetchone()
    )


def set_attempt_generating(conn: sqlite3.Connection, attempt_id: int) -> None:
    conn.execute(
        "UPDATE attempts SET status='generating', started_at=? WHERE id=?",
        (now(), attempt_id),
    )
    conn.commit()


def set_attempt_generated(conn: sqlite3.Connection, attempt_id: int, image_rel: str, elapsed: float) -> None:
    with conn:
        row = conn.execute("SELECT item_id FROM attempts WHERE id=?", (attempt_id,)).fetchone()
        if row is None:
            raise ValueError(f"attempt {attempt_id} not found")
        conn.execute(
            "UPDATE attempts SET status='generated', image_rel=?, elapsed=?, error=NULL, finished_at=? WHERE id=?",
            (image_rel, float(elapsed), now(), attempt_id),
        )
        conn.execute(
            "UPDATE items SET status='review', last_error=NULL, updated_at=? WHERE id=?",
            (now(), row["item_id"]),
        )


def set_attempt_error(conn: sqlite3.Connection, attempt_id: int, error: str) -> None:
    with conn:
        row = conn.execute("SELECT item_id FROM attempts WHERE id=?", (attempt_id,)).fetchone()
        if row is None:
            return
        item_id = int(row["item_id"])
        conn.execute(
            "UPDATE attempts SET status='error', error=?, finished_at=? WHERE id=?",
            (error[:2000], now(), attempt_id),
        )
        has_ready = conn.execute(
            "SELECT 1 FROM attempts WHERE item_id=? AND status IN ('generated','accepted') LIMIT 1",
            (item_id,),
        ).fetchone()
        status = "review" if has_ready else "error"
        conn.execute(
            "UPDATE items SET status=?, last_error=?, updated_at=? WHERE id=?",
            (status, error[:1000], now(), item_id),
        )


def accept_attempt(
    conn: sqlite3.Connection,
    item_id: int,
    attempt_id: int,
    accepted_rel: str | None = None,
) -> dict:
    """只更新数据库状态；文件复制由 engines.accept_attempt 负责。"""
    with conn:
        item = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        att = conn.execute("SELECT * FROM attempts WHERE id=? AND item_id=?", (attempt_id, item_id)).fetchone()
        if item is None or att is None:
            raise ValueError("item or attempt not found")
        if att["status"] not in ("generated", "accepted"):
            raise ValueError("attempt 还没有成功出图")
        old = item["accepted_attempt_id"]
        if old and int(old) != int(attempt_id):
            conn.execute("UPDATE attempts SET status='generated' WHERE id=?", (old,))
        conn.execute("UPDATE attempts SET status='accepted' WHERE id=?", (attempt_id,))
        target_rel = accepted_rel or f'accepted/{item["style"]}/{item["stem"]}.png'
        ts = now()
        conn.execute(
            "UPDATE items SET accepted_attempt_id=?, accepted_rel=?, accepted_at=?, status='accepted', "
            "last_error=NULL, updated_at=? WHERE id=?",
            (attempt_id, target_rel, ts, ts, item_id),
        )
        return {
            "item_id": item_id,
            "attempt_id": attempt_id,
            "accepted_rel": target_rel,
            "style": item["style"],
            "stem": item["stem"],
        }


def recover_stale(conn: sqlite3.Connection, run_ids: Iterable[str] | None = None) -> int:
    """把中断的 queued/generating attempt 标为 error；可按 run 限定范围。"""
    ts = now()
    ids = None if run_ids is None else list(run_ids)
    if ids == []:
        return 0
    where = ""
    args: list[Any] = [ts]
    item_where = ""
    item_args: list[Any] = []
    if ids is not None:
        placeholders = ",".join("?" for _ in ids)
        where = f" AND run_id IN ({placeholders})"
        item_where = f" AND run_id IN ({placeholders})"
        args.extend(ids)
        item_args.extend(ids)
    cur = conn.execute(
        "UPDATE attempts SET status='error', error='interrupted by restart', finished_at=? "
        "WHERE status IN ('queued','generating')" + where,
        args,
    )
    count = cur.rowcount
    rows = conn.execute(
        "SELECT id FROM items WHERE status IN ('queued','generating')" + item_where, item_args
    ).fetchall()
    for row in rows:
        item_id = int(row["id"])
        has_ready = conn.execute(
            "SELECT 1 FROM attempts WHERE item_id=? AND status IN ('generated','accepted') LIMIT 1",
            (item_id,),
        ).fetchone()
        conn.execute(
            "UPDATE items SET status=?, updated_at=? WHERE id=?",
            ("review" if has_ready else "ready", ts, item_id),
        )
    conn.commit()
    return count


# ---------------------------------------------------------------- stats

def counts(conn: sqlite3.Connection, run_id: str) -> dict[str, int]:
    rows = conn.execute(
        "SELECT status, COUNT(*) AS n FROM items WHERE run_id=? GROUP BY status", (run_id,)
    ).fetchall()
    out = {str(r["status"]): int(r["n"]) for r in rows}
    out["total"] = sum(out.values())
    return out


def prompt_counts(conn: sqlite3.Connection, run_id: str) -> dict[str, int]:
    rows = conn.execute(
        "SELECT prompt_status, COUNT(*) AS n FROM items WHERE run_id=? GROUP BY prompt_status", (run_id,)
    ).fetchall()
    return {str(r["prompt_status"]): int(r["n"]) for r in rows}


# ---------------------------------------------------------------- settings

def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
    conn.commit()


def get_setting(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return str(row["value"]) if row is not None else default
