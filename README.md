# AutoFigure-ManualBridge

AutoFigure-ManualBridge is a practical adaptation of AutoFigure-Edit for users who cannot rely on image-generation APIs.  
It keeps the core AutoFigure pipeline (segmentation, placeholder template, icon replacement, SVG output) and converts image-generation steps into manual handoff points.

## Project Goal

This project is designed for:

- users who only have chat interfaces (no direct image API access), or
- users whose API key supports text generation but not stable image generation.

The goal is to preserve pipeline quality while allowing manual image generation at the right stages.

## What Is Different From Upstream

Compared with upstream AutoFigure-Edit, this project adds a complete `manual_bridge` mode:

- `Step 1` image generation is manual (you use your own chat/agent model).
- `Step 4` template SVG generation is manual (you use your own chat/agent model).
- Other steps remain in the pipeline and run in the project.
- The web UI now supports stage-aware manual upload and continuation.

`original` mode is still available and remains compatible with the original flow.

## Pipeline Modes

- `original`: official one-pass pipeline behavior.
- `manual_bridge`: staged workflow with manual handoff for image creation.

## Manual Bridge Workflow (Stage-by-Stage)

When `run_mode=manual_bridge`, the backend state machine is:

1. `awaiting_step1_figure`
2. `running_step2_3`
3. `awaiting_step4_template`
4. `running_step4_5`
5. `completed`

Practical flow:

1. Start a run in `manual_bridge`.
2. Copy the generated Step1 prompt from the canvas panel.
3. Generate one figure image in your own chat/agent tool.
4. Upload that image (`Submit Step1 Image`).
5. Pipeline runs Step2/3 and then provides Step4 prompt.
6. Generate SVG template in your own chat/agent tool.
7. Upload the SVG (`Submit Step4 SVG`).
8. Pipeline runs Step4/5 and outputs `final.svg`.

## Quick Start

```bash
# 1) Install dependencies
pip install -r requirements.txt

# 2) (Optional) install local SAM3 backend
# Follow upstream SAM3 install instructions if you use local SAM mode.

# 3) Start web app
python server.py
```

Then open:

- `http://127.0.0.1:8000`

## Web Usage (Recommended)

1. Paste your method text.
2. Select `Run Mode`:
   - `original`, or
   - `manual_bridge`.
3. Choose provider/API settings.
4. Click `Confirm -> Canvas`.
5. Follow stage prompts in the right-side manual panel (if manual mode).

## API / Proxy Notes

For OpenAI-compatible proxy endpoints:

- Recommended explicit format: `https://api.aicodemirror.com/api/gemini/v1`
- The project also auto-normalizes common proxy URLs (for example `.../api/gemini`) to `.../v1`.

## Output Artifacts

Typical run outputs include:

- `figure.png`
- `samed.png`
- `boxlib.json`
- `icons/*.png`
- `template.svg`
- `optimized_template.svg` (if optimization runs)
- `final.svg`

## Behavior Guarantees in This Adaptation

- Manual prompts are aligned with core upstream logic (not placeholder toy prompts).
- Manual stage transitions are explicit and resumable in the UI.
- Step upload validation is strict (image validity, SVG/XML validity).
- `manual_bridge` with `optimize_iterations > 0` requires a valid text API key.

## Limitations

- If your local environment lacks SVG rendering dependencies, visual comparison in optimization may use a fallback path.
- Image quality still depends on the external model you use for manual generation.

## Upstream Attribution

This project is based on and adapted from:

- AutoFigure-Edit: https://github.com/ResearAI/AutoFigure-Edit
- AutoFigure: https://github.com/ResearAI/AutoFigure

Thanks to the original authors for the foundational pipeline and open-source release.

## License

This repository follows the upstream license terms (see `LICENSE`).
