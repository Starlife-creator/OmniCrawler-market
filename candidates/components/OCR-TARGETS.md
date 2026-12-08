# OCR 候选的目标平台核对

下表针对 CPython 3.13，调用当前宿主的 `check_compatibility(recipe, platform=…, architecture=…, abi="cp313")`。数字是**能选中的离线构件数**，不是安装成功、模型可用、GPU 可用或 OCR 成功次数。本次没有运行 Windows、macOS 或 ARM 原生系统，也没有给这些平台签发新版本。

| 组件 | Linux x64 | Windows x64 | Linux ARM64 | Windows ARM64 | macOS x64 / ARM64 |
|---|---:|---:|---|---|---|
| docTR 候选 1.0.3 | 42 | 43 | 架构未声明 | 架构未声明 | 平台未声明 |
| EasyOCR 候选 1.0.3 | 26 | 26 | 架构未声明 | 架构未声明 | 平台未声明 |
| PaddleOCR 候选 1.0.1 | 76 | 76 | 架构未声明 | 架构未声明 | 平台未声明 |
| RapidOCR 候选 1.0.3 | 13 | 15 | 13 | 依赖缺失，拒绝 | 平台未声明 |
| Tesseract 中文数据正式 1.0.1 | 1 | 1 | 1 | 1 | 1 / 1 |

Linux/Windows x64 虽可选中 docTR、EasyOCR、PaddleOCR 的 Python 构件，但配方没有承诺在没有预置模型时离线识别。RapidOCR Windows ARM64 拒绝的具体依赖包含 numpy、onnxruntime、opencv-python 和 pillow 等，不能用源代码里的“Windows”字段宣称可用。Tesseract 条目只交付语言数据，不提供跨平台引擎。

文档工作台 doctor 和真实识别有不同证明范围。对于显式系统 Paddle，缺必需模型或 Python 依赖时，doctor 返回非零且不下载。对于显式 Tesseract，指定 TESSDATA_PREFIX 而所需语言文件缺失或为空时也返回非零；没有配置该目录时，不声称已检查语言文件。即使依赖与文件存在，`recognition_verified: false` 仍是预检的真实结论。发布前须在要宣称支持的具体 OS/架构和模型版本上，用合成图片核对最终文本。
