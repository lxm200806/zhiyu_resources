"""ComfyUI HTTP + WebSocket 批量提交。"""

from __future__ import annotations

import copy
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from .catalog import load_json_config

CONFIG_DIR = Path(__file__).resolve().parent / "config"


def comfy_settings() -> dict:
    try:
        return load_json_config("comfy.json")
    except FileNotFoundError:
        return {"server": "http://127.0.0.1:8188"}


def default_server() -> str:
    return comfy_settings().get("server") or "http://127.0.0.1:8188"


def engine_for_render(render: str) -> str:
    route = comfy_settings().get("route") or {}
    return route.get(render) or "zimage"


def resolve_engine(job: dict, override: str | None = None) -> str:
    if override and override != "auto":
        return override
    return job.get("engine") or engine_for_render(job.get("render") or "")


def load_engine(name: str) -> tuple[dict, dict]:
    settings = comfy_settings()
    spec = (settings.get("engines") or {}).get(name)
    if not spec:
        raise KeyError(f"comfy.json 里没有引擎 {name}，可选: {list((settings.get('engines') or {}).keys())}")
    workflow = load_workflow(CONFIG_DIR / spec["workflow"])
    mapping = load_json_config(spec["map"])
    return workflow, mapping


def load_workflow(path: Path | None = None) -> dict:
    workflow_path = path or (CONFIG_DIR / "workflow.krea2.api.json")
    if not workflow_path.exists():
        raise FileNotFoundError(
            f"找不到 {workflow_path}。确认 comfy.json 的 engines 指向存在的 API 工作流。"
        )
    return json.loads(workflow_path.read_text(encoding="utf-8"))


def _set_input(workflow: dict, spec: dict | list | None, value: Any) -> None:
    if spec is None or value is None:
        return
    if isinstance(spec, list):
        for item in spec:
            _set_input(workflow, item, value)
        return
    if not isinstance(spec, dict):
        return
    node_id = str(spec["node"])
    field = spec["field"]
    if node_id not in workflow:
        raise KeyError(f"workflow 里没有节点 {node_id}，请改 config/workflow_map.json")
    workflow[node_id].setdefault("inputs", {})[field] = value


def fill_workflow(workflow: dict, job: dict, mapping: dict | None = None) -> dict:
    mapping = mapping or load_json_config("workflow_map.json")
    filled = copy.deepcopy(workflow)
    _set_input(filled, mapping.get("prompt"), job["prompt"])
    _set_input(filled, mapping.get("negative"), job["negative"])
    _set_input(filled, mapping.get("seed"), int(job["seed"]))
    _set_input(filled, mapping.get("filename_prefix"), job["comfy_prefix"])
    _set_input(filled, mapping.get("width"), int(job["width"]))
    _set_input(filled, mapping.get("height"), int(job["height"]))
    return filled


def _request(server: str, path: str, data: dict | None = None, timeout: int = 60) -> Any:
    url = server.rstrip("/") + path
    body = None
    headers = {}
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if not raw:
                return None
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"ComfyUI {exc.code} {path}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"连不上 ComfyUI {server}: {exc.reason}") from exc


def ping(server: str) -> dict:
    return _request(server, "/system_stats")


def queue_prompt(server: str, workflow: dict, client_id: str) -> str:
    result = _request(server, "/prompt", {"prompt": workflow, "client_id": client_id})
    prompt_id = result.get("prompt_id")
    if not prompt_id:
        raise RuntimeError(f"ComfyUI 未返回 prompt_id: {result}")
    return prompt_id


def wait_history(server: str, prompt_id: str, timeout: int = 300) -> dict:
    deadline = time.time() + timeout
    started = time.time()
    last_note = 0.0
    while time.time() < deadline:
        history = _request(server, f"/history/{prompt_id}")
        if history and prompt_id in history:
            return history[prompt_id]
        elapsed = time.time() - started
        if elapsed - last_note >= 10:
            print(f"  waiting ComfyUI {int(elapsed)}s", flush=True)
            last_note = elapsed
        time.sleep(0.8)
    raise TimeoutError(f"等待 ComfyUI 任务超时: {prompt_id}")


def download_outputs(
    server: str,
    history: dict,
    dest_dir: Path,
    relpath: str,
) -> list[Path]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    outputs = history.get("outputs") or {}
    image_index = 0
    for node in outputs.values():
        for image in node.get("images") or []:
            query = urllib.parse.urlencode(
                {
                    "filename": image["filename"],
                    "subfolder": image.get("subfolder", ""),
                    "type": image.get("type", "output"),
                }
            )
            url = server.rstrip("/") + f"/view?{query}"
            if image_index == 0:
                target = dest_dir / relpath
            else:
                target = dest_dir / relpath.replace(".png", f"_{image_index}.png")
            target.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(url, target)
            saved.append(target)
            image_index += 1
    return saved


def run_job(
    job: dict,
    workflow: dict,
    mapping: dict,
    dest_dir: Path,
    server: str,
    timeout: int = 300,
) -> list[Path]:
    client_id = str(uuid.uuid4())
    filled = fill_workflow(workflow, job, mapping)
    prompt_id = queue_prompt(server, filled, client_id)
    history = wait_history(server, prompt_id, timeout=timeout)
    status = (history.get("status") or {}).get("status_str", "")
    if status == "error":
        raise RuntimeError(f"ComfyUI 执行失败 {job['key']}: {history.get('status')}")
    return download_outputs(server, history, dest_dir, job["filename"])
