import asyncio
import os
import re
import tempfile
from fastapi import FastAPI, File, Form, UploadFile, HTTPException
from fastapi.responses import HTMLResponse, Response
import nbformat
from nbconvert import HTMLExporter
from playwright.sync_api import sync_playwright

app = FastAPI(title="IPYNB to PDF Converter")

CUSTOM_PRINT_CSS = r"""
<style>
@media print {
    @page {
        size: A4;
        margin: 15mm 12mm 15mm 12mm;
    }
    body {
        background-color: #ffffff !important;
        margin: 0 !important;
        padding: 0 !important;
    }
    .jp-OutputArea-output,
    .output_subarea,
    .output_png,
    .output_svg,
    img,
    svg,
    table,
    pre,
    .jp-CodeCell .jp-Cell-inputWrapper {
        break-inside: avoid !important;
        page-break-inside: avoid !important;
    }
    img, svg {
        max-width: 100% !important;
        height: auto !important;
        display: block !important;
        margin: 8px auto !important;
    }
    h1, h2, h3, h4 {
        break-after: avoid !important;
        page-break-after: avoid !important;
    }
    .jp-OutputArea-output {
        max-height: none !important;
        overflow: visible !important;
    }
}
</style>
"""

HTML_UI = r"""
<!DOCTYPE html>
<html lang="vi">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Chuyển IPYNB sang PDF</title>
    <style>
        body {
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            background: #f4f6f8;
            display: flex;
            justify-content: center;
            align-items: center;
            height: 100vh;
            margin: 0;
        }
        .card {
            background: white;
            padding: 32px;
            border-radius: 12px;
            box-shadow: 0 4px 20px rgba(0,0,0,0.08);
            width: 100%;
            max-width: 440px;
            text-align: center;
        }
        h2 { margin-top: 0; color: #1a1a1a; }
        p { color: #555; font-size: 14px; margin-bottom: 24px; }
        .file-box {
            border: 2px dashed #cbd5e1;
            padding: 24px;
            border-radius: 8px;
            margin-bottom: 20px;
            background: #f8fafc;
        }
        input[type="file"] { width: 100%; }
        .options {
            text-align: left;
            font-size: 14px;
            margin-bottom: 20px;
            color: #333;
        }
        button {
            background: #2563eb;
            color: white;
            border: none;
            padding: 12px 24px;
            border-radius: 8px;
            font-size: 15px;
            font-weight: 600;
            cursor: pointer;
            width: 100%;
        }
        button:hover { background: #1d4ed8; }
        button:disabled { background: #94a3b8; cursor: not-allowed; }
        #status { margin-top: 16px; font-size: 14px; color: #2563eb; }
    </style>
</head>
<body>
    <div class="card">
        <h2>IPYNB → HTML → PDF</h2>
        <p>Tải file .ipynb từ Google Colab lên để xuất PDF chuẩn khổ A4, không bị cắt hay đè biểu đồ.</p>
        <form id="uploadForm">
            <div class="file-box">
                <input type="file" id="fileInput" name="file" accept=".ipynb" required>
            </div>
            <div class="options">
                <label>
                    <input type="checkbox" id="hideCode" name="hide_code"> Ẩn code (chỉ giữ lại Markdown và kết quả/biểu đồ)
                </label>
            </div>
            <button type="submit" id="submitBtn">Chuyển đổi & Tải PDF</button>
        </form>
        <div id="status"></div>
    </div>

    <script>
        const form = document.getElementById('uploadForm');
        const statusDiv = document.getElementById('status');
        const submitBtn = document.getElementById('submitBtn');

        form.addEventListener('submit', async (e) => {
            e.preventDefault();
            const fileInput = document.getElementById('fileInput');
            if (!fileInput.files.length) return;

            const formData = new FormData();
            formData.append('file', fileInput.files[0]);
            formData.append('hide_code', document.getElementById('hideCode').checked);

            submitBtn.disabled = true;
            statusDiv.style.color = '#2563eb';
            statusDiv.textContent = 'Đang chuyển sang HTML và render PDF... (mất khoảng 3-8 giây)';

            try {
                const response = await fetch('/convert', {
                    method: 'POST',
                    body: formData
                });

                if (!response.ok) {
                    const err = await response.json();
                    throw new Error(err.detail || 'Có lỗi xảy ra khi chuyển đổi');
                }

                const blob = await response.blob();
                const url = window.URL.createObjectURL(blob);
                const a = document.createElement('a');
                const origName = fileInput.files[0].name.replace(/\.ipynb$/i, '');
                a.href = url;
                a.download = `${origName}.pdf`;
                document.body.appendChild(a);
                a.click();
                a.remove();
                window.URL.revokeObjectURL(url);
                statusDiv.style.color = '#16a34a';
                statusDiv.textContent = 'Hoàn tất! File PDF đã được tải xuống.';
            } catch (error) {
                statusDiv.style.color = '#dc2626';
                statusDiv.textContent = 'Lỗi: ' + error.message;
            } finally {
                submitBtn.disabled = false;
            }
        });
    </script>
</body>
</html>
"""


def render_pdf_sync(html_path: str) -> bytes:
    with sync_playwright() as p:
        browser = p.chromium.launch(
            args=["--no-sandbox", "--disable-dev-shm-usage"]
        )
        page = browser.new_page()
        page.goto(f"file://{html_path}", wait_until="networkidle")
        page.wait_for_timeout(1000)
        pdf_data = page.pdf(
            format="A4",
            print_background=True,
            margin={"top": "15mm", "bottom": "15mm", "left": "12mm", "right": "12mm"}
        )
        browser.close()
        return pdf_data


@app.get("/", response_class=HTMLResponse)
async def home():
    return HTML_UI


@app.post("/convert")
async def convert_ipynb_to_pdf(
    file: UploadFile = File(...),
    hide_code: bool = Form(False)
):
    if not file.filename.endswith(".ipynb"):
        raise HTTPException(status_code=400, detail="Vui lòng chọn file có đuôi .ipynb")

    try:
        raw_bytes = await file.read()
        notebook_content = raw_bytes.decode("utf-8")
        nb = nbformat.reads(notebook_content, as_version=4)

        html_exporter = HTMLExporter(template_name="lab")
        if hide_code:
            html_exporter.exclude_input = True

        body, _ = html_exporter.from_notebook_node(nb)

        if "</head>" in body:
            body = body.replace("</head>", f"{CUSTOM_PRINT_CSS}</head>", 1)
        else:
            body = CUSTOM_PRINT_CSS + body

        with tempfile.NamedTemporaryFile(delete=False, suffix=".html", mode="w", encoding="utf-8") as tmp_html:
            tmp_html.write(body)
            tmp_html_path = tmp_html.name

        try:
            pdf_bytes = await asyncio.to_thread(render_pdf_sync, tmp_html_path)
        finally:
            if os.path.exists(tmp_html_path):
                os.remove(tmp_html_path)

        safe_filename = re.sub(r'[^a-zA-Z0-9_\-\.]', '_', file.filename.replace(".ipynb", ".pdf"))
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{safe_filename}"'}
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))