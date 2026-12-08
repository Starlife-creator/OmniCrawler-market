"""Fixed, offline QA adapter; run only in the signed component's isolated interpreter.

This is a library pixel test, not the workbench's native .ocp adapter.
"""
import json
import sys

engine, site, image = sys.argv[1:]
sys.path.insert(0, site)

try:
    if engine == "ocr-rapidocr":
        from rapidocr_onnxruntime import RapidOCR
        rows, _ = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)(image)
        words = [r[1] for r in rows or []]
    elif engine == "ocr-easyocr":
        from easyocr import Reader
        words = Reader(["en"], gpu=False, download_enabled=False, verbose=False).readtext(image, detail=0)
    elif engine == "ocr-doctr":
        from doctr.io import DocumentFile
        from doctr.models import ocr_predictor
        result = ocr_predictor(pretrained=True)(DocumentFile.from_images(image))
        words = [w.value for p in result.pages for b in p.blocks for line in b.lines for w in line.words]
    elif engine == "ocr-paddle":
        from paddleocr import PaddleOCR
        model = PaddleOCR(device="cpu", use_doc_orientation_classify=False,
                          use_doc_unwarping=False, use_textline_orientation=False)
        words = [w for page in model.predict(image) for w in page.get("rec_texts", [])]
    else:
        raise ValueError("not an audited OCR adapter")
    report = {"text": "".join("".join(words).upper().split())}
except Exception as error:
    report = {"error": type(error).__name__ + ": " + str(error)[:450]}

print("PIXEL_RESULT " + json.dumps(report, ensure_ascii=False), flush=True)
