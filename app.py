import shutil, subprocess, uuid
from pathlib import Path
from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

UPLOAD_DIR = Path("temp_uploads")
UPLOAD_DIR.mkdir(exist_ok=True)
ALLOWED_EXT = {".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt"}

def cleanup(*paths: Path):
    for p in paths:
        if p.exists():
            try: p.unlink()
            except Exception: pass

@app.post("/convert")
async def convert_to_pdf(file: UploadFile = File(...)):
    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(status_code=400, detail="Faqat Word, Excel va PowerPoint fayllar qo‘llab-quvvatlanadi.")

    job_id = str(uuid.uuid4())
    in_path = UPLOAD_DIR / f"{job_id}{ext}"
    out_path = UPLOAD_DIR / f"{job_id}.pdf"

    with in_path.open("wb") as buf:
        shutil.copyfileobj(file.file, buf)

    try:
        res = subprocess.run(
            ["libreoffice", "--headless", "--convert-to", "pdf", "--outdir", str(UPLOAD_DIR), str(in_path)],
            capture_output=True, text=True, timeout=120
        )
        if res.returncode != 0 or not out_path.exists():
            cleanup(in_path, out_path)
            raise HTTPException(status_code=500, detail=f"Konvertatsiya xatosi: {res.stderr}")

        return FileResponse(
            path=out_path,
            filename=f"{Path(file.filename).stem}.pdf",
            media_type="application/pdf",
            background=BackgroundTask(cleanup, in_path, out_path),
        )
    except subprocess.TimeoutExpired:
        cleanup(in_path, out_path)
        raise HTTPException(status_code=504, detail="Fayl juda katta yoki vaqt tugadi.")
