from __future__ import annotations
import sys
import uuid

import fitz  # PyMuPDF
import httpx
import uvicorn
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

sys.path.insert(0, "/app")
from shared.models import StartTestRequest, TestStatus, TestStatusResponse
from workflow import run_test, resume_test, tests, _load_checkpoint

app = FastAPI(title="Orchestrator", version="1.0.0")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)

BROWSER_SVC = "http://browser-engine:8000"
REPORT_SVC = "http://report-service:8003"


def _extract_pdf_text(data: bytes) -> str:
    try:
        doc = fitz.open(stream=data, filetype="pdf")
        text = "\n".join(page.get_text() for page in doc)
        doc.close()
        return text
    except Exception:
        return ""


@app.post("/start-test")
async def start_test(
    background_tasks: BackgroundTasks,
    target_url: str = Form(...),
    username: str = Form(""),
    password: str = Form(""),
    system_description: str = Form(...),
    mock_data: str = Form(""),
    documents: list[UploadFile] = File(default=[]),
):
    doc_parts: list[str] = []
    for upload in documents:
        raw = await upload.read()
        if upload.filename and upload.filename.lower().endswith(".pdf"):
            text = _extract_pdf_text(raw)
        else:
            text = raw.decode("utf-8", errors="ignore")
        if text.strip():
            doc_parts.append(f"--- {upload.filename} ---\n{text.strip()}")

    document_context = "\n\n".join(doc_parts)[:15000] if doc_parts else None

    req = StartTestRequest(
        target_url=target_url,
        username=username,
        password=password,
        system_description=system_description,
        mock_data=mock_data or None,
        document_context=document_context,
    )

    test_id = str(uuid.uuid4())
    tests[test_id] = {
        "test_id": test_id,
        "status": TestStatus.pending,
        "progress_log": [
            f"Test initialised for {req.target_url}"
            + (f" | {len(doc_parts)} document(s) loaded" if doc_parts else "")
        ],
        "report": None,
        "browser_task_id": None,
        "report_req": None,
    }
    background_tasks.add_task(run_test, test_id, req)
    return {"test_id": test_id}


@app.get("/status/{test_id}", response_model=TestStatusResponse)
async def get_status(test_id: str):
    if test_id not in tests:
        raise HTTPException(status_code=404, detail="Test not found")
    t = tests[test_id]
    return TestStatusResponse(
        test_id=test_id,
        status=t["status"],
        current_round=1,
        total_rounds=3,
        progress_log=t["progress_log"],
        report=t.get("report"),
    )


@app.post("/resume-test/{test_id}")
async def resume_test_endpoint(test_id: str, background_tasks: BackgroundTasks):
    ckpt = _load_checkpoint(test_id)
    if not ckpt:
        raise HTTPException(status_code=404, detail="No checkpoint found — cannot resume this test")

    # Re-register in memory if the service restarted and lost it
    if test_id not in tests:
        from shared.models import TestStatus
        tests[test_id] = {
            "test_id": test_id,
            "status": TestStatus.running,
            "progress_log": [f"Resuming test {test_id[:8]}..."],
            "report": None,
            "browser_task_id": ckpt["state"].get("browser_task_id"),
            "report_req": None,
        }

    background_tasks.add_task(resume_test, test_id)
    return {"test_id": test_id, "resumed_from": ckpt["point"]}


@app.get("/checkpoint/{test_id}")
async def get_checkpoint(test_id: str):
    ckpt = _load_checkpoint(test_id)
    if not ckpt:
        raise HTTPException(status_code=404, detail="No checkpoint found")
    return {"point": ckpt["point"], "round": ckpt["state"].get("current_round", 1)}


@app.get("/screenshot/{test_id}")
async def get_screenshot(test_id: str):
    if test_id not in tests:
        raise HTTPException(status_code=404, detail="Test not found")
    browser_task_id = tests[test_id].get("browser_task_id")
    if not browser_task_id:
        raise HTTPException(status_code=404, detail="No browser session yet")
    async with httpx.AsyncClient(timeout=5) as c:
        resp = await c.get(f"{BROWSER_SVC}/api/v1/task/{browser_task_id}/screenshot")
        if resp.status_code != 200:
            raise HTTPException(status_code=404, detail="Screenshot not available")
    return StreamingResponse(iter([resp.content]), media_type="image/png")


@app.post("/download-pdf/{test_id}")
async def download_pdf(test_id: str):
    if test_id not in tests:
        raise HTTPException(status_code=404, detail="Test not found")
    t = tests[test_id]
    if t["status"] != TestStatus.completed:
        raise HTTPException(status_code=400, detail="Test not complete")
    report_req = t.get("report_req")
    if not report_req:
        raise HTTPException(status_code=400, detail="Report data not available")
    async with httpx.AsyncClient(timeout=90) as c:
        resp = await c.post(f"{REPORT_SVC}/generate-pdf", json=report_req)
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"PDF generation failed: {resp.text[:200]}")
    return StreamingResponse(
        iter([resp.content]),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="report-{test_id[:8]}.pdf"'},
    )


@app.get("/health")
async def health():
    return {"status": "ok", "service": "orchestrator"}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8004)
