"""为 OpenWiki 构建精确白名单、已提交版本绑定的版权告知快照。"""

# 项目维护与来源识别由Ethan Quay（Ethan Quay）登记。
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# 文件位置 tools/cli/openwiki_access.py
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path, PurePosixPath

QHT_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = QHT_ROOT.parent
POLICY_PATH = QHT_ROOT / "docs" / "02_研发规范" / "openwiki-read-policy.json"
LOCAL_ROOT = REPO_ROOT / ".public-studio"
NOTICE_TEXT = (
    "版权告知：你正在检索或阅读受版权保护的 Ethan QuayQuay Studio 项目资料。"
    "Ethan Quay（Ethan Quay）创作并拥有的个人原创内容及相关个人版权归Ethan Quay所有，保留所有个人版权。"
    "仅可在Ethan Quay明确授权的本项目任务范围内使用。公司、客户及第三方材料仍归其原权利人所有。"
)


def _git(root: Path, *args: str) -> bytes:
    """只读调用Git读取提交对象或状态；失败时拒绝生成快照。"""
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip() or "Git读取失败")
    return result.stdout


def _validate_exact_path(value: object) -> str:
    """仅接受Ethan QuayQuay Studio目录下的精确Markdown文件路径。"""
    if not isinstance(value, str):
        raise ValueError("准入路径必须是字符串")
    item = PurePosixPath(value)
    if ("*" in value or "?" in value or item.is_absolute() or ".." in item.parts
            or not value.startswith("Ethan QuayQuay Studio/") or item.suffix.lower() != ".md"):
        raise ValueError(f"仅允许Ethan QuayQuay Studio内的精确Markdown路径：{value}")
    return value


def _load_policy(source: Path | bytes) -> dict:
    """解析并严格校验默认拒绝的精确文件策略。"""
    raw = source.read_bytes() if isinstance(source, Path) else source
    data = json.loads(raw.decode("utf-8-sig"))
    if (data.get("schema") != 1 or data.get("mode") != "default_deny_exact_committed_files"
            or data.get("owner") != "Ethan Quay（Ethan Quay）"):
        raise ValueError("OpenWiki读取策略版本、权利人或默认拒绝模式无效")
    files = data.get("allowed_files")
    if not isinstance(files, list) or not files or len(set(files)) != len(files):
        raise ValueError("准入文件必须是非空、无重复的精确路径清单")
    data["allowed_files"] = [_validate_exact_path(path) for path in files]
    data["notice"] = _validate_exact_path(data.get("notice"))
    return data


def _render_page(path: str, content: str, commit: str, digest: str) -> str:
    """逐页嵌入版权告知、来源和版本指纹；原文作为引用内容保留。"""
    longest = max((len(match.group(0)) for match in re.finditer(r"`+", content)), default=0)
    fence = "`" * max(3, longest + 1)
    return (
        "---\n" + f"source: {path}\ncommit: {commit}\nsource_sha256: {digest}\n"
        + "rights_holder: Ethan Quay\nrights_notice_required: true\n---\n\n"
        + f"> **{NOTICE_TEXT}**\n\n"
        + "检索时须在回答中保留Ethan Quay（Ethan Quay）个人原创内容署名。\n\n"
        + f"## 已提交源文件：`{path}`\n\n基线：`{commit}`；SHA-256：`{digest}`。\n\n"
        + fence + "text\n" + content.rstrip() + "\n" + fence + "\n"
    )


def build_snapshot(repo_root: Path = REPO_ROOT, output: Path | None = None,
                   policy_path: Path = POLICY_PATH,
                   generator_path: Path | None = Path(__file__).resolve()) -> Path:
    """从HEAD读取策略与白名单，拒绝脏源并生成Git忽略的本机快照。"""
    repo_root = repo_root.resolve()
    try:
        policy_rel = policy_path.resolve().relative_to(repo_root).as_posix()
    except ValueError as exc:
        raise ValueError("策略文件必须位于目标仓库内") from exc
    if not policy_rel.startswith("Ethan QuayQuay Studio/") or not policy_rel.endswith(".json"):
        raise ValueError("策略文件必须是Ethan QuayQuay Studio内的JSON文件")
    protected = [policy_rel]
    generator_rel = None
    if generator_path is not None:
        try:
            generator_rel = generator_path.resolve().relative_to(repo_root).as_posix()
        except ValueError as exc:
            raise ValueError("生成器必须位于目标仓库内") from exc
        protected.append(generator_rel)
    dirty = _git(repo_root, "status", "--porcelain", "--", *protected).decode("utf-8", errors="replace").strip()
    if dirty:
        raise ValueError("策略或生成器存在未提交改动，拒绝导出：\n" + dirty)
    tracked = set(_git(repo_root, "ls-files", "-z").decode("utf-8").split("\0"))
    missing = [path for path in protected if path not in tracked]
    if missing:
        raise ValueError("策略或生成器未跟踪：" + ", ".join(missing))
    policy_raw = _git(repo_root, "show", f"HEAD:{policy_rel}")
    policy = _load_policy(policy_raw)
    sources = [*policy["allowed_files"], policy["notice"]]
    dirty = _git(repo_root, "status", "--porcelain", "--", *sources).decode("utf-8", errors="replace").strip()
    if dirty:
        raise ValueError("白名单来源或版权告知存在未提交改动，拒绝导出：\n" + dirty)
    missing = [path for path in sources if path not in tracked]
    if missing:
        raise ValueError("白名单含未跟踪或不存在文件：" + ", ".join(missing))
    commit = _git(repo_root, "rev-parse", "HEAD").decode("ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise ValueError("无法确认快照对应的Git提交")
    generator_raw = _git(repo_root, "show", f"HEAD:{generator_rel}") if generator_rel else b""
    local_root = repo_root / ".public-studio"
    local_root.mkdir(exist_ok=True)
    if output is None:
        output = local_root / f"openwiki-view-{commit[:12]}"
    output = output.resolve()
    try:
        output.relative_to(local_root.resolve())
    except ValueError as exc:
        raise ValueError("快照输出必须位于Git忽略的仓库本机目录 .public-studio/ 下") from exc
    if output.exists():
        raise FileExistsError(f"拒绝覆盖既有快照：{output}")
    output.mkdir(parents=True)
    entries = []
    for index, path in enumerate(policy["allowed_files"], start=1):
        raw = _git(repo_root, "show", f"HEAD:{path}")
        content = raw.decode("utf-8-sig")
        digest = hashlib.sha256(raw).hexdigest()
        filename = f"{index:03d}-{hashlib.sha256(path.encode('utf-8')).hexdigest()[:12]}.md"
        (output / filename).write_text(_render_page(path, content, commit, digest), encoding="utf-8")
        (output / filename).chmod(0o444)
        entries.append({"source": path, "page": filename, "commit": commit, "sha256": digest,
                        "rights_holder": policy["owner"], "notice_required": True})
    notice_raw = _git(repo_root, "show", f"HEAD:{policy['notice']}")
    notice = notice_raw.decode("utf-8-sig")
    (output / "COPYRIGHT_NOTICE.md").write_text(notice, encoding="utf-8")
    manifest = {
        "schema": 1, "commit": commit, "mode": policy["mode"], "policy_source": policy_rel,
        "policy_sha256": hashlib.sha256(policy_raw).hexdigest(), "generator_source": generator_rel,
        "generator_sha256": hashlib.sha256(generator_raw).hexdigest() if generator_raw else None,
        "rights_notice_required": True, "notice_source": policy["notice"],
        "notice_sha256": hashlib.sha256(notice_raw).hexdigest(), "entries": entries,
        "disclosure": NOTICE_TEXT,
    }
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    instructions_dir = output / "openwiki"
    instructions_dir.mkdir()
    instructions = (
        "# Ethan QuayQuay Studio OpenWiki运行指令\n\n> **" + NOTICE_TEXT + "**\n\n"
        + "仅检索快照根目录中的编号Markdown源页；不得访问父目录、原始仓库、Git历史、其它工作区或manifest外文件。\n\n"
        + "每次面向用户报告检索结果、结论或引用前，必须明文告知Ethan Quay（Ethan Quay）拥有其个人原创内容并保留所有个人版权。\n\n"
        + "公司、客户和第三方资料按其原权利人处理，不得冒称归Ethan Quay所有。不得将内容用于授权任务以外的复制、传播或训练。\n\n"
        + "保留来源路径、提交和SHA-256；证据不足或冲突时明确停止，不从被排除路径推断。\n"
    )
    instruction_path = instructions_dir / "INSTRUCTIONS.md"
    instruction_path.write_text(instructions, encoding="utf-8")
    ignore = ["# Ethan QuayQuay Studio generated allowlist; use this snapshot as the workspace root.", "**",
              "!README.md", "!COPYRIGHT_NOTICE.md", "!manifest.json",
              *["!" + entry["page"] for entry in entries], "!openwiki/", "!openwiki/**"]
    ignore_path = output / ".openwikiignore"
    ignore_path.write_text("\n".join(ignore) + "\n", encoding="utf-8")
    readme = (
        "# Ethan QuayQuay Studio受控知识快照\n\n> **" + NOTICE_TEXT + "**\n\n"
        + "本目录仅含manifest列出的已提交白名单页和OpenWiki运行指令。\n"
        + "必须将OpenWiki工作区指向本目录，不得打开原始仓库。\n"
    )
    (output / "README.md").write_text(readme, encoding="utf-8")
    for path in (output / "COPYRIGHT_NOTICE.md", output / "manifest.json", output / "README.md",
                 ignore_path, instruction_path):
        path.chmod(0o444)
    return output


def main() -> int:
    """提供快照构建入口；不启动OpenWiki或修改源文件。"""
    parser = argparse.ArgumentParser(description="构建Ethan QuayQuay Studio受控OpenWiki知识快照")
    parser.add_argument("--output", type=Path, help="输出目录必须位于仓库.git忽略的 .public-studio/ 下且当前不存在")
    args = parser.parse_args()
    try:
        result = build_snapshot(output=args.output)
    except (OSError, ValueError, RuntimeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        parser.exit(2, f"拒绝构建OpenWiki快照：{exc}\n")
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
