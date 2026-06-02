from __future__ import annotations

import argparse
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from vision_service import DEFAULT_ROOT as VISION_DEFAULT_ROOT
from vision_service import RESULT_DIR_NAME, VisionRunRequest, safe_root
from vision_service import run_pipeline


ROOT = Path(__file__).resolve().parent


def normalize_input_dir(value: Any) -> Path:
    text = str(value or "").strip()
    current_image_terms = (
        "当前图像目录",
        "当前图片目录",
        "当前图像文件夹",
        "当前图片文件夹",
        "当前图像",
        "当前图片",
        "默认图像目录",
        "默认图片目录",
    )
    if not text or any(term in text for term in current_image_terms):
        return VISION_DEFAULT_ROOT
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = (ROOT / path).resolve()
    return path


class A2ATask(BaseModel):
    task_type: str
    assigned_agent: str | None = None
    params: dict[str, Any] = {}
    priority: int = 5


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def create_app(agent_id: str) -> FastAPI:
    app = FastAPI(title=f"uav-more {agent_id}")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.mount("/result", StaticFiles(directory=str(VISION_DEFAULT_ROOT / RESULT_DIR_NAME)), name="result")
    app.mount("/image", StaticFiles(directory=str(VISION_DEFAULT_ROOT)), name="image")

    state = {
        "agent_id": agent_id,
        "agent_type": "uav",
        "online": True,
        "battery": 96.0,
        "mode": "idle",
        "current_task_id": None,
        "last_update_time": time.time(),
        "position": {"x": 0.0, "y": 0.0, "z": 0.0},
        "geo_position": {"lng": 113.043409, "lat": 28.259933, "alt": 0.0},
    }
    history: list[dict[str, Any]] = []
    card = {
        "agent_id": agent_id,
        "agent_type": "uav",
        "name": f"{agent_id} 视觉处理无人机" if agent_id == "uav1" else f"{agent_id} 无人机",
        "description": "uav-more local simulated UAV Agent",
        "capabilities": [
            "image_stitch_detect",
            "object_detect",
            "vision_process",
            "take_photo",
            "return_home",
            "hover",
            "report_status",
        ],
    }

    def finish_task(task_id: str, success: bool, summary: str, data: dict[str, Any]) -> dict[str, Any]:
        state["mode"] = "idle"
        state["current_task_id"] = None
        state["battery"] = max(0.0, float(state["battery"]) - 0.6)
        state["last_update_time"] = time.time()
        result = {
            "task_id": task_id,
            "agent_id": agent_id,
            "success": success,
            "summary": summary,
            "data": data,
            "started_at": data.get("started_at", time.time()),
            "finished_at": time.time(),
        }
        history.insert(0, result)
        del history[50:]
        return {"jsonrpc": "2.0", "method": "tasks/status", "state": "completed" if success else "failed", "result": result}

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "agent_id": agent_id}

    @app.get("/agent-card")
    def agent_card() -> dict[str, Any]:
        return card

    @app.get("/state")
    def get_state() -> dict[str, Any]:
        return {"state": state, "history": history[:20]}

    @app.post("/a2a/tasks/send")
    def send_task(task: A2ATask) -> dict[str, Any]:
        task_id = new_id("task")
        started_at = time.time()
        state["mode"] = "working"
        state["current_task_id"] = task_id
        state["last_update_time"] = started_at

        if task.assigned_agent not in {None, agent_id, "broadcast"}:
            return finish_task(task_id, False, f"任务目标不是当前无人机: {task.assigned_agent}", {"started_at": started_at})

        if task.task_type == "image_stitch_detect":
            input_dir = normalize_input_dir(task.params.get("input_dir") or task.params.get("root"))
            try:
                vision = run_pipeline(input_dir.resolve())
                summary = f"完成图像拼接与YOLOv8检测，目标数 {vision.get('detection_summary', {}).get('count', 0)}"
                artifacts = []
                for name, item, artifact_type in (
                    ("final_stitch", vision.get("final_stitch"), "image"),
                    ("final_detect", vision.get("final_detect"), "image"),
                    ("detections_json", vision.get("detections_json"), "json"),
                ):
                    if isinstance(item, dict) and item.get("url"):
                        artifacts.append({
                            "type": artifact_type,
                            "name": name,
                            "url": item["url"],
                            "data": item,
                        })
                return finish_task(task_id, True, summary, {"started_at": started_at, "vision_result": vision, "artifacts": artifacts})
            except Exception as exc:
                return finish_task(task_id, False, f"视觉服务调用失败: {exc}", {"started_at": started_at})

        if task.task_type == "take_photo":
            return finish_task(task_id, True, "完成模拟拍照", {"started_at": started_at, "artifacts": [{"type": "image", "name": "simulated_photo"}]})
        if task.task_type == "return_home":
            state["position"] = {"x": 0.0, "y": 0.0, "z": 0.0}
            return finish_task(task_id, True, "已返航", {"started_at": started_at, "position": state["position"]})
        if task.task_type == "hover":
            state["mode"] = "hovering"
            return finish_task(task_id, True, "已悬停", {"started_at": started_at})
        if task.task_type == "report_status":
            return finish_task(task_id, True, "状态已上报", {"started_at": started_at, "state": state})
        return finish_task(task_id, False, f"不支持的任务类型: {task.task_type}", {"started_at": started_at})

    @app.post("/vision/run")
    def vision_run(payload: VisionRunRequest) -> dict[str, Any]:
        result = run_pipeline(safe_root(payload.root or payload.input_dir))
        return {"task_id": new_id("vision"), "task_dir_url": "/result", "result": result}

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--agent-id", default="uav1")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8201)
    args = parser.parse_args()

    import uvicorn

    uvicorn.run(create_app(args.agent_id), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
