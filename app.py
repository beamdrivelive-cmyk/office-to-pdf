import os
import shutil
import subprocess
import tempfile
from fastapi import FastAPI, File, HTTPException, UploadFile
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

MAX_FILE_SIZE_MB = 20
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024


def cleanup_dir(path: str):
    shutil.rmtree(path, ignore_errors=True)


@app.post("/convert")
async def convert_to_pdf(file: UploadFile = File(...)):
    temp_dir = tempfile.mkdtemp(prefix="office2pdf_")
    input_path = os.path.join(temp_dir, file.filename or "input_file")

    try:
        # 1. Faylni hajmini tekshirib, bo‘laklab yozish
        total_size = 0
        with open(input_path, "wb") as out_file:
            while True:
                chunk = await file.read(1024 * 1024)  # 1 MB bo‘laklar
                if not chunk:
                    break
                total_size += len(chunk)
                if total_size > MAX_FILE_SIZE_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Fayl hajmi {MAX_FILE_SIZE_MB} MB dan oshmasligi kerak.",
                    )
                out_file.write(chunk)

        # 2. LibreOffice orqali PDFga aylantirish
        subprocess.run(
            [
                "soffice",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                temp_dir,
                input_path,
            ],
            check=True,
            timeout=150,
        )

        base_name = os.path.splitext(os.path.basename(input_path))[0]
        pdf_path = os.path.join(temp_dir, f"{base_name}.pdf")

        if not os.path.exists(pdf_path):
            raise HTTPException(status_code=500, detail="PDF fayl hosil bo‘lmadi.")

        # 3. Javob foydalanuvchiga yuborib bo‘lingach, vaqtinchalik papkani tozalash
        return FileResponse(
            path=pdf_path,
            media_type="application/pdf",
            filename=f"{base_name}.pdf",
            background=BackgroundTask(cleanup_dir, temp_dir),
        )

    except HTTPException:
        cleanup_dir(temp_dir)
        raise
    except subprocess.TimeoutExpired:
        cleanup_dir(temp_dir)
        raise HTTPException(status_code=504, detail="Konvertatsiya vaqti tugadi.")
    except Exception as e:
        cleanup_dir(temp_dir)
        raise HTTPException(status_code=500, detail=f"Xatolik: {str(e)}")
