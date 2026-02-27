from __future__ import annotations

import json
import io
import os
import queue
import shutil
import signal
import socket
import subprocess
import threading
import time
import uuid
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field


BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
OUTPUTS_DIR = BASE_DIR / "outputs"
OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR = BASE_DIR / "uploads"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

PYTHON_EXECUTABLE = os.environ.get("AUTOFIGURE_PYTHON") or sys.executable

DEFAULT_SAM_PROMPT = "icon,person,animal,robot"
DEFAULT_PLACEHOLDER_MODE = "label"
DEFAULT_MERGE_THRESHOLD = 0.01

SVG_EDIT_CANDIDATES = [
    ("vendor/svg-edit/editor/index.html", WEB_DIR / "vendor" / "svg-edit" / "editor" / "index.html"),
    ("vendor/svg-edit/editor.html", WEB_DIR / "vendor" / "svg-edit" / "editor.html"),
    ("vendor/svg-edit/index.html", WEB_DIR / "vendor" / "svg-edit" / "index.html"),
]


def _resolve_svg_edit_path() -> tuple[bool, str | None]:
    for rel, path in SVG_EDIT_CANDIDATES:
        if path.is_file():
            return True, f"/{rel}"
    return False, None


@dataclass
class Job:
    job_id: str
    output_dir: Path
    process: Optional[subprocess.Popen]
    queue: queue.Queue
    log_path: Path
    run_mode: str = "original"
    bridge_stage: str = ""
    bridge_context: dict = field(default_factory=dict)
    log_lock: threading.Lock = field(default_factory=threading.Lock)
    seen: set[str] = field(default_factory=set)
    done: bool = False

    def push(self, event: str, data: dict) -> None:
        self.queue.put({"event": event, "data": data})

    def write_log(self, stream: str, line: str) -> None:
        with self.log_lock:
            with open(self.log_path, "a", encoding="utf-8") as handle:
                handle.write(f"[{stream}] {line}\n")


class RunRequest(BaseModel):
    method_text: str = Field(..., min_length=1)
    provider: str = "bianxie"
    run_mode: Optional[str] = "original"
    manual_bridge_interaction_mode: Optional[str] = "chat_only"
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    image_model: Optional[str] = None
    svg_model: Optional[str] = None
    sam_prompt: Optional[str] = None
    sam_backend: Optional[str] = None
    sam_api_key: Optional[str] = None
    sam_max_masks: Optional[int] = None
    placeholder_mode: Optional[str] = None
    merge_threshold: Optional[float] = None
    optimize_iterations: Optional[int] = None
    reference_image_path: Optional[str] = None


app = FastAPI()

JOBS: dict[str, Job] = {}


@app.get("/api/config")
def get_config() -> JSONResponse:
    available, rel_path = _resolve_svg_edit_path()
    return JSONResponse(
        {
            "svgEditAvailable": available,
            "svgEditPath": rel_path,
            "runModes": ["original", "manual_bridge"],
            "manualBridgeInteractionModes": ["chat_only", "agent"],
        }
    )


def _json_dump(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _append_log_meta(log_path: Path, line: str) -> None:
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(f"[meta] {line}\n")


def _manual_bridge_dir(job: Job) -> Path:
    return job.output_dir / "manual_bridge"


def _manual_bridge_context_path(job: Job) -> Path:
    return _manual_bridge_dir(job) / "context.json"


def _manual_bridge_stage_path(job: Job) -> Path:
    return _manual_bridge_dir(job) / "stage.json"


def _manual_bridge_prompt_path(job: Job, name: str) -> Path:
    return _manual_bridge_dir(job) / "prompts" / name


def _artifact_payload(job: Job, rel_path: str, kind: str) -> dict:
    return {
        "kind": kind,
        "name": Path(rel_path).name,
        "path": rel_path,
        "url": f"/api/artifacts/{job.job_id}/{rel_path}",
    }


def _push_artifact_file(job: Job, file_path: Path, kind: str) -> None:
    if not file_path.is_file():
        return
    rel_path = file_path.relative_to(job.output_dir).as_posix()
    if rel_path in job.seen:
        return
    job.seen.add(rel_path)
    job.push("artifact", _artifact_payload(job, rel_path, kind))


def _save_manual_bridge_context(job: Job) -> None:
    payload = dict(job.bridge_context or {})
    for key in ("api_key", "sam_api_key"):
        if payload.get(key):
            payload[key] = "***redacted***"
    payload["job_id"] = job.job_id
    payload["run_mode"] = job.run_mode
    _json_dump(_manual_bridge_context_path(job), payload)


def _save_manual_bridge_stage(job: Job, note: str = "") -> None:
    payload = {
        "job_id": job.job_id,
        "run_mode": job.run_mode,
        "stage": job.bridge_stage,
        "done": bool(job.done),
        "note": note,
    }
    _json_dump(_manual_bridge_stage_path(job), payload)


def _manual_bridge_status_payload(job: Job, note: str = "") -> dict:
    return {
        "state": "awaiting_manual_input",
        "run_mode": job.run_mode,
        "stage": job.bridge_stage,
        "note": note,
    }


def _write_manual_bridge_step1_prompt(job: Job) -> Path:
    ctx = job.bridge_context
    interaction = ctx.get("manual_bridge_interaction_mode", "chat_only")
    method_text = ctx.get("method_text", "")
    ref_path = ctx.get("reference_image_path") or ""

    # Keep prompt semantics aligned with upstream generate_figure_from_method.
    if ref_path:
        core_prompt = f"""Generate a figure to visualize the method described below.

You should closely imitate the visual (artistic) style of the reference figure I provide, focusing only on aesthetic aspects, NOT on layout or structure.

Specifically, match:
- overall visual tone and mood
- illustration abstraction level
- line style
- color usage
- shading style
- icon and shape style
- arrow and connector aesthetics
- typography feel

The content structure, number of components, and layout may differ freely.
Only the visual style should be consistent.

The goal is that the figure looks like it was drawn by the same illustrator using the same visual design language as the reference figure.

Below is the method section of the paper:
\"\"\"
{method_text}
\"\"\""""

        if interaction == "agent":
            io_hint = (
                "Input assets:\n"
                f"- Reference image local path: {ref_path}\n"
                "- Read that local image before generating.\n"
            )
        else:
            io_hint = (
                "Input assets:\n"
                "- User must upload one reference image together with this prompt.\n"
            )
    else:
        core_prompt = f"""Generate a professional academic journal style figure for the paper below so as to visualize the method it proposes, below is the method section of this paper:

{method_text}

The figure should be engaging and using academic journal style with cute characters."""
        io_hint = "Input assets:\n- No reference image required.\n"

    prompt = (
        "[MANUAL_BRIDGE_STEP1]\n"
        "Use the following generation prompt (kept consistent with upstream AutoFigure logic):\n\n"
        f"{core_prompt}\n\n"
        "Bridge I/O rules:\n"
        f"{io_hint}"
        "- Output exactly one image.\n"
        "- No extra explanation text.\n"
        "- User will upload the generated image to continue the pipeline.\n"
    )
    out = _manual_bridge_prompt_path(job, "step1_prompt.txt")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(prompt, encoding="utf-8")
    return out


def _write_manual_bridge_step4_prompt(job: Job) -> Path:
    ctx = job.bridge_context
    interaction = ctx.get("manual_bridge_interaction_mode", "chat_only")
    figure_path = (job.output_dir / "figure.png").resolve()
    samed_path = (job.output_dir / "samed.png").resolve()
    boxlib_path = (job.output_dir / "boxlib.json").resolve()
    placeholder_mode = str(ctx.get("placeholder_mode") or DEFAULT_PLACEHOLDER_MODE)

    if not figure_path.is_file() or not samed_path.is_file() or not boxlib_path.is_file():
        raise FileNotFoundError(
            "step4 prompt requires figure.png, samed.png, and boxlib.json in output dir"
        )

    with Image.open(figure_path) as figure_img:
        figure_width, figure_height = figure_img.size

    base_prompt = f"""编写svg代码来实现像素级别的复现这张图片（除了图标用相同大小的矩形占位符填充之外其他文字和组件，尤其是箭头样式，都要保持一致（即灰色矩形覆盖的内容就是图标））

CRITICAL DIMENSION REQUIREMENT:
- The original image has dimensions: {figure_width} x {figure_height} pixels
- Your SVG MUST use these EXACT dimensions to ensure accurate icon placement:
  - Set viewBox="0 0 {figure_width} {figure_height}"
  - Set width="{figure_width}" height="{figure_height}"
- DO NOT scale or resize the SVG
"""

    if placeholder_mode == "box":
        boxlib_content = boxlib_path.read_text(encoding="utf-8")
        core_prompt = (
            base_prompt
            + f"""
ICON COORDINATES FROM boxlib.json:
The following JSON contains precise icon coordinates detected by SAM3:
{boxlib_content}
Use these coordinates to accurately position your icon placeholders in the SVG.

Please output ONLY the SVG code, starting with <svg and ending with </svg>. Do not include any explanation or markdown formatting."""
        )
    elif placeholder_mode == "label":
        core_prompt = (
            base_prompt
            + """
PLACEHOLDER STYLE REQUIREMENT:
Look at the second image (samed.png) - each icon area is marked with a gray rectangle (#808080), black border, and a centered label like <AF>01, <AF>02, etc.

Your SVG placeholders MUST match this exact style:
- Rectangle with fill="#808080" and stroke="black" stroke-width="2"
- Centered white text showing the same label (<AF>01, <AF>02, etc.)
- Wrap each placeholder in a <g> element with id matching the label (e.g., id="AF01")

Example placeholder structure:
<g id="AF01">
  <rect x="100" y="50" width="80" height="80" fill="#808080" stroke="black" stroke-width="2"/>
  <text x="140" y="90" text-anchor="middle" dominant-baseline="middle" fill="white" font-size="14">&lt;AF&gt;01</text>
</g>

Please output ONLY the SVG code, starting with <svg and ending with </svg>. Do not include any explanation or markdown formatting."""
        )
    else:
        core_prompt = (
            base_prompt
            + """
Please output ONLY the SVG code, starting with <svg and ending with </svg>. Do not include any explanation or markdown formatting."""
        )

    if interaction == "agent":
        io_hint = (
            "Read local files directly before answering:\n"
            f"- figure: {figure_path}\n"
            f"- samed: {samed_path}\n"
            f"- boxlib: {boxlib_path}\n"
        )
    else:
        io_hint = (
            "User will upload files to chat model before you answer:\n"
            "- figure.png\n"
            "- samed.png\n"
            "- boxlib.json\n"
        )

    prompt = (
        "[MANUAL_BRIDGE_STEP4]\n"
        "Use the following template-generation prompt (kept consistent with upstream AutoFigure logic):\n\n"
        f"{core_prompt}\n\n"
        "Bridge I/O rules:\n"
        f"{io_hint}\n"
        "Output contract:\n"
        "- Return ONLY raw SVG code starting with <svg and ending with </svg>.\n"
        "- Do not add markdown fences or explanation.\n"
    )
    out = _manual_bridge_prompt_path(job, "step4_prompt.txt")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(prompt, encoding="utf-8")
    return out


def _start_job_process(job: Job, cmd: list[str], env: dict) -> None:
    _append_log_meta(job.log_path, f"cmd={' '.join(cmd)}")
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        env=env,
        cwd=str(BASE_DIR),
    )
    job.process = process
    monitor_thread = threading.Thread(target=_monitor_job, args=(job,), daemon=True)
    monitor_thread.start()


def _build_autofigure_cmd(
    *,
    output_dir: Path,
    context: dict,
    start_from_step: int = 1,
    stop_after: Optional[int] = None,
    existing_figure_path: Optional[Path] = None,
    existing_template_svg_path: Optional[Path] = None,
) -> list[str]:
    run_mode = str(context.get("run_mode", "original"))
    interaction_mode = str(context.get("manual_bridge_interaction_mode", "chat_only"))
    provider = str(context.get("provider", "bianxie"))

    cmd = [
        PYTHON_EXECUTABLE,
        str(BASE_DIR / "autofigure2.py"),
        "--method_text",
        str(context.get("method_text", "")),
        "--output_dir",
        str(output_dir),
        "--provider",
        provider,
        "--run_mode",
        run_mode,
        "--manual_bridge_interaction_mode",
        interaction_mode,
        "--start_from_step",
        str(int(start_from_step)),
    ]

    api_key = (context.get("api_key") or "").strip()
    if not api_key and run_mode == "manual_bridge":
        api_key = "manual-bridge-dummy-key"
    if api_key:
        cmd += ["--api_key", api_key]

    for key, flag in (
        ("base_url", "--base_url"),
        ("image_model", "--image_model"),
        ("svg_model", "--svg_model"),
    ):
        val = context.get(key)
        if val:
            cmd += [flag, str(val)]

    sam_prompt = context.get("sam_prompt") or DEFAULT_SAM_PROMPT
    placeholder_mode = context.get("placeholder_mode") or DEFAULT_PLACEHOLDER_MODE
    merge_threshold = context.get("merge_threshold")
    if merge_threshold is None:
        merge_threshold = DEFAULT_MERGE_THRESHOLD

    cmd += ["--sam_prompt", str(sam_prompt)]
    cmd += ["--placeholder_mode", str(placeholder_mode)]
    cmd += ["--merge_threshold", str(merge_threshold)]

    if context.get("sam_backend"):
        cmd += ["--sam_backend", str(context["sam_backend"])]
    if context.get("sam_api_key"):
        cmd += ["--sam_api_key", str(context["sam_api_key"])]
    if context.get("sam_max_masks") is not None:
        cmd += ["--sam_max_masks", str(int(context["sam_max_masks"]))]

    optimize_iterations = context.get("optimize_iterations")
    if optimize_iterations is not None:
        cmd += ["--optimize_iterations", str(int(optimize_iterations))]

    reference_path = context.get("reference_image_path")
    if reference_path:
        cmd += ["--reference_image_path", str(reference_path)]

    if stop_after is not None:
        cmd += ["--stop_after", str(int(stop_after))]
    if existing_figure_path is not None:
        cmd += ["--existing_figure_path", str(existing_figure_path)]
    if existing_template_svg_path is not None:
        cmd += ["--existing_template_svg_path", str(existing_template_svg_path)]

    return cmd


@app.post("/api/run")
def run_job(req: RunRequest) -> JSONResponse:
    run_mode = (req.run_mode or "original").strip().lower()
    if run_mode not in {"original", "manual_bridge"}:
        raise HTTPException(status_code=400, detail=f"Invalid run_mode: {run_mode}")

    interaction_mode = (
        req.manual_bridge_interaction_mode or "chat_only"
    ).strip().lower()
    if interaction_mode not in {"chat_only", "agent"}:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid manual_bridge_interaction_mode: {interaction_mode}",
        )

    job_id = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:8]
    output_dir = OUTPUTS_DIR / job_id
    output_dir.mkdir(parents=True, exist_ok=True)

    reference_path = req.reference_image_path
    if reference_path:
        reference_path = (
            str((BASE_DIR / reference_path).resolve())
            if not Path(reference_path).is_absolute()
            else reference_path
        )

    optimize_iterations = req.optimize_iterations
    if run_mode == "manual_bridge" and optimize_iterations is None:
        optimize_iterations = 0
    if (
        run_mode == "manual_bridge"
        and int(optimize_iterations or 0) > 0
        and not (req.api_key or "").strip()
    ):
        raise HTTPException(
            status_code=400,
            detail="manual_bridge with optimize_iterations>0 requires a valid text API key",
        )

    context = {
        "method_text": req.method_text,
        "provider": req.provider,
        "run_mode": run_mode,
        "manual_bridge_interaction_mode": interaction_mode,
        "api_key": req.api_key,
        "base_url": req.base_url,
        "image_model": req.image_model,
        "svg_model": req.svg_model,
        "sam_prompt": req.sam_prompt or DEFAULT_SAM_PROMPT,
        "sam_backend": req.sam_backend,
        "sam_api_key": req.sam_api_key,
        "sam_max_masks": req.sam_max_masks,
        "placeholder_mode": req.placeholder_mode or DEFAULT_PLACEHOLDER_MODE,
        "merge_threshold": (
            req.merge_threshold
            if req.merge_threshold is not None
            else DEFAULT_MERGE_THRESHOLD
        ),
        "optimize_iterations": optimize_iterations,
        "reference_image_path": reference_path,
    }

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"

    log_path = output_dir / "run.log"
    log_path.write_text(
        f"[meta] python={PYTHON_EXECUTABLE}\n",
        encoding="utf-8",
    )

    job = Job(
        job_id=job_id,
        output_dir=output_dir,
        process=None,
        queue=queue.Queue(),
        log_path=log_path,
        run_mode=run_mode,
        bridge_stage="",
        bridge_context=context,
    )
    JOBS[job_id] = job

    if run_mode == "manual_bridge":
        job.bridge_stage = "awaiting_step1_figure"
        _save_manual_bridge_context(job)
        _save_manual_bridge_stage(job, note="waiting for step1 figure upload")
        step1_prompt = _write_manual_bridge_step1_prompt(job)
        _push_artifact_file(job, step1_prompt, "manual_prompt_step1")
        job.push(
            "status",
            _manual_bridge_status_payload(
                job, note="Upload step1 generated figure image to continue."
            ),
        )
    else:
        cmd = _build_autofigure_cmd(output_dir=output_dir, context=context)
        _start_job_process(job, cmd, env)

    return JSONResponse(
        {
            "job_id": job_id,
            "run_mode": run_mode,
            "manual_bridge_interaction_mode": interaction_mode,
        }
    )


@app.get("/api/manual_bridge/{job_id}/state")
def manual_bridge_state(job_id: str) -> JSONResponse:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.run_mode != "manual_bridge":
        raise HTTPException(status_code=400, detail="Job is not in manual_bridge mode")

    prompts: dict[str, Optional[str]] = {}
    prompt_paths: dict[str, Path] = {}
    for key, name in (("step1", "step1_prompt.txt"), ("step4", "step4_prompt.txt")):
        path = _manual_bridge_prompt_path(job, name)
        prompt_paths[key] = path
        prompts[key] = (
            f"/api/artifacts/{job.job_id}/{path.relative_to(job.output_dir).as_posix()}"
            if path.is_file()
            else None
        )

    files = {
        "figure": (job.output_dir / "figure.png").is_file(),
        "samed": (job.output_dir / "samed.png").is_file(),
        "boxlib": (job.output_dir / "boxlib.json").is_file(),
        "template_svg": (job.output_dir / "template.svg").is_file(),
        "optimized_template_svg": (job.output_dir / "optimized_template.svg").is_file(),
        "final_svg": (job.output_dir / "final.svg").is_file(),
    }

    artifacts: list[dict] = []
    known_files = [
        ("figure.png", "figure"),
        ("samed.png", "samed"),
        ("boxlib.json", "boxlib"),
        ("template.svg", "template_svg"),
        ("optimized_template.svg", "optimized_template_svg"),
        ("final.svg", "final_svg"),
        ("run.log", "log"),
    ]
    for rel, kind in known_files:
        path = job.output_dir / rel
        if not path.is_file():
            continue
        artifacts.append(
            _artifact_payload(
                job,
                path.relative_to(job.output_dir).as_posix(),
                kind,
            )
        )
    for key, kind in (
        ("step1", "manual_prompt_step1"),
        ("step4", "manual_prompt_step4"),
    ):
        path = prompt_paths[key]
        if path.is_file():
            artifacts.append(
                _artifact_payload(
                    job,
                    path.relative_to(job.output_dir).as_posix(),
                    kind,
                )
            )

    return JSONResponse(
        {
            "job_id": job.job_id,
            "run_mode": job.run_mode,
            "stage": job.bridge_stage,
            "done": bool(job.done),
            "process_running": bool(job.process and job.process.poll() is None),
            "prompts": prompts,
            "files": files,
            "artifacts": artifacts,
            "output_dir": str(job.output_dir),
        }
    )


@app.post("/api/manual_bridge/{job_id}/submit_step1")
async def manual_bridge_submit_step1(job_id: str, file: UploadFile = File(...)) -> JSONResponse:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.run_mode != "manual_bridge":
        raise HTTPException(status_code=400, detail="Job is not in manual_bridge mode")
    if job.bridge_stage != "awaiting_step1_figure":
        raise HTTPException(
            status_code=409, detail=f"Invalid stage for step1 upload: {job.bridge_stage}"
        )
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Step1 expects an image file")

    data = await file.read()
    if len(data) == 0:
        raise HTTPException(status_code=400, detail="Empty file")
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large")
    try:
        with Image.open(io.BytesIO(data)) as uploaded:
            uploaded.verify()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid image file for step1") from exc

    figure_path = job.output_dir / "figure.png"
    figure_path.write_bytes(data)
    _push_artifact_file(job, figure_path, "figure")

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"

    job.done = False
    job.bridge_stage = "running_step2_3"
    _save_manual_bridge_stage(job, note="running step2-3")
    job.push("status", {"state": "started", "stage": job.bridge_stage})

    cmd = _build_autofigure_cmd(
        output_dir=job.output_dir,
        context=job.bridge_context,
        start_from_step=2,
        stop_after=3,
        existing_figure_path=figure_path,
    )
    _start_job_process(job, cmd, env)

    return JSONResponse({"ok": True, "stage": job.bridge_stage})


@app.post("/api/manual_bridge/{job_id}/submit_step4")
async def manual_bridge_submit_step4(job_id: str, file: UploadFile = File(...)) -> JSONResponse:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.run_mode != "manual_bridge":
        raise HTTPException(status_code=400, detail="Job is not in manual_bridge mode")
    if job.bridge_stage != "awaiting_step4_template":
        raise HTTPException(
            status_code=409, detail=f"Invalid stage for step4 upload: {job.bridge_stage}"
        )
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")

    raw = await file.read()
    if len(raw) == 0:
        raise HTTPException(status_code=400, detail="Empty file")
    if len(raw) > 15 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large")

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="Step4 expects UTF-8 SVG text") from exc

    if "<svg" not in text or "</svg>" not in text:
        raise HTTPException(status_code=400, detail="Uploaded file does not look like SVG")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid SVG/XML syntax: {exc}") from exc
    root_tag = root.tag.lower()
    if not root_tag.endswith("svg"):
        raise HTTPException(status_code=400, detail="Uploaded XML root is not <svg>")

    template_path = job.output_dir / "template.svg"
    template_path.write_text(text, encoding="utf-8")
    _push_artifact_file(job, template_path, "template_svg")

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"

    job.done = False
    job.bridge_stage = "running_step4_5"
    _save_manual_bridge_stage(job, note="running step4-5")
    job.push("status", {"state": "started", "stage": job.bridge_stage})

    cmd = _build_autofigure_cmd(
        output_dir=job.output_dir,
        context=job.bridge_context,
        start_from_step=4,
        existing_template_svg_path=template_path,
    )
    _start_job_process(job, cmd, env)

    return JSONResponse({"ok": True, "stage": job.bridge_stage})


@app.post("/api/upload")
async def upload_reference(file: UploadFile = File(...)) -> JSONResponse:
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="File must be an image")

    ext = Path(file.filename).suffix.lower()
    if ext not in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}:
        ext = ".png"

    data = await file.read()
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large")

    name = f"{uuid.uuid4().hex}{ext}"
    out_path = UPLOADS_DIR / name
    out_path.write_bytes(data)

    rel_path = out_path.relative_to(BASE_DIR).as_posix()
    return JSONResponse(
        {"path": rel_path, "url": f"/api/uploads/{name}", "name": file.filename}
    )


@app.get("/api/events/{job_id}")
def stream_events(job_id: str) -> StreamingResponse:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    def event_stream():
        while True:
            try:
                item = job.queue.get(timeout=1.0)
            except queue.Empty:
                if job.done:
                    break
                continue
            if item.get("event") == "close":
                break
            yield _format_sse(item["event"], item["data"])

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.get("/api/artifacts/{job_id}/{path:path}")
def get_artifact(job_id: str, path: str) -> FileResponse:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    candidate = (job.output_dir / path).resolve()
    if not str(candidate).startswith(str(job.output_dir.resolve())):
        raise HTTPException(status_code=400, detail="Invalid path")
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(candidate)


@app.get("/api/uploads/{filename}")
def get_upload(filename: str) -> FileResponse:
    candidate = (UPLOADS_DIR / filename).resolve()
    if not str(candidate).startswith(str(UPLOADS_DIR.resolve())):
        raise HTTPException(status_code=400, detail="Invalid path")
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(candidate)


def _format_sse(event: str, data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=True)
    return f"event: {event}\ndata: {payload}\n\n"


def _monitor_job(job: Job) -> None:
    if job.process is None:
        return

    job.push("status", {"state": "started", "stage": job.bridge_stage or "running"})

    stdout_thread = threading.Thread(
        target=_pipe_output, args=(job, job.process.stdout, "stdout"), daemon=True
    )
    stderr_thread = threading.Thread(
        target=_pipe_output, args=(job, job.process.stderr, "stderr"), daemon=True
    )
    stdout_thread.start()
    stderr_thread.start()

    idle_cycles = 0
    while True:
        _scan_artifacts(job)

        if job.process.poll() is not None:
            idle_cycles += 1
        else:
            idle_cycles = 0

        if idle_cycles >= 4:
            break
        time.sleep(0.5)

    _scan_artifacts(job)
    exit_code = job.process.returncode
    _push_artifact_file(job, job.log_path, "log")
    job.process = None

    if job.run_mode == "manual_bridge":
        if exit_code != 0:
            job.bridge_stage = "failed"
            job.push("status", {"state": "finished", "code": exit_code})
            job.done = True
            _save_manual_bridge_stage(job, note=f"failed with code {exit_code}")
            job.push("close", {})
            return

        if job.bridge_stage == "running_step2_3":
            try:
                step4_prompt = _write_manual_bridge_step4_prompt(job)
            except Exception as exc:
                job.bridge_stage = "failed"
                job.push(
                    "status",
                    {"state": "finished", "code": 1, "error": f"step4 prompt generation failed: {exc}"},
                )
                job.done = True
                _save_manual_bridge_stage(job, note=f"step4 prompt generation failed: {exc}")
                job.push("close", {})
                return
            job.bridge_stage = "awaiting_step4_template"
            _save_manual_bridge_stage(job, note="waiting for step4 template upload")
            _push_artifact_file(job, step4_prompt, "manual_prompt_step4")
            job.push(
                "status",
                _manual_bridge_status_payload(
                    job, note="Upload step4 template.svg to continue."
                ),
            )
            return

        if job.bridge_stage == "running_step4_5":
            job.bridge_stage = "completed"
            job.push("status", {"state": "finished", "code": 0})
            job.done = True
            _save_manual_bridge_stage(job, note="manual bridge run complete")
            job.push("close", {})
            return

    job.push("status", {"state": "finished", "code": exit_code})
    job.done = True
    job.push("close", {})


def _pipe_output(job: Job, pipe, stream_name: str) -> None:
    if pipe is None:
        return
    for line in iter(pipe.readline, ""):
        text = line.rstrip()
        if text:
            job.write_log(stream_name, text)
            job.push("log", {"stream": stream_name, "line": text})
    pipe.close()


def _scan_artifacts(job: Job) -> None:
    output_dir = job.output_dir
    candidates = [
        output_dir / "figure.png",
        output_dir / "samed.png",
        output_dir / "boxlib.json",
        output_dir / "template.svg",
        output_dir / "optimized_template.svg",
        output_dir / "final.svg",
    ]

    icons_dir = output_dir / "icons"
    if icons_dir.is_dir():
        candidates.extend(icons_dir.glob("icon_*.png"))

    for path in candidates:
        if not path.is_file():
            continue
        rel_path = path.relative_to(output_dir).as_posix()
        if rel_path in job.seen:
            continue
        job.seen.add(rel_path)

        kind = _classify_artifact(rel_path)
        job.push(
            "artifact",
            {
                "kind": kind,
                "name": path.name,
                "path": rel_path,
                "url": f"/api/artifacts/{job.job_id}/{rel_path}",
            },
        )


def _classify_artifact(rel_path: str) -> str:
    if rel_path == "figure.png":
        return "figure"
    if rel_path == "samed.png":
        return "samed"
    if rel_path == "boxlib.json":
        return "boxlib"
    if rel_path.endswith("_nobg.png"):
        return "icon_nobg"
    if rel_path.startswith("icons/") and rel_path.endswith(".png"):
        return "icon_raw"
    if rel_path == "template.svg":
        return "template_svg"
    if rel_path == "optimized_template.svg":
        return "optimized_template_svg"
    if rel_path == "final.svg":
        return "final_svg"
    return "artifact"


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("0.0.0.0", port))
        except OSError:
            return True
    return False


def _pids_on_port(port: int) -> set[int]:
    pids: set[int] = set()

    if shutil.which("lsof"):
        result = subprocess.run(
            ["lsof", "-t", f"-i:{port}"],
            capture_output=True,
            text=True,
        )
        for line in result.stdout.splitlines():
            line = line.strip()
            if line.isdigit():
                pids.add(int(line))
        return pids

    if shutil.which("ss"):
        result = subprocess.run(
            ["ss", "-lptn", f"sport = :{port}"],
            capture_output=True,
            text=True,
        )
        for line in result.stdout.splitlines():
            if "pid=" in line:
                for part in line.split("pid=")[1:]:
                    pid_str = "".join(ch for ch in part if ch.isdigit())
                    if pid_str:
                        pids.add(int(pid_str))
        return pids

    if shutil.which("netstat"):
        result = subprocess.run(
            ["netstat", "-tlnp"],
            capture_output=True,
            text=True,
        )
        for line in result.stdout.splitlines():
            if f":{port} " not in line or "LISTEN" not in line:
                continue
            fields = line.split()
            if fields and "/" in fields[-1]:
                pid_part = fields[-1].split("/")[0]
                if pid_part.isdigit():
                    pids.add(int(pid_part))

    return pids


def _read_cmdline(pid: int) -> str:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as handle:
            data = handle.read()
        parts = [p for p in data.split(b"\x00") if p]
        return " ".join(part.decode(errors="ignore") for part in parts)
    except OSError:
        return ""


def _is_uvicorn_process(pid: int) -> bool:
    cmdline = _read_cmdline(pid)
    if not cmdline:
        return False
    if "uvicorn" not in cmdline:
        return False
    return "server:app" in cmdline or "server.py" in cmdline


def _terminate_pids(pids: set[int], timeout: float = 2.0) -> None:
    current_pid = os.getpid()
    for pid in sorted(pids):
        if pid <= 1 or pid == current_pid:
            continue
        if not _is_uvicorn_process(pid):
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            continue

    deadline = time.time() + timeout
    while time.time() < deadline:
        alive = False
        for pid in pids:
            if pid <= 1 or pid == current_pid:
                continue
            if not _is_uvicorn_process(pid):
                continue
            try:
                os.kill(pid, 0)
                alive = True
            except ProcessLookupError:
                continue
        if not alive:
            return
        time.sleep(0.1)

    for pid in sorted(pids):
        if pid <= 1 or pid == current_pid:
            continue
        if not _is_uvicorn_process(pid):
            continue
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            continue


def _ensure_port_free(port: int) -> None:
    if not _port_in_use(port):
        return
    pids = _pids_on_port(port)
    if not pids:
        return
    _terminate_pids(pids)


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="static")


if __name__ == "__main__":
    import uvicorn

    def find_available_port(start_port: int, max_attempts: int = 100) -> int:
        for port in range(start_port, start_port + max_attempts):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                try:
                    sock.bind(("0.0.0.0", port))
                    return port
                except OSError:
                    print(f"Port {port} is in use, trying next...")
                    continue
        raise IOError(f"No available ports found in range ({start_port} - {start_port + max_attempts})")

    initial_port = 8000
    
    try:
        actual_port = find_available_port(initial_port)
        
        print(f"--- Starting Server ---")
        print(f"Local access: http://127.0.0.1:{actual_port}")
        print(f"-----------------------")

        uvicorn.run(
            "server:app",
            host="0.0.0.0",
            port=actual_port,
            reload=False,
            access_log=False,
        )
    except Exception as e:
        print(f"Startup failed: {e}")
        sys.exit(1)
