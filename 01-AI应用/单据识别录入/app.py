# -*- coding: utf-8 -*-
"""
单据识别录入 —— 网页版（本地服务）

启动：
    python app.py
    然后浏览器打开 http://127.0.0.1:8000

安全边界：
    · 只监听 127.0.0.1，同一局域网的其他机器访问不到
    · API Key 只在服务端读取，前端拿不到
    · 单文件 12MB、单次任务 200 张上限
    · 上传只接受图片扩展名，并真的用 PIL 解码一次（防伪装文件）
"""
import os
import time
import uuid
from datetime import datetime

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, Response

import core

app = FastAPI(docs_url=None, redoc_url=None, title='单据识别录入')

WEB = os.path.join(core.HERE, 'web')
MAX_SIZE = 12 * 1024 * 1024
MAX_FILES = 200
JOB_TTL = 2 * 3600
JOBS = {}


def gc():
    now = time.time()
    for k in [k for k, v in JOBS.items() if now - v['ts'] > JOB_TTL]:
        JOBS.pop(k, None)


def get_job(job_id: str) -> dict:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, '任务不存在或已过期，请刷新页面重新开始')
    job['ts'] = time.time()
    return job


@app.get('/', response_class=HTMLResponse)
def index():
    p = os.path.join(WEB, 'index.html')
    if not os.path.exists(p):
        return HTMLResponse('<h1>缺少 web/index.html</h1>', status_code=500)
    with open(p, encoding='utf-8') as fh:
        return HTMLResponse(fh.read())


@app.get('/api/health')
def health():
    return {'ok': True, 'model': core.MODEL, 'key': bool(os.environ.get('DEEPSEEK_API_KEY'))}


@app.post('/api/job')
def new_job():
    gc()
    jid = uuid.uuid4().hex[:12]
    JOBS[jid] = {'rows': [], 'seen': {}, 'ts': time.time()}
    return {'job_id': jid}


@app.post('/api/upload/{job_id}')
def upload(job_id: str, file: UploadFile = File(...), verify: int = 0):
    job = get_job(job_id)
    name = os.path.basename(file.filename or 'unnamed')
    if not name.lower().endswith(core.EXTS):
        raise HTTPException(400, f'不支持的格式：{name}（支持 png/jpg/webp/bmp/pdf）')
    if len(job['rows']) >= MAX_FILES:
        raise HTTPException(400, f'单次最多 {MAX_FILES} 页，请分批处理')

    data = file.file.read()
    if len(data) > MAX_SIZE:
        raise HTTPException(400, f'{name} 超过 12MB')

    # 拆页顺带完成格式校验：伪装的图片、损坏的 PDF 都在这里被拒
    notes = []
    try:
        pages = core.page_images(data, name, notes)
    except Exception as e:
        raise HTTPException(400, f'{name} 无法解析：{str(e)[:100]}')

    if len(pages) > MAX_FILES - len(job['rows']):
        raise HTTPException(400, f'{name} 共 {len(pages)} 页，超过剩余可处理数量')

    client = core.make_client()
    recs = []
    for suffix, blob, mime in pages:
        label = name + suffix                      # PDF 页会带 #p1 这样的后缀
        got = core.process_page(blob, mime, label, client, job['seen'],
                                verify=bool(verify))
        job['rows'].extend(got)
        recs.extend(got)

    # 整批一起核对（幂等）。放在返回前，这样前面已上传的行程单/发票也会被重新判定
    core.cross_check(job['rows'])
    return {'file': name, 'pages': recs, 'rows': job['rows'], 'notes': notes}


@app.get('/api/export/{job_id}')
def export(job_id: str):
    job = get_job(job_id)
    if not job['rows']:
        raise HTTPException(400, '还没有任何识别结果')
    blob = core.build_xlsx(job['rows'])
    fn = f'recognized_{datetime.now():%Y%m%d_%H%M}.xlsx'
    return Response(
        content=blob,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition': f'attachment; filename="{fn}"'},
    )


if __name__ == '__main__':
    import uvicorn
    if not os.environ.get('DEEPSEEK_API_KEY'):
        raise SystemExit('未设置 DEEPSEEK_API_KEY')
    print('单据识别录入 → http://127.0.0.1:8000   (Ctrl+C 停止)')
    uvicorn.run(app, host='127.0.0.1', port=8000, log_level='warning')
