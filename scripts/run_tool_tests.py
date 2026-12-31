# -*- coding: utf-8 -*-
"""按工具跑离线测试，并断言「用例数与本地一致」。

为什么要有这个脚本：这些测试是自研的打印式断言（PASS / FAIL 行），
不是 pytest。少一条断言时进程仍然是 0 退出码——CI 会「绿着少跑」，
于是用例会悄悄消失。所以这里显式比对期望条数：少一条就红。

用法：
    python scripts/run_tool_tests.py --tool 表格助手 --expect 35
    python scripts/run_tool_tests.py --all
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (分类目录, 项目名, 期望 PASS 条数)
SUITES: list[tuple[str, str, int]] = [
    ("01-AI应用", "单据识别录入", 88),
    ("01-AI应用", "本地问答", 28),
    ("02-文档与表格", "表格助手", 35),
    ("02-文档与表格", "PDF工具箱", 37),
    ("02-文档与表格", "报表生成器", 40),
    ("03-文件管理", "重复文件清理", 40),
    ("03-文件管理", "备份工具", 40),
    ("04-求职工具", "简历匹配", 43),
]
TOTAL_EXPECT = sum(n for _, _, n in SUITES)

PASS_RE = re.compile(r"^\s+PASS\s", re.M)
FAIL_RE = re.compile(r"^\s+FAIL\s", re.M)


def find_tool(name: str) -> tuple[str, str, int]:
    for cat, proj, expect in SUITES:
        if proj == name:
            return cat, proj, expect
    raise SystemExit(f"未知工具：{name}（可选：{'、'.join(p for _, p, _ in SUITES)}）")


def run_one(cat: str, proj: str, expect: int) -> tuple[int, int, str]:
    work = ROOT / cat / proj
    test_file = work / "test_core.py"
    if not test_file.exists():
        print(f"[FAIL] {proj}: 找不到 {test_file}")
        return 0, 1, "测试文件不存在"
    # Windows 上控制台默认代码页不是 UTF-8，子进程打印中文会 UnicodeEncodeError 崩掉，
    # 导致一条断言都没跑到。这里强制子进程用 UTF-8 输出。
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    p = subprocess.run([sys.executable, "test_core.py"], cwd=work,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=900, env=env)
    out = (p.stdout or "") + (p.stderr or "")
    passed = len(PASS_RE.findall(out))
    failed = len(FAIL_RE.findall(out))

    if failed:
        print(f"[FAIL] {proj}: {failed} 条断言失败")
        for line in out.splitlines():
            if re.match(r"^\s+FAIL\s", line):
                print("   ", line.strip())
    if passed != expect:
        print(f"[FAIL] {proj}: 期望 {expect} 条断言，实际只跑了 {passed} 条"
              f"（少 {expect - passed} 条——多半是样例文件缺失导致断言被跳过）")
    if failed or passed != expect:
        print("---- 完整输出 ----")
        print(out[-3000:])
        return passed, failed, out
    print(f"[ OK ] {proj}: {passed}/{expect} 条断言全过")
    return passed, failed, out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tool", help="工具名，例如「表格助手」")
    ap.add_argument("--expect", type=int, help="期望的 PASS 条数（默认取登记表里的值）")
    ap.add_argument("--all", action="store_true", help="跑全部 8 个工具")
    a = ap.parse_args()

    if a.all or not a.tool:
        total_p = total_f = 0
        bad = []
        for cat, proj, expect in SUITES:
            p, f, _ = run_one(cat, proj, expect)
            total_p += p
            total_f += f
            if f or p != expect:
                bad.append(proj)
        print("─" * 60)
        print(f"合计：{total_p}/{TOTAL_EXPECT} 条断言，失败 {total_f} 条")
        if bad:
            print("有问题的工具：" + "、".join(bad))
            return 1
        print("全部通过 ✓")
        return 0

    cat, proj, expect = find_tool(a.tool)
    if a.expect is not None:
        expect = a.expect
    p, f, _ = run_one(cat, proj, expect)
    return 0 if (f == 0 and p == expect) else 1


if __name__ == "__main__":
    # 本机控制台默认代码页不是 UTF-8 时，直接 print 中文会崩；先切到 UTF-8 再干活
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
