# -*- coding: utf-8 -*-
"""
单据自动流水线（无人值守）

把发票/PDF 丢进「收件箱」，这个脚本会：
    1. 自动发现新文件（等文件写完再动，避免读到半个文件）
    2. 自动拆页 + 识别 + 校验
    3. 把结果累积进「输出/汇总.xlsx」（每次都重建，永远是最新的全量）
    4. 原件移到「已处理」，不会重复处理

用法：
    python watch.py                  # 一直盯着，Ctrl+C 停止
    python watch.py --once           # 只扫一遍就退出（适合定时任务）
    python watch.py --verify         # 开启二次校验（每页 2 次调用）
    python watch.py --interval 3     # 轮询间隔秒数，默认 5

为什么用"等文件写完"而不是监听事件：
    网盘同步、U 盘拷贝、微信保存都是分块写入的。文件刚出现时读会得到损坏内容。
    用 mtime 静置判断最稳，成本几乎为零。
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime

import core

HERE = core.HERE
INBOX = os.path.join(HERE, '收件箱')
ARCHIVE = os.path.join(HERE, '已处理')
OUTDIR = os.path.join(HERE, '输出')
LEDGER = os.path.join(OUTDIR, '全部记录.json')
XLSX = os.path.join(OUTDIR, '汇总.xlsx')
LOG = os.path.join(OUTDIR, '运行日志.txt')


LOG_MAX = 2 * 1024 * 1024        # 运行日志超过 2MB 就裁剪
LOG_KEEP = 1500                  # 裁剪后保留最后 1500 行（守护模式可长期跑）


def _trim_log():
    """日志只增不减会拖慢启动、也越来越难翻，超限时保留最近的尾部。"""
    try:
        if os.path.getsize(LOG) <= LOG_MAX:
            return
        with open(LOG, encoding='utf-8', errors='replace') as fh:
            tail = fh.readlines()[-LOG_KEEP:]
        tmp = LOG + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            fh.writelines(tail)
        os.replace(tmp, LOG)
    except Exception:
        pass


def log(msg):
    line = f'[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}'
    print(line, flush=True)
    try:
        os.makedirs(OUTDIR, exist_ok=True)
        with open(LOG, 'a', encoding='utf-8') as fh:
            fh.write(line + '\n')
        _trim_log()
    except Exception:
        pass


def ensure_dirs():
    for d in (INBOX, ARCHIVE, OUTDIR):
        os.makedirs(d, exist_ok=True)


def load_ledger():
    if os.path.exists(LEDGER):
        try:
            with open(LEDGER, encoding='utf-8') as fh:
                return json.load(fh)
        except Exception as e:
            log(f'记录文件损坏，已忽略并重建：{e}')
    return []


def save_ledger(rows):
    tmp = LEDGER + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, LEDGER)


def rebuild_xlsx(rows):
    with open(XLSX, 'wb') as fh:
        fh.write(core.build_xlsx(rows))


def seen_from(rows):
    """历史票号，用来跨批次判重（同一张票第二次丢进来也会被抓到）"""
    seen = {}
    for r in rows:
        no = str(r.get('invoice_no') or '').strip()
        if no and no.lower() != 'null':
            seen.setdefault(no, r.get('_file') or '-')
    return seen


def pick_inputs(settle):
    out = []
    now = time.time()
    try:
        names = sorted(os.listdir(INBOX))
    except FileNotFoundError:
        return out
    for fn in names:
        p = os.path.join(INBOX, fn)
        if not os.path.isfile(p) or not fn.lower().endswith(core.EXTS):
            continue
        try:
            if now - os.path.getmtime(p) < settle:
                continue          # 可能还在写入，下一轮再看
        except OSError:
            continue
        out.append(p)
    return out


def archive_file(path):
    base = os.path.basename(path)
    dst = os.path.join(ARCHIVE, base)
    if os.path.exists(dst):
        stem, ext = os.path.splitext(base)
        stamp = f'{datetime.now():%Y%m%d_%H%M%S}'
        dst = os.path.join(ARCHIVE, f'{stem}_{stamp}{ext}')
        # 同一秒再撞名时不能直接 move：Windows 上会落到复制覆盖分支，把已归档的原件冲掉
        n = 2
        while os.path.exists(dst):
            dst = os.path.join(ARCHIVE, f'{stem}_{stamp}_{n}{ext}')
            n += 1
    try:
        shutil.move(path, dst)
        return dst
    except Exception as e:
        log(f'归档失败（文件留在收件箱）：{base} → {e}')
        return None


def process(path, client, ledger, seen, verify):
    """处理一个文件，返回新增的行（可能多行，PDF 每页一行）"""
    name = os.path.basename(path)
    data = open(path, 'rb').read()
    sha = hashlib.sha256(data).hexdigest()[:20]

    if any(r.get('_sha') == sha for r in ledger):
        log(f'跳过（已处理过）：{name}')
        archive_file(path)
        return []

    try:
        pages = core.page_images(data, name)
    except Exception as e:
        log(f'无法解析：{name} → {str(e)[:100]}')
        row = {'_file': name, '_issues': [f'无法解析：{str(e)[:100]}'],
               '_sha': sha, '_at': datetime.now().isoformat(timespec='seconds')}
        archive_file(path)
        return [row]

    if len(pages) > 1:
        log(f'{name}：拆成 {len(pages)} 页')

    rows = []
    for suffix, blob, mime in pages:
        label = name + suffix
        recs = core.process_page(blob, mime, label, client, seen, verify=verify)
        if len(recs) > 1:
            log(f'  {label}：自动切成 {len(recs)} 张票')
        for rec in recs:
            rec['_sha'] = sha
            rec['_at'] = datetime.now().isoformat(timespec='seconds')
            rows.append(rec)
            state = '通过' if not rec['_issues'] else '需复核：' + '；'.join(rec['_issues'])
            log(f"  {rec['_file']} → {state}")

    archive_file(path)
    return rows


def run_once(client, verify, settle):
    ledger = load_ledger()
    seen = seen_from(ledger)
    paths = pick_inputs(settle)
    if not paths:
        return 0

    log(f'发现 {len(paths)} 个新文件')
    added = []
    for p in paths:
        try:
            added.extend(process(p, client, ledger, seen, verify))
        except Exception as e:
            log(f'处理异常，已跳过：{os.path.basename(p)} → {type(e).__name__}: {e}')

    if added:
        ledger.extend(added)
        core.cross_check(ledger)          # 跨批次核对：昨天传行程单、今天传发票也能对上
        save_ledger(ledger)
        rebuild_xlsx(ledger)
        bad = sum(1 for r in added if r.get('_issues'))
        cross = core.cross_bad_count(ledger)
        log(f'本批 {len(added)} 行，其中需复核 {bad} 行；汇总已更新 → {XLSX}')
        if cross:
            log(f'⚠ 行程单与发票金额不符：{cross} 行，详见汇总页')
    else:
        log('本批没有可入库的结果')
    return len(added)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--once', action='store_true', help='只扫一遍就退出')
    ap.add_argument('--verify', action='store_true', help='二次校验（调用翻倍）')
    ap.add_argument('--interval', type=float, default=5.0, help='轮询间隔秒，默认 5')
    ap.add_argument('--settle', type=float, default=3.0, help='文件静置多少秒算写完，默认 3')
    args = ap.parse_args()

    ensure_dirs()
    client = core.make_client()
    log(f'自动流水线启动｜收件箱={INBOX}｜{"单次模式" if args.once else f"每 {args.interval:g}s 轮询"}'
        f'{"｜二次校验" if args.verify else ""}')

    if args.once:
        n = run_once(client, args.verify, args.settle)
        log(f'单次模式结束，新增 {n} 行')
        return

    try:
        while True:
            try:
                run_once(client, args.verify, args.settle)
            except Exception as e:
                log(f'本轮出错，继续下一轮：{type(e).__name__}: {e}')
            time.sleep(max(0.5, args.interval))
    except KeyboardInterrupt:
        log('收到停止信号，退出')


if __name__ == '__main__':
    main()
