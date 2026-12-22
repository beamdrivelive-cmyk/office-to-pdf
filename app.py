import os
import shutil
import subprocess
import tempfile
import time
from collections import defaultdict, deque
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["POST", "OPTIONS"],
    allow_headers=["*"],
)

ALLOWED_EXTENSIONS = {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx"}
MAX_FILE_SIZE_MB = 20
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024
RATE_LIMIT_PER_MIN = 25

_ip_hits: dict[str, deque[float]] = defaultdict(deque)


def check_rate_limit(client_ip: str):
    now = time.monotonic()
    q = _ip_hits[client_ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE_LIMIT_PER_MIN:
        raise HTTPException(
            status_code=429,
            detail="So‘rovlar soni vaqtinchalik cheklovdan oshdi. Birozdan keyin urinib ko‘ring.",
        )
    q.append(now)


def cleanup_dir(path: str):
    shutil.rmtree(path, ignore_errors=True)


@app.post("/convert")
def convert_to_pdf(request: Request, file: UploadFile = File(...)):
    client_ip = request.client.host if request.client else "unknown"
    check_rate_limit(client_ip)

    raw_name = file.filename or ""
    if ".." in raw_name.replace("\\", "/").split("/"):
        raise HTTPException(status_code=400, detail="Noto‘g‘ri fayl nomi.")

    safe_name = os.path.basename(raw_name.replace("\\", "/"))
    stem, ext = os.path.splitext(safe_name)
    ext_lower = ext.lower()
    download_stem = stem.strip() or "hujjat"

    if ext_lower not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail="Bu fayl turi qo‘llanmaydi. Faqat Word, Excel va PowerPoint fayllarni yuklang.",
        )

    temp_dir = tempfile.mkdtemp(prefix="office2pdf_")
    profile_dir = os.path.join(temp_dir, "profile")
    os.makedirs(profile_dir, exist_ok=True)
    input_path = os.path.join(temp_dir, f"input{ext_lower}")
    expected_pdf = os.path.join(temp_dir, "input.pdf")

    try:
        total_size = 0
        with open(input_path, "wb") as out_file:
            while True:
                chunk = file.file.read(1024 * 1024)
                if not chunk:
                    break
                total_size += len(chunk)
                if total_size > MAX_FILE_SIZE_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Fayl hajmi {MAX_FILE_SIZE_MB} MB dan oshmasligi kerak.",
                    )
                out_file.write(chunk)

        subprocess.run(
            [
                "soffice",
                f"-env:UserInstallation=file://{profile_dir}",
                "--headless",
                "--norestore",
                "--convert-to",
                "pdf",
                "--outdir",
                temp_dir,
                input_path,
            ],
            check=True,
            timeout=150,
        )

        if not os.path.exists(expected_pdf):
            raise HTTPException(status_code=500, detail="PDF fayl hosil bo‘lmadi.")

        return FileResponse(
            path=expected_pdf,
            media_type="application/pdf",
            filename=f"{download_stem}.pdf",
            background=BackgroundTask(cleanup_dir, temp_dir),
        )

    except HTTPException:
        cleanup_dir(temp_dir)
        raise
    except subprocess.TimeoutExpired:
        cleanup_dir(temp_dir)
        raise HTTPException(status_code=504, detail="Konvertatsiya vaqti tugadi.")
    except Exception as exc:
        cleanup_dir(temp_dir)
        raise HTTPException(status_code=500, detail=f"Konvertatsiya xatoligi: {str(exc)}")
