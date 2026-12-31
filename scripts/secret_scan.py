# -*- coding: utf-8 -*-
"""密钥与隐私扫描（零第三方依赖，供 CI 与发布前使用）。

比 pa51 那版多做的三件事：
  1. 身份证用「校验位算法」判定，而不是纯正则——统一社会信用代码也是 18 位，
     用正则会误报；用校验位只抓真身份证（真身份证的校验位一定对）。
  2. 手机号有白名单机制：合成测试号码（13500001111 之类）必须显式登记并写明原因，
     否则每次 CI 都要靠人肉判断是不是误报。
  3. 增加了「本地真实数据目录不得被跟踪」「单个文件不得超过 1MB」两条仓库卫生规则。

检查项：
  1. 被 git 跟踪的文件里不能出现真实 API Key / Token / 私钥
  2. 不能出现通过校验位的中国 18 位身份证号
  3. 不能出现真实手机号（白名单除外）
  4. 不能出现带 Windows 用户名的绝对路径（`C:\\Users\\<某人>\\...`）
  5. 真实票据样本 / 第三方照片 / 运行产物目录不得被 git 跟踪
  6. 被跟踪文件不得大于 1MB（防止把大图片和 PDF 塞进仓库）

用法：python scripts/secret_scan.py
退出码：发现问题为 1，否则为 0。
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SELF = Path(__file__).resolve()
ALLOWLIST_FILE = ROOT / ".scan_allowlist.txt"

# 明显的占位符 / 示例值，不算命中
PLACEHOLDERS = {
    "ollama", "none", "null", "true", "false", "your_api_key", "changeme",
    "example", "dummy", "placeholder", "xxxxx", "todo", "replace_me",
}

TEXT_SUFFIX = {".py", ".md", ".txt", ".json", ".jsonl", ".yml", ".yaml",
                ".toml", ".cfg", ".ini", ".example", ".ps1", ".sh", ".ipynb",
                ".csv", ".gitignore", ".env", ".bat"}

# 本地真实数据 / 第三方素材 / 运行产物：这些目录只存在于本地工作区，不进仓库
BANNED_TRACKED_DIRS = {
    "真实样本", "_thirdparty_demo", "samples_pdf", "已处理", "输出",
    "_测试产物", "_selfcheck", "缓存", "索引", "logs",
}
MAX_TRACKED_BYTES = 1024 * 1024

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OpenAI / DeepSeek 风格密钥", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("AWS access key id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}")),
    ("Slack token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}")),
    ("私钥块", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("带用户名的 Windows 绝对路径",
     re.compile(r"[A-Za-z]:\\Users\\(?!\.{3})[^\\\s\"']+")),
]

ID_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")

# 形如 KEY / TOKEN / PASSWORD = <长字面量> 的赋值。
ASSIGN_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?key|secret[_-]?key|auth[_-]?token|"
    r"password|passwd|credential)\b\s*[=:]\s*[\"']?([A-Za-z0-9_\-]{12,})"
)

ID_WEIGHTS = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
ID_CHECK_CHARS = "10X98765432"


def id_checksum_ok(text: str) -> bool:
    """18 位身份证的校验位必须对——统一社会信用代码用同一套权重会算错，正好被排除。"""
    try:
        total = sum(int(text[i]) * ID_WEIGHTS[i] for i in range(17))
    except ValueError:
        return False
    return ID_CHECK_CHARS[total % 11] == text[17].upper()


def load_allowlist() -> dict[str, str]:
    """读白名单：每行 `值 | 原因`。没有登记的合成值一律当命中处理。"""
    allow: dict[str, str] = {}
    if not ALLOWLIST_FILE.exists():
        return allow
    for line in ALLOWLIST_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        value, _, reason = line.partition("|")
        value = value.strip()
        if value:
            allow[value] = reason.strip() or "未写明原因"
    return allow


def tracked_files() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60,
        )
        if out.returncode == 0 and out.stdout.strip():
            return [ROOT / line for line in out.stdout.splitlines() if line.strip()]
    except (OSError, subprocess.SubprocessError):
        pass
    files = []
    for p in ROOT.rglob("*"):
        if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts:
            files.append(p)
    return files


def is_texty(path: Path) -> bool:
    if path.name in (".gitignore", ".env"):
        return True
    if path.suffix.lower() in TEXT_SUFFIX:
        return True
    return path.suffix == ""


# 规则自检样本：(文本, 是否应当命中, 说明)
SELF_TEST_CASES: list[tuple[str, bool, str]] = [
    ('API_KEY = "sk-abcdefghijklmnopqrstuvwxyz012345"', True, "OpenAI/DeepSeek 风格密钥"),
    ("GITHUB_TOKEN=ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", True, "GitHub token"),
    ("AKIAIOSFODNN7EXAMPLE", True, "AWS access key id"),
    ("AIzaSyA1234567890abcdefghijklmnopqrstuvw", True, "Google API key"),
    ("-----BEGIN RSA PRIVATE KEY-----", True, "私钥块"),
    ("身份证 11010519491231002X", True, "真实身份证（校验位正确）"),
    ("统一社会信用代码 91330100397957666X", False, "18 位企业代码不该当成身份证"),
    ("phone 15660977702", True, "手机号"),
    ('path = r"C:\\Users\\someone\\AppData"', True, "带用户名的 Windows 绝对路径"),
    ("api_key = os.environ.get(", False, "代码表达式不该误报"),
    ("C:\\Users\\...  是文档里写的示例", False, "文档示例不该误报"),
    ("PA51_LLM_API_KEY=ollama", False, "占位值不该误报"),
    ("your_api_key_here", False, "your_ 前缀不该误报"),
]


def run_self_test() -> tuple[bool, list[str]]:
    problems: list[str] = []
    for text, should_hit, label in SELF_TEST_CASES:
        hits = [lbl for lbl, pat in PATTERNS if pat.search(text)]
        if any(id_checksum_ok(m.group(0)) for m in ID_RE.finditer(text)):
            hits.append("中国 18 位身份证号")
        if PHONE_RE.search(text):
            hits.append("手机号")
        if ASSIGN_RE.search(text):
            hits.append("硬编码赋值")
        got = bool(hits)
        if got != should_hit:
            problems.append(f"自检失败：{label}（期望命中={should_hit}，实际={got}）")
    return (not problems), problems


def main() -> int:
    print("== 密钥与隐私扫描（ai-toolkit） ==")

    ok, problems = run_self_test()
    if not ok:
        for p in problems:
            print(f"[FAIL] {p}")
        print(f"\n扫描完成：FAIL={len(problems)}（规则自检未通过，扫描结果不可信）")
        return 1
    print(f"[ OK ] 规则自检通过（{len(SELF_TEST_CASES)} 组样本，既不漏报也不误报）")

    allow = load_allowlist()
    if allow:
        print(f"[ OK ] 白名单登记 {len(allow)} 条合成值（每条都必须写明为什么是假的）")

    files = tracked_files()
    print(f"跟踪文件：{len(files)} 个")

    findings: list[str] = []
    scanned = 0

    for path in files:
        try:
            rel = path.relative_to(ROOT)
        except ValueError:
            continue

        # 真实数据目录不得被跟踪
        bad_dir = [d for d in rel.parts[:-1] if d in BANNED_TRACKED_DIRS]
        if bad_dir:
            findings.append(f"[FAIL] {rel}: 属于本地真实数据目录 {'/'.join(bad_dir)}，不应进仓库")
            continue

        # 大文件不得进仓库
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > MAX_TRACKED_BYTES:
            findings.append(f"[FAIL] {rel}: {size / 1024:.0f}KB 超过 1MB 上限")
            continue

        if rel.suffix.lower() in (".sqlite", ".db", ".wav"):
            findings.append(f"[FAIL] {rel}: {rel.suffix} 含本地运行数据，不应被 git 跟踪")
            continue
        if rel.name == ".env":
            findings.append(f"[FAIL] {rel}: .env 不应被 git 跟踪")
            continue

        if path.resolve() == SELF:
            continue
        if not path.exists() or not path.is_file() or not is_texty(path):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        scanned += 1

        for label, pat in PATTERNS:
            for m in pat.finditer(text):
                line_no = text.count("\n", 0, m.start()) + 1
                findings.append(f"[FAIL] {rel}:{line_no}: {label} —— {m.group(0)[:60]}")

        for m in ID_RE.finditer(text):
            if id_checksum_ok(m.group(0)):
                line_no = text.count("\n", 0, m.start()) + 1
                findings.append(f"[FAIL] {rel}:{line_no}: 身份证号 —— {m.group(0)[:20]}")

        for m in PHONE_RE.finditer(text):
            value = m.group(0)
            if value in allow:
                continue
            line_no = text.count("\n", 0, m.start()) + 1
            findings.append(f"[FAIL] {rel}:{line_no}: 手机号 —— {value}")

        for m in ASSIGN_RE.finditer(text):
            value = m.group(2).strip()
            if value.lower() in PLACEHOLDERS:
                continue
            if value.startswith(("<", "{", "$", "%")) or "${" in value:
                continue
            if "example" in value.lower() or "your_" in value.lower():
                continue
            if value in allow:
                continue
            line_no = text.count("\n", 0, m.start()) + 1
            findings.append(
                f"[FAIL] {rel}:{line_no}: 疑似硬编码密钥（{m.group(1)}）—— {value[:40]}"
            )

    print(f"文本文件实际扫描：{scanned} 个")
    if findings:
        print()
        for f in findings:
            print(f)
        print(f"\n扫描完成：FAIL={len(findings)}")
        return 1

    print("[ OK ] 未发现硬编码密钥、身份证号、手机号或带用户名的绝对路径")
    print("[ OK ] 真实样本 / 第三方素材 / 运行产物目录均未被跟踪")
    print("[ OK ] 无超过 1MB 的被跟踪文件")
    print("\n扫描完成：FAIL=0")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
    sys.exit(main())
