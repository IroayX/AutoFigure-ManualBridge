# AutoFigure-ManualBridge（中文说明）

AutoFigure-ManualBridge 是基于 AutoFigure-Edit 的实用化改造版本，目标是让没有稳定生图 API 的用户也能完整使用流程。

它保留原有核心链路（分割、模板、图标替换、SVG 输出），并把需要生图能力的环节改为手动交接。

## 项目目标

适用人群：

- 只有聊天界面、无法直接调用生图 API 的用户；
- API 只支持文本、或生图线路不稳定的用户。

## 与上游项目的关系

本项目在上游 AutoFigure-Edit 基础上新增 `manual_bridge` 模式：

- 第 1 步生图改为手动；
- 第 4 步模板 SVG 生成改为手动；
- 其余步骤仍由项目执行；
- 网页端增加了分阶段状态与上传入口。

同时保留 `original` 模式，兼容原始流程。

## 两种运行模式

- `original`：官方一体化流程。
- `manual_bridge`：分阶段手动交接流程。

## Manual Bridge 阶段流程

状态机顺序：

1. `awaiting_step1_figure`
2. `running_step2_3`
3. `awaiting_step4_template`
4. `running_step4_5`
5. `completed`

操作步骤：

1. 在输入页选择 `manual_bridge`。
2. 进入画布页后复制 Step1 提示词。
3. 在你自己的聊天/Agent 模型里生成图片。
4. 回到网页上传图片（`Submit Step1 Image`）。
5. 系统自动执行 Step2/Step3，并给出 Step4 提示词。
6. 在你自己的聊天/Agent 模型里生成 `template.svg`。
7. 回到网页上传 SVG（`Submit Step4 SVG`）。
8. 系统自动执行后续步骤，产出 `final.svg`。

## 快速启动

```bash
pip install -r requirements.txt
python server.py
```

浏览器打开：

- `http://127.0.0.1:8000`

## 代理线路说明

OpenAI 兼容代理建议写成：

- `https://api.aicodemirror.com/api/gemini/v1`

项目也会对常见代理地址（如不带 `/v1`）自动归一化。

## 产物文件

常见输出包括：

- `figure.png`
- `samed.png`
- `boxlib.json`
- `icons/*.png`
- `template.svg`
- `optimized_template.svg`（启用优化时）
- `final.svg`

## 适配保证

本改造版保证：

- 手动阶段提示词与上游核心逻辑一致；
- 阶段状态在 UI 中可视化、可续跑；
- 上传内容有严格校验（图片合法性、SVG/XML 合法性）；
- `manual_bridge` 下若 `optimize_iterations > 0`，必须提供可用文本 API key。

## 致谢与来源

本项目基于以下开源项目改造：

- AutoFigure-Edit: https://github.com/ResearAI/AutoFigure-Edit
- AutoFigure: https://github.com/ResearAI/AutoFigure

感谢原作者团队提供完整开源基础。

## 许可证

遵循上游许可证条款（见 `LICENSE`）。
