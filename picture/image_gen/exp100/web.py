"""本地人工校对网页：队列、采用、重写/换 seed、attempt 历史。"""

from __future__ import annotations

import json
import mimetypes
import queue
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from image_gen.comfy import default_server

from . import EXP100_ROOT, IMAGE_EXTS
from . import db, deepseek, engines

HTML_PATH = Path(__file__).with_name("review.html")


class GenerationWorker:
    """单 GPU worker；数字越小越先执行。网页重生成 0，单元批量 10。"""

    def __init__(self, comfy_server: str):
        self.comfy_server = comfy_server
        self.jobs: queue.PriorityQueue = queue.PriorityQueue()
        self.thread = threading.Thread(target=self._work, daemon=True)
        self.thread.start()

    def enqueue(self, attempt_id: int, priority: int = 0) -> None:
        self.jobs.put((int(priority), int(attempt_id)))

    def stop(self) -> None:
        self.jobs.put((10**9, None))

    def _work(self) -> None:
        while True:
            _priority, attempt_id = self.jobs.get()
            if attempt_id is None:
                return
            conn = db.connect()
            try:
                engines.run_attempt(conn, attempt_id, server=self.comfy_server)
            except Exception as exc:  # noqa: BLE001
                print(f"[web] attempt {attempt_id} failed: {str(exc)[:300]}", flush=True)
            finally:
                conn.close()


class Exp100Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address,
        handler,
        run_id: str | None,
        comfy_server: str,
        *,
        style: str | None = None,
        worker: GenerationWorker | None = None,
    ):
        super().__init__(address, handler)
        self.run_id = run_id
        self.style = style
        self.comfy_server = comfy_server
        self.worker = worker or GenerationWorker(comfy_server)
        self._owns_worker = worker is None

    def enqueue(self, attempt_id: int, priority: int = 0) -> None:
        self.worker.enqueue(attempt_id, priority)

    def stop_worker(self) -> None:
        if self._owns_worker:
            self.worker.stop()


def _attempt_payload(attempt: dict | None) -> dict | None:
    if not attempt:
        return None
    data = dict(attempt)
    rel = data.get("image_rel")
    data["image_url"] = "/files/" + urllib.parse.quote(str(rel), safe="/") if rel else None
    return data


def _item_payload(conn, item: dict, include_attempts: bool = False) -> dict:
    latest = db.latest_ready_attempt(conn, int(item["id"])) or db.latest_attempt(conn, int(item["id"]))
    data = dict(item)
    data["latest"] = _attempt_payload(latest)
    data["final_prompt"] = (
        engines.assemble_final_prompt(
            item.get("prompt_en") or "", item.get("negative_en") or "", item["style"]
        )
        if item.get("prompt_en")
        else ""
    )
    if item.get("accepted_rel"):
        data["accepted_url"] = "/files/" + urllib.parse.quote(str(item["accepted_rel"]), safe="/")
    if include_attempts:
        data["attempts"] = [_attempt_payload(a) for a in db.list_attempts(conn, int(item["id"]))]
    return data


class Handler(BaseHTTPRequestHandler):
    server: Exp100Server

    def log_message(self, fmt: str, *args) -> None:
        print(f"[web] {self.address_string()} {fmt % args}", flush=True)

    # ------------------------------------------------------------ helpers
    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > 1_000_000:
            raise ValueError("请求体太大")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def _serve_html(self) -> None:
        try:
            body = HTML_PATH.read_bytes()
        except OSError:
            self._json(500, {"error": "review.html 不存在"})
            return
        self._send(200, body, "text/html; charset=utf-8")

    def _serve_file(self, raw_rel: str) -> None:
        rel = urllib.parse.unquote(raw_rel)
        if not rel or rel.startswith("/") or ".." in Path(rel).parts:
            self._json(403, {"error": "非法路径"})
            return
        target = (EXP100_ROOT / rel).resolve()
        root = EXP100_ROOT.resolve()
        try:
            if not target.is_relative_to(root):
                raise ValueError
        except (ValueError, AttributeError):
            self._json(403, {"error": "非法路径"})
            return
        if target.suffix.lower() not in IMAGE_EXTS:
            self._json(403, {"error": "只允许图片"})
            return
        if not target.is_file():
            self._json(404, {"error": "文件不存在"})
            return
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self._send(200, target.read_bytes(), ctype)

    def _resolve_run(self, conn, explicit: str | None = None) -> str:
        run_id = explicit or self.server.run_id
        if not run_id:
            from . import library

            run_id = library.default_run_id(conn, self.server.style or library.chosen_style())
        if not run_id:
            raise ValueError("还没有可用的单元")
        if db.get_run(conn, run_id) is None:
            raise ValueError(f"run {run_id} 不存在")
        return run_id

    def _run(self, conn, run_id: str) -> dict | None:
        return db.get_run(conn, run_id)

    # ------------------------------------------------------------ GET
    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        try:
            if path in ("/", "/index.html"):
                self._serve_html()
                return
            if path.startswith("/files/"):
                self._serve_file(path[len("/files/"):])
                return
            conn = db.connect()
            try:
                if path == "/api/library/units":
                    self._library_units(conn, query)
                else:
                    run_id = self._resolve_run(conn, query.get("run"))
                    if path == "/api/state":
                        self._state(conn, run_id)
                    elif path == "/api/items":
                        self._items(conn, query, run_id)
                    elif path == "/api/item":
                        self._item(conn, query, run_id)
                    elif path == "/api/attempt":
                        self._attempt(conn, query, run_id)
                    else:
                        self._json(404, {"error": "not found"})
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            self._json(400, {"error": str(exc)})

    def _library_units(self, conn, query: dict) -> None:
        from . import library

        style = query.get("style") or self.server.style or "mixed"
        units = library.units_payload(conn, style)
        self._json(
            200,
            {
                "style": style,
                "units": units,
                "default_run_id": library.default_run_id(conn, style),
                "library": True,
            },
        )

    def _state(self, conn, run_id: str) -> None:
        run = self._run(conn, run_id)
        if run is None:
            self._json(404, {"error": "run 不存在"})
            return
        run_cfg = {}
        try:
            run_cfg = json.loads(run.get("config_json") or "{}")
        except ValueError:
            run_cfg = {}
        accepted = db.get_items(conn, run_id, status="accepted")
        unit = None
        if run.get("stage") == "unit":
            from . import library

            unit_row = db.get_library_unit(conn, str(run.get("style")), str(run_cfg.get("unit_key") or ""))
            if unit_row:
                unit = {k: v for k, v in unit_row.items() if k != "words_json"}
                unit["counts"] = library.unit_counts(conn, unit_row)
        self._json(
            200,
            {
                "run": run,
                "config": run_cfg,
                "unit": unit,
                "library": True,
                "counts": db.counts(conn, run_id),
                "prompt_counts": db.prompt_counts(conn, run_id),
                "accepted": len(accepted),
            },
        )

    def _items(self, conn, query: dict, run_id: str) -> None:
        status = query.get("status") or "all"
        q = query.get("q") or ""
        items = db.get_items(conn, run_id, status=status, q=q)
        self._json(200, {"items": [_item_payload(conn, it) for it in items]})

    def _item(self, conn, query: dict, run_id: str) -> None:
        item_id = int(query.get("id") or query.get("item_id") or 0)
        item = db.get_item(conn, item_id)
        if item is None or item["run_id"] != run_id:
            self._json(404, {"error": "item 不存在"})
            return
        self._json(200, {"item": _item_payload(conn, item, include_attempts=True)})

    def _attempt(self, conn, query: dict, run_id: str) -> None:
        attempt_id = int(query.get("id") or query.get("attempt_id") or 0)
        attempt = db.get_attempt(conn, attempt_id)
        if attempt is None or attempt["run_id"] != run_id:
            self._json(404, {"error": "attempt 不存在"})
            return
        self._json(200, {"attempt": _attempt_payload(attempt)})

    # ------------------------------------------------------------ POST
    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        try:
            body = self._read_json()
            conn = db.connect()
            try:
                run_id = self._resolve_run(conn, body.get("run_id"))
                if parsed.path == "/api/prompt":
                    self._save_prompt(conn, body, run_id)
                elif parsed.path == "/api/regenerate":
                    self._regenerate(conn, body, run_id)
                elif parsed.path == "/api/accept":
                    self._accept(conn, body, run_id)
                else:
                    self._json(404, {"error": "not found"})
            finally:
                conn.close()
        except deepseek.DeepSeekError as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            self._json(400, {"error": str(exc)})

    def _get_item_checked(self, conn, body: dict, run_id: str) -> dict:
        item_id = int(body.get("item_id") or 0)
        item = db.get_item(conn, item_id)
        if item is None or item["run_id"] != run_id:
            raise ValueError("item 不存在")
        return item

    def _save_prompt(self, conn, body: dict, run_id: str) -> None:
        item = self._get_item_checked(conn, body, run_id)
        prompt = str(body.get("prompt_en") or "").strip()
        if not prompt:
            raise ValueError("prompt_en 不能为空")
        negative = str(body.get("negative_en") or item.get("negative_en") or "")
        rationale = str(body.get("rationale_zh") or item.get("rationale_zh") or "")
        engines.set_prompt(conn, item, prompt, negative, rationale, "manual")
        self._json(200, {"item": _item_payload(conn, db.get_item(conn, item["id"]), include_attempts=True)})

    def _regenerate(self, conn, body: dict, run_id: str) -> None:
        item = self._get_item_checked(conn, body, run_id)
        mode = str(body.get("mode") or "new_seed")
        feedback = str(body.get("feedback") or "").strip()
        if mode == "feedback":
            if not feedback:
                raise ValueError("重写提示词需要填写不合适原因")
            payload = deepseek.generate_prompt(
                _record_for_prompt(item),
                item["style"],
                engines.style_cfg(item["style"]),
                feedback=feedback,
                previous_prompt=item.get("prompt_en") or "",
            )
            engines.set_prompt(
                conn,
                item,
                payload["prompt_en"],
                payload.get("negative_en") or "",
                payload.get("rationale_zh") or "",
                "feedback",
            )
            item = db.get_item(conn, int(item["id"]))
        elif mode == "manual":
            prompt = str(body.get("prompt_en") or "").strip()
            if not prompt:
                raise ValueError("prompt_en 不能为空")
            negative = str(body.get("negative_en") or item.get("negative_en") or "")
            rationale = str(body.get("rationale_zh") or item.get("rationale_zh") or "")
            engines.set_prompt(conn, item, prompt, negative, rationale, "manual")
            item = db.get_item(conn, int(item["id"]))
        elif mode != "new_seed":
            raise ValueError(f"未知 mode {mode}")
        if not item.get("prompt_en"):
            raise ValueError("这个 item 还没有提示词")
        attempt_id = engines.make_attempt(conn, item, mode, feedback=feedback)
        self.server.enqueue(attempt_id, 0)
        self._json(200, {"attempt_id": attempt_id, "status": "queued"})

    def _accept(self, conn, body: dict, run_id: str) -> None:
        item = self._get_item_checked(conn, body, run_id)
        attempt_id = int(body.get("attempt_id") or 0)
        if not attempt_id:
            latest = db.latest_ready_attempt(conn, int(item["id"]))
            if latest is None:
                raise ValueError("还没有可采用的图片")
            attempt_id = int(latest["id"])
        meta = engines.accept_attempt_files(conn, int(item["id"]), attempt_id)
        self._json(200, {"ok": True, "accepted": meta})


def _record_for_prompt(item: dict) -> dict:
    return {
        "word": item["word"],
        "meaning_zh": item.get("meaning_zh") or "",
        "meaning_en": item.get("meaning_en") or "",
        "sentence": item.get("sentence") or "",
        "pos": item.get("pos") or "",
        "theme": item.get("theme") or "",
    }


def create_library_server(
    host: str,
    port: int,
    style: str,
    *,
    comfy_server: str | None = None,
    worker: GenerationWorker | None = None,
    open_browser: bool = False,
) -> Exp100Server:
    """创建 library 模式服务器；调用方负责 serve_forever 和 worker 生命周期。"""
    from . import library

    conn = db.connect()
    try:
        default_run = library.default_run_id(conn, style)
    finally:
        conn.close()
    server = Exp100Server(
        (host, port),
        Handler,
        default_run,
        comfy_server or default_server(),
        style=style,
        worker=worker,
    )
    url = f"http://{host}:{port}/"
    print(f"[web] library style={style} {url}  (Ctrl+C 退出)", flush=True)
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    return server
