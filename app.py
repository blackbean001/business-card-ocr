"""
Business Card OCR - Web Service
部署地址: http://192.168.200.51:8080
"""

import os
import uuid
import tempfile
import easyocr
from pathlib import Path
from flask import Flask, request, jsonify

from pipeline import process_business_card

app = Flask(__name__)

# ── 启动时预加载 EasyOCR，后续所有请求复用同一个 reader ──────────
print("[启动] 正在加载 EasyOCR 模型，请稍候...")
_ocr_reader = easyocr.Reader(['en'], gpu=False)
print("[启动] EasyOCR 模型加载完毕，服务就绪 ✓")

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'bmp', 'webp', 'tiff', 'tif'}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


# ── HTML 页面 ────────────────────────────────────────────────────
HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>名片识别 OCR</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: 'Segoe UI', sans-serif; background: #f0f2f5; min-height: 100vh;
           display: flex; align-items: center; justify-content: center; }
    .card { background: #fff; border-radius: 12px; box-shadow: 0 4px 24px rgba(0,0,0,.10);
            padding: 40px 48px; width: 580px; max-width: 95vw; }
    h1 { font-size: 22px; color: #1a1a2e; margin-bottom: 6px; }
    .sub { font-size: 13px; color: #888; margin-bottom: 28px; }
    .drop-zone {
      border: 2px dashed #b0b8c9; border-radius: 10px; padding: 40px 20px;
      text-align: center; transition: border-color .2s, background .2s;
      background: #fafbfc;
    }
    .drop-zone.drag-over { border-color: #4f8ef7; background: #f0f5ff; }
    .pick-label {
      display: inline-block; margin-top: 12px; padding: 8px 22px;
      background: #4f8ef7; color: #fff; border-radius: 6px;
      font-size: 14px; cursor: pointer; transition: background .2s;
      user-select: none;
    }
    .pick-label:hover { background: #2d6de0; }
    #fileInput { display: none; }
    .drop-icon { font-size: 40px; margin-bottom: 10px; }
    .drop-text { color: #555; font-size: 14px; }
    .drop-hint { color: #aaa; font-size: 12px; margin-top: 6px; }
    .preview-wrap { margin-top: 16px; text-align: center; display: none; }
    .preview-wrap img { max-height: 180px; max-width: 100%; border-radius: 8px;
                        border: 1px solid #e0e0e0; }
    .filename-tag { margin-top: 8px; font-size: 12px; color: #4f8ef7; }
    .btn { display: block; width: 100%; margin-top: 24px; padding: 13px;
           background: #4f8ef7; color: #fff; border: none; border-radius: 8px;
           font-size: 16px; cursor: pointer; transition: background .2s; }
    .btn:hover { background: #2d6de0; }
    .btn:disabled { background: #b0c4f7; cursor: not-allowed; }
    .spinner { display: none; text-align: center; margin-top: 20px;
               color: #4f8ef7; font-size: 14px; }
    .spinner::before {
      content: ''; display: inline-block; width: 18px; height: 18px;
      border: 3px solid #d0daf7; border-top-color: #4f8ef7; border-radius: 50%;
      animation: spin .8s linear infinite; vertical-align: middle; margin-right: 8px;
    }
    @keyframes spin { to { transform: rotate(360deg); } }
    .result-box { margin-top: 28px; display: none; }
    .result-box h2 { font-size: 15px; color: #333; margin-bottom: 10px; }
    pre { background: #f6f8fa; border: 1px solid #e0e4ea; border-radius: 8px;
          padding: 16px; font-size: 13px; color: #222; overflow-x: auto;
          white-space: pre-wrap; word-break: break-all; max-height: 400px; overflow-y: auto; }
    .error-box { margin-top: 20px; padding: 14px 16px; background: #fff0f0;
                 border: 1px solid #ffb3b3; border-radius: 8px; color: #cc2222;
                 font-size: 13px; display: none; }
  </style>
</head>
<body>
<div class="card">
  <h1>🪪 名片识别 OCR</h1>
  <p class="sub">上传名片图片，自动提取姓名、电话、邮箱、公司等信息</p>

  <div class="drop-zone" id="dropZone">
    <div class="drop-icon">📷</div>
    <div class="drop-text">拖拽图片到此处</div>
    <div class="drop-hint">支持 JPG / PNG / BMP / WEBP / TIFF</div>
    <label class="pick-label" for="fileInput">选择图片
      <input type="file" id="fileInput" accept="image/*">
    </label>
  </div>
  <div class="preview-wrap" id="previewWrap">
    <img id="previewImg" src="" alt="预览">
    <div class="filename-tag" id="filenameTag"></div>
  </div>

  <button class="btn" id="submitBtn" onclick="submitImage()" disabled>开始识别</button>
  <div class="spinner" id="spinner">正在识别，OCR 处理约需 10~30 秒，请耐心等待...</div>
  <div class="error-box" id="errorBox"></div>
  <div class="result-box" id="resultBox">
    <h2>📋 识别结果（JSON）</h2>
    <pre id="resultPre"></pre>
  </div>
</div>

<script>
  const dropZone  = document.getElementById('dropZone');
  const fileInput = document.getElementById('fileInput');
  const previewWrap = document.getElementById('previewWrap');
  const previewImg  = document.getElementById('previewImg');
  const filenameTag = document.getElementById('filenameTag');
  const submitBtn   = document.getElementById('submitBtn');

  fileInput.addEventListener('change', () => {
    if (fileInput.files[0]) showPreview(fileInput.files[0]);
  });
  dropZone.addEventListener('dragover', e => { e.preventDefault(); dropZone.classList.add('drag-over'); });
  dropZone.addEventListener('dragleave', () => dropZone.classList.remove('drag-over'));
  dropZone.addEventListener('drop', e => {
    e.preventDefault(); dropZone.classList.remove('drag-over');
    const f = e.dataTransfer.files[0];
    if (f) {
      const dt = new DataTransfer(); dt.items.add(f);
      fileInput.files = dt.files;
      showPreview(f);
    }
  });

  function showPreview(file) {
    const reader = new FileReader();
    reader.onload = e => { previewImg.src = e.target.result; };
    reader.readAsDataURL(file);
    previewWrap.style.display = 'block';
    filenameTag.textContent = file.name;
    submitBtn.disabled = false;
    document.getElementById('resultBox').style.display = 'none';
    document.getElementById('errorBox').style.display = 'none';
  }

  async function submitImage() {
    const file = fileInput.files[0];
    if (!file) return;
    submitBtn.disabled = true;
    document.getElementById('spinner').style.display = 'block';
    document.getElementById('resultBox').style.display = 'none';
    document.getElementById('errorBox').style.display = 'none';

    const formData = new FormData();
    formData.append('image', file);

    try {
      const resp = await fetch('/api/ocr', { method: 'POST', body: formData, signal: AbortSignal.timeout(120000) });
      const data = await resp.json();
      document.getElementById('spinner').style.display = 'none';
      if (resp.ok && data.result) {
        document.getElementById('resultPre').textContent = JSON.stringify(data.result, null, 2);
        document.getElementById('resultBox').style.display = 'block';
      } else {
        showError(data.error || '识别失败，请重试');
      }
    } catch (e) {
      document.getElementById('spinner').style.display = 'none';
      showError('网络错误：' + e.message);
    }
    submitBtn.disabled = false;
  }

  function showError(msg) {
    const box = document.getElementById('errorBox');
    box.textContent = '❌ ' + msg;
    box.style.display = 'block';
  }
</script>
</body>
</html>
"""


# ── 路由 ────────────────────────────────────────────────────────

@app.route('/', methods=['GET'])
def index():
    return HTML_PAGE


@app.route('/api/ocr', methods=['POST'])
def ocr_api():
    """
    POST /api/ocr
    Body : multipart/form-data  { image: <file> }
    Return: application/json
      成功: { "result": { ... } }
      失败: { "error": "..." }
    """
    if 'image' not in request.files:
        return jsonify({'error': '请上传图片文件（字段名 image）'}), 400

    file = request.files['image']
    if file.filename == '':
        return jsonify({'error': '未选择文件'}), 400

    if not allowed_file(file.filename):
        return jsonify({'error': f'不支持的文件格式，请上传 {", ".join(sorted(ALLOWED_EXTENSIONS))}'}), 400

    suffix = Path(file.filename).suffix or '.jpg'
    tmp_path = os.path.join(tempfile.gettempdir(), f'bcard_{uuid.uuid4().hex}{suffix}')
    try:
        file.save(tmp_path)
        # 传入预加载的 reader，避免每次重新初始化模型
        info, _ = process_business_card(tmp_path, reader=_ocr_reader)
        return jsonify({'result': info})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


if __name__ == '__main__':
    from gevent import monkey; monkey.patch_all()
    from gevent.pywsgi import WSGIServer
    port = int(os.environ.get('PORT', 8080))
    print(f"✅ 服务启动，监听端口 {port}")
    WSGIServer(('0.0.0.0', port), app).serve_forever()





