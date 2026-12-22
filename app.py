from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import time
from collections import defaultdict, deque
from fastapi import Form, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

app = FastAPI()

from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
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


import subprocess
import tempfile
from fastapi import File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

GS_PROFILES = {
    75: ("/ebook", 150),
    55: ("/ebook", 115),
    35: ("/screen", 90),
}

@app.post("/compress-pdf")
async def compress_pdf_endpoint(
    request: Request,
    file: UploadFile = File(...),
):
    client_ip = request.client.host if request.client else "unknown"
    check_rate_limit(client_ip)

    filename = Path(file.filename or "document.pdf").name
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=415, detail="Faqat .pdf fayl yuborilishi mumkin.")

    content = await file.read()
    if not content or len(content) > MAX_FILE_SIZE_BYTES:
        raise HTTPException(status_code=400, detail="Fayl bo‘sh yoki 20 MB limitdan katta.")

    tmp_dir_str = tempfile.mkdtemp(prefix="gs_pdf_")
    tmp_path = Path(tmp_dir_str)
    in_pdf = tmp_path / "input.pdf"
    out_pdf = tmp_path / "compressed.pdf"
    in_pdf.write_bytes(content)

    cmd = [
        "gs",
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.4",
        "-dPDFSETTINGS=/ebook",
        "-dNOPAUSE",
        "-dQUIET",
        "-dBATCH",
        f"-sOutputFile={out_pdf}",
        str(in_pdf),
    ]

    try:
        subprocess.run(cmd, check=True, timeout=90)
    except FileNotFoundError:
        cleanup_dir(tmp_dir_str)
        raise HTTPException(status_code=500, detail="Serverda Ghostscript (gs) topilmadi.")
    except subprocess.TimeoutExpired:
        cleanup_dir(tmp_dir_str)
        raise HTTPException(status_code=504, detail="PDF siqish vaqti tugadi.")
    except subprocess.CalledProcessError:
        cleanup_dir(tmp_dir_str)
        raise HTTPException(status_code=422, detail="PDF faylni siqib bo‘lmadi (parolli yoki buzilgan bo‘lishi mumkin).")

    if not out_pdf.exists():
        cleanup_dir(tmp_dir_str)
        raise HTTPException(status_code=500, detail="Siqilgan PDF yaratilmadi.")

    final_bytes = out_pdf.read_bytes()
    result_file = tmp_path / f"{Path(filename).stem}_siqilgan.pdf"
    result_file.write_bytes(final_bytes if len(final_bytes) < len(content) else content)

    cleanup_task = BackgroundTask(cleanup_dir, tmp_dir_str)
    return FileResponse(
        path=str(result_file),
        media_type="application/pdf",
        filename=result_file.name,
        background=cleanup_task,
    )


@app.post("/compress")
def compress_pdf(request: Request, file: UploadFile = File(...), quality: str = Form("0.55")):
    check_rate_limit(request.client.host if request.client else "unknown")
    data = file.file.read(MAX_FILE_SIZE_BYTES + 1)
    if len(data) > MAX_FILE_SIZE_BYTES:
        raise HTTPException(413, "Fayl hajmi 20 MB dan oshmasligi kerak.")
    if not data.startswith(b"%PDF"):
        raise HTTPException(415, "Faqat PDF fayl yuklang.")
    preset = {"0.75": "/printer", "0.55": "/ebook", "0.35": "/screen"}.get(quality, "/ebook")
    temp_dir = tempfile.mkdtemp(prefix="gs_")
    src = os.path.join(temp_dir, "input.pdf")
    out = os.path.join(temp_dir, "output.pdf")
    try:
        with open(src, "wb") as f:
            f.write(data)
        subprocess.run(["gs", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dQUIET",
                        "-sDEVICE=pdfwrite", f"-dPDFSETTINGS={preset}",
                        f"-sOutputFile={out}", src], check=True, timeout=150)
        best = out if os.path.getsize(out) < len(data) else src
        return FileResponse(best, media_type="application/pdf",
                            background=BackgroundTask(cleanup_dir, temp_dir))
    except Exception:
        cleanup_dir(temp_dir)
        raise HTTPException(500, "PDF siqilmadi (parolli yoki buzuq bo‘lishi mumkin).")
