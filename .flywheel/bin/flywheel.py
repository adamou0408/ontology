#!/usr/bin/env python3
"""fly：開發飛輪的安裝、卸載、檢查與狀態工具。只用 Python 標準函式庫。

使用者可以自己執行，也可以用說的請 agent 代為執行。

用法：python3 .flywheel/bin/flywheel.py <指令>
  install [--profile bare|core|full] [--target auto|claude|generic] [--dry-run] [--no-hooks] [--no-perms]
  uninstall [--purge --yes] [--force] [--dry-run]
  bootstrap <專案目錄> [--force]  從這份 kit 複製到另一個專案（已存在則升級 kit 與工具，保留狀態；
                  kit 被改過時停下並列出，--force 才覆蓋）
  sync            依目前設定重新投影（改過 kit 或 local skill 之後執行）
  doctor          檢查安裝是否完整
  status          一頁現況
  next            依目前狀態建議下一步
  board           產生 .flywheel/state/BOARD.md（圖表）
  check [--fast]  執行 project.json 設定的檢查指令
  gen | run <名稱>  執行 project.json 的 commands.<名稱>
  gc              把已完成的任務單移到 archive
  hook session-start | hook post-edit   （由 hook 呼叫）
"""
import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

BEGIN = "<!-- flywheel:begin（由 fly 管理，請勿手改；移除請執行 fly uninstall） -->"
END = "<!-- flywheel:end -->"
BLOCK_RE = re.compile(r"\n*<!-- flywheel:begin.*?<!-- flywheel:end -->\n?", re.S)
CORE = ["resume", "handoff", "brief", "inbox-triage", "oq", "adopt", "onboard"]
STATE_FILES = ["STATE.md", "INBOX.md", "OQ.md", "DECISIONS.md", "RETRO.md", "LEDGER.md", "KNOWHOW.md",
               "tasks/_TEMPLATE.md", "hypotheses/_TEMPLATE.md", "ONBOARDING.md"]
PERMS = {
    "allow": ["Bash(python3 .flywheel/bin/flywheel.py *)", "Bash(python .flywheel/bin/flywheel.py *)",
              "Bash(git status *)", "Bash(git status)", "Bash(git diff *)", "Bash(git diff)",
              "Bash(git log *)", "Bash(git branch *)", "Bash(git add *)", "Bash(git commit *)",
              "Bash(git switch *)", "Bash(git worktree *)"],
    "ask": ["Edit(/.flywheel/project.json)", "Bash(git push *)"],
    "deny": ["Read(./.env)", "Read(./.env.*)", "Bash(git push --force *)", "Bash(git reset --hard *)"],
}


def find_root() -> Path:
    here = Path(__file__).resolve()
    return here.parents[2]


ROOT = find_root()
FW = ROOT / ".flywheel"
KIT = FW / "kit"
STATE = FW / "state"
MANIFEST = FW / "manifest.json"
BACKUP = FW / "backup"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8") if p.exists() else ""


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def project() -> dict:
    return load_json(FW / "project.json", {})


def version() -> str:
    return read(KIT / "VERSION").strip() or "0"


def say(msg: str = ""):
    print(msg)


# ---------------------------------------------------------------- install


class Plan:
    """收集要做的事；dry-run 時只列出，不寫入。"""

    def __init__(self, dry: bool, man: dict):
        self.dry, self.man, self.notes = dry, man, []

    def note(self, kind: str, msg: str):
        self.notes.append(f"  [{kind}] {msg}")

    def backup(self, rel: str):
        src = ROOT / rel
        dst = BACKUP / rel
        if self.dry or dst.exists() or not src.exists():
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    def write_owned(self, rel: str, data: bytes):
        """寫入完全由 fly 擁有的檔案。已存在且不是我們的就跳過。"""
        dst = ROOT / rel
        owned = rel in self.man["files"]
        if dst.exists() and not owned:
            self.note("衝突", f"{rel} 已存在且不是 fly 建立的，跳過")
            return
        if dst.exists() and dst.read_bytes() == data:
            self.man["files"][rel] = sha(data)
            return
        self.note("更新" if owned else "新增", rel)
        if not self.dry:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        self.man["files"][rel] = sha(data)

    def write_shared(self, rel: str, new_text: str):
        """修改和專案共用的檔案（AGENTS.md、CLAUDE.md、settings.json）。先備份原檔。"""
        dst = ROOT / rel
        rec = self.man["shared"].get(rel)
        existed = dst.exists()
        cur = dst.read_bytes() if existed else b""
        if rec is None:
            rec = {"created": not existed, "restore_ok": True, "sha": ""}
            self.backup(rel)
        elif rec["sha"] and sha(cur) != rec["sha"]:
            rec["restore_ok"] = False  # 安裝之後使用者改過，卸載時改用精準移除
        data = new_text.encode("utf-8")
        if cur != data:
            backed = existed and not rec["created"] and (self.dry or (BACKUP / rel).exists())
            self.note("建立" if not existed else "修改", f"{rel}（原檔已備份到 .flywheel/backup/）" if backed else rel)
            if not self.dry:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(data)
        rec["sha"] = sha(data)
        self.man["shared"][rel] = rec


def inject_block(text: str, block: str) -> str:
    wrapped = f"{BEGIN}\n{block.strip()}\n{END}\n"
    if BEGIN.split("（")[0] in text:
        return BLOCK_RE.sub(lambda m: ("\n\n" if m.start() else "") + wrapped, text, count=1)
    return (text.rstrip("\n") + "\n\n" if text.strip() else "") + wrapped


def strip_block(text: str) -> str:
    out = BLOCK_RE.sub("\n", text)
    return out if out.strip() else ""


def detect_target() -> str:
    return "claude" if (ROOT / ".claude").exists() or (ROOT / "CLAUDE.md").exists() else "generic"


def skill_names(profile: str, disabled) -> list:
    all_skills = sorted(p.name for p in (KIT / "skills").iterdir() if (p / "SKILL.md").exists())
    chosen = [] if profile == "bare" else CORE if profile == "core" else all_skills
    return [s for s in chosen if s in all_skills and s not in disabled]


def prefixed(text: str, prefix: str, known, drop=()) -> str:
    """把 frontmatter 的 name 與 skills 清單加上前綴，避免和專案既有的同名項目衝突。
    drop 裡的 skill 沒有投影（停用或同名衝突），從清單移除，免得引用到專案自己的同名 skill。"""
    parts = text.split("---", 2)
    if len(parts) < 3:
        return text
    fm = re.sub(r"(?m)^name:[ \t]*(\S+)[ \t]*$", lambda m: f"name: {prefix}{m.group(1)}", parts[1])

    def item(m):
        if m.group(2) in drop:
            return ""
        return f"{m.group(1)}{prefix}{m.group(2)}{m.group(3)}" if m.group(2) in known else m.group(0)

    fm = re.sub(r"(?m)^([ \t]+-[ \t]+)(\S+)[ \t]*(\n|$)", item, fm)
    return "---".join([parts[0], fm, parts[2]])


def py_cmd() -> str:
    return "python3" if shutil.which("python3") else "python"


def hook_entries() -> dict:
    base = f'{py_cmd()} "$CLAUDE_PROJECT_DIR/.flywheel/bin/flywheel.py" hook'
    return {
        "SessionStart": {"hooks": [{"type": "command", "command": f"{base} session-start"}]},
        "PostToolUse": {"matcher": "Edit|Write", "hooks": [{"type": "command", "command": f"{base} post-edit"}]},
    }


def merge_settings(plan: Plan, hooks: bool, perms: bool):
    rel = ".claude/settings.json"
    p = ROOT / rel
    raw = read(p)
    try:
        cfg = json.loads(raw) if raw.strip() else {}
    except ValueError:
        plan.note("衝突", f"{rel} 不是合法的 JSON，跳過 hook 與權限設定")
        return
    added = plan.man.setdefault("settings_added", {"allow": [], "ask": [], "deny": []})
    h = cfg.get("hooks", {})
    for event in list(h) if not hooks else []:  # --no-hooks：移除之前加過的
        h[event] = [g for g in h[event] if ".flywheel/bin/flywheel.py" not in json.dumps(g)]
        if not h[event]:
            del h[event]
    if "hooks" in cfg and not h:
        del cfg["hooks"]
    if hooks:
        h = cfg.setdefault("hooks", {})
        for event, entry in hook_entries().items():
            groups = h.setdefault(event, [])
            groups[:] = [g for g in groups if ".flywheel/bin/flywheel.py" not in json.dumps(g)]
            groups.append(entry)
    if not perms:  # --no-perms：移除之前加過的，只動 fly 加的規則
        pm = cfg.get("permissions", {})
        for kind, rules in added.items():
            if kind in pm:
                pm[kind] = [r for r in pm[kind] if r not in rules]
                if not pm[kind]:
                    del pm[kind]
            rules.clear()
        if "permissions" in cfg and not pm:
            del cfg["permissions"]
    if perms:
        pm = cfg.setdefault("permissions", {})
        for kind, rules in PERMS.items():
            lst = pm.setdefault(kind, [])
            for r in rules:
                if r not in lst:
                    lst.append(r)
                    if r not in added[kind]:
                        added[kind].append(r)
    plan.write_shared(rel, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")


def cmd_install(a):
    cfg = project()
    profile = a.profile or cfg.get("profile") or "core"
    target = a.target if a.target != "auto" else (load_json(MANIFEST, {}).get("target") or detect_target())
    man = load_json(MANIFEST, {})
    man.setdefault("files", {})
    man.setdefault("shared", {})
    plan = Plan(a.dry_run, man)
    # sync 沿用安裝時的 --no-hooks／--no-perms；install 以這次給的旗標為準
    opts = man.get("options", {})
    no_hooks = opts.get("no_hooks", False) if a.no_hooks is None else a.no_hooks
    no_perms = opts.get("no_perms", False) if a.no_perms is None else a.no_perms
    man["options"] = {"no_hooks": no_hooks, "no_perms": no_perms}
    say(f"fly {version()} 安裝｜profile={profile}｜target={target}{'｜預演，不寫入' if a.dry_run else ''}")

    # 1. 專案設定與狀態檔：只在不存在時建立，永不覆蓋
    if not (FW / "project.json").exists():
        plan.note("新增", ".flywheel/project.json")
        if not a.dry_run:
            shutil.copy2(KIT / "templates/project.json", FW / "project.json")
    for name in STATE_FILES:
        dst = STATE / name
        if not dst.exists():
            plan.note("新增", f".flywheel/state/{name}")
            if not a.dry_run:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(KIT / "templates" / name, dst)

    # 2. 規則區塊：只動標記之間的內容
    block = read(KIT / "agents-block.md")
    plan.write_shared("AGENTS.md", inject_block(read(ROOT / "AGENTS.md"), block))

    disabled = set(cfg.get("disabled", []))
    wanted = set()
    if target == "claude":
        claude_md = read(ROOT / "CLAUDE.md")
        outside = BLOCK_RE.sub("", claude_md)
        if "AGENTS.md" not in outside:
            plan.write_shared("CLAUDE.md", inject_block(claude_md, "@AGENTS.md"))
        names = skill_names(profile, disabled)
        for s in names:
            for f in sorted((KIT / "skills" / s).rglob("*")):
                if f.is_file():
                    rel = f".claude/skills/fly-{s}/{f.relative_to(KIT / 'skills' / s).as_posix()}"
                    data = f.read_bytes()
                    if f.name == "SKILL.md":
                        data = prefixed(data.decode("utf-8"), "fly-", ()).encode("utf-8")
                    plan.write_owned(rel, data)
                    wanted.add(rel)
        local = FW / "local/skills"
        if profile != "bare" and local.exists():
            for d in sorted(p for p in local.iterdir() if (p / "SKILL.md").exists() and p.name not in disabled):
                for f in sorted(d.rglob("*")):
                    if f.is_file():
                        rel = f".claude/skills/flyl-{d.name}/{f.relative_to(d).as_posix()}"
                        data = f.read_bytes()
                        if f.name == "SKILL.md":
                            data = prefixed(data.decode("utf-8"), "flyl-", ()).encode("utf-8")
                        plan.write_owned(rel, data)
                        wanted.add(rel)
        if profile == "full":
            for f in sorted((KIT / "agents").glob("*.md")):
                if f.stem in disabled:
                    continue
                rel = f".claude/agents/fly-{f.stem}.md"
                projected = {s for s in names if f".claude/skills/fly-{s}/SKILL.md" in man["files"]}
                every = set(skill_names("full", ()))
                plan.write_owned(rel, prefixed(f.read_text(encoding="utf-8"), "fly-", projected,
                                               every - projected).encode("utf-8"))
                wanted.add(rel)
        if not (no_hooks and no_perms) or (ROOT / ".claude/settings.json").exists():
            merge_settings(plan, not no_hooks, not no_perms)

    # 3. 不再需要的投影（換 profile、停用 skill）就移除
    for rel in sorted(set(man["files"]) - wanted):
        p = ROOT / rel
        if p.exists() and sha(p.read_bytes()) == man["files"][rel]:
            plan.note("移除", rel)
            if not a.dry_run:
                p.unlink()
                prune_dirs(p.parent)
        elif p.exists():
            plan.note("保留", f"{rel} 被改過，未移除")
            continue
        del man["files"][rel]

    man.update({"version": version(), "profile": profile, "target": target,
                "installed_at": man.get("installed_at") or dt.datetime.now().isoformat(timespec="seconds")})
    if not a.dry_run:
        MANIFEST.write_text(json.dumps(man, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        cfg = project()
        if cfg.get("profile") != profile:
            cfg["profile"] = profile
            (FW / "project.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    say("\n".join(plan.notes) if plan.notes else "  沒有需要變更的項目")
    say("預演結束，未寫入任何檔案。" if a.dry_run else "完成。開一個新的對話，agent 會主動帶使用者上手。")


def prune_dirs(d: Path):
    stop = {ROOT, ROOT / ".claude"}
    while d not in stop and d.is_dir() and not any(d.iterdir()):
        d.rmdir()
        d = d.parent


def cmd_bootstrap(a):
    """從 clone 下來的 repo 執行：把 .flywheel/ 放進目標專案。不動目標專案的其他檔案。"""
    target = Path(a.target).expanduser().resolve()
    if not target.is_dir():
        say(f"找不到目錄：{target}")
        return 1
    dst = target / ".flywheel"
    if dst.resolve() == FW.resolve():
        say("來源與目標是同一個目錄。請從 clone 下來的 flywheel repo 執行這個指令。")
        return 1
    fresh = not dst.exists()
    old = read(dst / "kit/VERSION").strip()
    if not fresh and (dst / "kit").exists() and not a.force:
        changed = kit_changes(dst)
        if changed is None:
            say(f"{dst / 'kit'} 沒有 SHA256SUMS，無法確認 kit 有沒有被改過。")
        elif changed:
            say(f"{dst / 'kit'} 裡有 {len(changed)} 個檔案和原版不同，升級會覆蓋它們：")
            say("\n".join(f"  [已修改] .flywheel/{r}" for r in changed))
        if changed is None or changed:
            say("要保留的修改先搬到 .flywheel/local/skills/（並把原名加進 project.json 的 disabled），"
                "再重新執行；確定不要這些修改，加 --force。")
            return 1
    for part in ("kit", "bin"):
        if (dst / part).exists():
            shutil.rmtree(dst / part)
        shutil.copytree(FW / part, dst / part, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(FW / "README.md", dst / "README.md")
    (dst / "local/skills").mkdir(parents=True, exist_ok=True)
    readme = FW / "local/skills/README.md"
    if readme.exists() and not (dst / "local/skills/README.md").exists():
        shutil.copy2(readme, dst / "local/skills/README.md")
    py = py_cmd()
    if fresh:
        say(f"已把 flywheel {version()} 放進 {dst}（尚未安裝，專案其他檔案未變動）。")
        say(f"下一步，在 {target} 執行：")
        say(f"  {py} .flywheel/bin/flywheel.py install --dry-run   # 把清單轉述給使用者，等他確認")
        say(f"  {py} .flywheel/bin/flywheel.py install")
    else:
        say(f"已升級 kit 與工具：{old or '?'} → {version()}。狀態檔、project.json、local skill 未變動。")
        say(f"下一步，在 {target} 執行：{py} .flywheel/bin/flywheel.py sync")
    return 0


def kit_changes(fw: Path):
    """回傳 fw/kit 內和 SHA256SUMS 不同或新增的檔案（相對於 fw）；沒有 SHA256SUMS 時回傳 None。"""
    sums = read(fw / "kit/SHA256SUMS")
    if not sums.strip():
        return None
    listed = {}
    for ln in sums.splitlines():
        if "  " in ln:
            h, rel = ln.split("  ", 1)
            listed[rel] = h
    out = []
    for p in sorted((fw / "kit").rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts:
            continue
        rel = p.relative_to(fw).as_posix()
        if rel == "kit/SHA256SUMS":
            continue
        if rel not in listed or sha(p.read_bytes()) != listed[rel]:
            out.append(rel)
    return out


# -------------------------------------------------------------- uninstall


def cmd_uninstall(a):
    man = load_json(MANIFEST, None)
    notes = []
    dry = a.dry_run
    if man is None:
        say("找不到 .flywheel/manifest.json：沒有已安裝的投影。")
    else:
        for rel, h in sorted(man.get("files", {}).items()):
            p = ROOT / rel
            if not p.exists():
                continue
            if sha(p.read_bytes()) != h and not a.force:
                notes.append(f"  [保留] {rel} 被改過（加 --force 可強制移除）")
                continue
            notes.append(f"  [移除] {rel}")
            if not dry:
                p.unlink()
                prune_dirs(p.parent)
        for rel, rec in sorted(man.get("shared", {}).items()):
            p = ROOT / rel
            if not p.exists():
                continue
            cur = p.read_bytes()
            untouched = rec.get("restore_ok") and sha(cur) == rec.get("sha")
            bak = BACKUP / rel
            if untouched and rec.get("created"):
                notes.append(f"  [移除] {rel}（由 fly 建立）")
                if not dry:
                    p.unlink()
                    prune_dirs(p.parent)
            elif untouched and bak.exists():
                notes.append(f"  [還原] {rel}（還原成安裝前的內容）")
                if not dry:
                    shutil.copy2(bak, p)
            else:
                new = clean_settings(cur.decode("utf-8"), man) if rel.endswith("settings.json") \
                    else strip_block(cur.decode("utf-8"))
                notes.append(f"  [清理] {rel}（安裝後被改過，只移除 fly 加入的部分）")
                if not dry:
                    if new.strip() in ("", "{}") and rec.get("created"):
                        p.unlink()
                        prune_dirs(p.parent)
                    else:
                        p.write_text(new, encoding="utf-8")
        if not dry:
            MANIFEST.unlink()
            shutil.rmtree(BACKUP, ignore_errors=True)
            if (ROOT / ".claude").is_dir() and not any((ROOT / ".claude").iterdir()):
                (ROOT / ".claude").rmdir()
    say("\n".join(notes))
    if a.purge:
        if not a.yes:
            say("--purge 會刪除整個 .flywheel/（包含狀態檔：假設卡、OQ、決策、知識）。確定請加 --yes。")
            return 1
        say("  [移除] .flywheel/（全部）")
        if not dry:
            shutil.rmtree(FW)
    elif not dry:
        say("已卸載。.flywheel/ 保留（狀態檔是專案知識）。要完全移除：fly uninstall --purge --yes")
    return 0


def clean_settings(text: str, man: dict) -> str:
    try:
        cfg = json.loads(text)
    except ValueError:
        return text
    hooks = cfg.get("hooks", {})
    for event in list(hooks):
        hooks[event] = [g for g in hooks[event] if ".flywheel/bin/flywheel.py" not in json.dumps(g)]
        if not hooks[event]:
            del hooks[event]
    if "hooks" in cfg and not hooks:
        del cfg["hooks"]
    pm = cfg.get("permissions", {})
    for kind, rules in man.get("settings_added", {}).items():
        if kind in pm:
            pm[kind] = [r for r in pm[kind] if r not in rules]
            if not pm[kind]:
                del pm[kind]
    if "permissions" in cfg and not pm:
        del cfg["permissions"]
    return json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"


# ------------------------------------------------------------ state parse


def table_rows(text: str) -> list:
    """把 Markdown 表格讀成 dict 清單（以第一個表頭為準）。"""
    rows, head = [], None
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            head = None if not line.strip() else head
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if head is None:
            head = cells
        elif set("".join(cells)) <= set("-: "):
            continue
        else:
            rows.append(dict(zip(head, cells)))
    return rows


def field(text: str, key: str) -> str:
    m = re.search(rf"(?m)^[-*]?\s*{re.escape(key)}[：:]\s*(.+?)\s*$", text)
    return m.group(1) if m else ""


def items(folder: str) -> list:
    out = []
    d = STATE / folder
    for p in sorted(d.glob("*.md")) if d.exists() else []:
        if p.name.startswith("_") or p.name.startswith("REPORT"):
            continue
        t = read(p)
        title = (re.search(r"(?m)^#\s+(.+)$", t) or [None, p.stem])[1]
        out.append({"path": p, "title": title, "text": t})
    return out


def oq_summary() -> dict:
    today = dt.date.today().isoformat()
    rows = [r for r in table_rows(read(STATE / "OQ.md")) if r.get("ID", "").startswith("OQ-")]
    op = [r for r in rows if r.get("狀態") == "open"]
    late = [r for r in op if re.fullmatch(r"\d{4}-\d{2}-\d{2}", r.get("期限", "")) and r["期限"] < today]
    return {"open": op, "late": late, "assumed": [r for r in rows if r.get("狀態") == "assumed"]}


def inbox_pending() -> list:
    m = re.search(r"(?ms)^## 未分類\s*\n(.*?)(?=^## |\Z)", read(STATE / "INBOX.md"))
    return [ln[2:].strip() for ln in (m.group(1).splitlines() if m else []) if re.match(r"^- \S", ln)]


def status_lines() -> list:
    man = load_json(MANIFEST, {})
    cfg = project()
    st = read(STATE / "STATE.md")
    tasks = items("tasks")
    by = {}
    for t in tasks:
        s = field(t["text"], "狀態") or "?"
        by[s] = by.get(s, 0) + 1
    hyp = {}
    for h in items("hypotheses"):
        lv = field(h["text"], "成熟度") or "?"
        hyp[lv] = hyp.get(lv, 0) + 1
    oq = oq_summary()
    led = [r for r in table_rows(read(STATE / "LEDGER.md")) if r.get("任務", "").startswith("T-")]
    rework = sum(int(r.get("退回次數") or 0) for r in led if (r.get("退回次數") or "0").isdigit())
    asks = sum(int(r.get("問使用者次數") or 0) for r in led if (r.get("問使用者次數") or "0").isdigit())
    lines = [
        f"fly {version()}｜profile {man.get('profile', '未安裝')}｜target {man.get('target', '-')}"
        f"｜模式 {cfg.get('mode', 'full')}｜階段 {cfg.get('stage', 'unknown')}",
        f"時期：{field(st, '目前時期') or '-'}｜本輪目標：{field(st, '本輪目標') or '-'}",
        "任務：" + ("｜".join(f"{k} {v}" for k, v in sorted(by.items())) or "無"),
        "需求成熟度：" + ("｜".join(f"{k}×{v}" for k, v in sorted(hyp.items())) or "無"),
        f"OQ：open {len(oq['open'])}（逾期 {len(oq['late'])}）｜assumed {len(oq['assumed'])}",
        f"INBOX 未分類：{len(inbox_pending())}",
    ]
    if led:
        lines.append(f"成本：已記錄 {len(led)} 個任務｜退回 {rework} 次｜問使用者 {asks} 次")
    return lines


def next_lines() -> list:
    """依狀態檔推導下一步。純規則判斷，不花模型額度。"""
    if load_json(MANIFEST, None) is None:
        return ["尚未安裝：執行 fly install --dry-run，把清單轉述給使用者，確認後執行 fly install"]
    out = []
    cfg = project()
    todo = re.findall(r"(?m)^- \[ \] (.+)$", read(STATE / "ONBOARDING.md"))
    if not (cfg.get("commands") or {}).get("check"):
        out.append("上手還沒開始：主動問使用者要不要現在開始（先盤點專案並確認檢查指令，再做六個小練習）")
    elif todo:
        out.append(f"上手練習還有 {len(todo)} 項：問使用者要不要接著做（下一項：{todo[0]}）")
    oq = oq_summary()
    if oq["late"]:
        ids = "、".join(r["ID"] for r in oq["late"][:3])
        out.append(f"{len(oq['late'])} 個問題逾期未答（{ids}）：回答它，或說「照預設」")
    pend = inbox_pending()
    if pend:
        out.append(f"INBOX 有 {len(pend)} 項還沒整理：說「整理 INBOX」")
    tasks = [(t["title"].split("：")[0], field(t["text"], "狀態")) for t in items("tasks")]
    for tid, st in tasks:
        if st == "待驗收":
            out.append(f"{tid} 等待驗收：開一個新的對話，說「驗收 {tid}」")
    doing = [tid for tid, st in tasks if st == "進行中"]
    if doing:
        out.append(f"進行中的任務：說「繼續 {doing[0]}」")
    hyps = [(h["title"].split("：")[0], field(h["text"], "成熟度")) for h in items("hypotheses")]
    say_for = {"L1": "說「用例子把 {} 問清楚」", "L2": "說「替 {} 寫規格」",
               "L3": "說「把 {} 拆成任務開始做」", "L4": "{} 已交付：上線後把指標結果告訴 agent"}
    for hid, lv in hyps:
        if lv in say_for and not (lv == "L3" and doing):
            out.append(f"{hid} 在 {lv}：" + say_for[lv].format(hid))
    if not hyps and not pend:
        out.append("還沒有任何需求：直接說一句你想做的事，不必想清楚")
    led = [r for r in table_rows(read(STATE / "LEDGER.md")) if r.get("任務", "").startswith("T-")]
    rounds = len(re.findall(r"(?m)^## \d{4}-\d{2}-\d{2}", read(STATE / "RETRO.md")))
    if len(led) >= 5 * (rounds + 1):
        out.append(f"帳本已有 {len(led)} 個任務：說「做 retro」檢討這一輪")
    return out or ["目前沒有待辦：說一句你接下來想做的事"]


def cmd_next(a):
    lines = next_lines()
    say("建議的下一步（最多三項）")
    for i, ln in enumerate(lines[:3], 1):
        say(f" {i}. {ln}")
    if len(lines) > 3:
        say(f"（另有 {len(lines) - 3} 項，處理完再查一次）")


def cmd_status(a):
    say("\n".join(status_lines()))
    say("下一步：" + next_lines()[0])


def cmd_board(a):
    hyps, tasks, oq = items("hypotheses"), items("tasks"), oq_summary()
    out = ["# BOARD", "", f"> 由 `fly board` 產生於 {dt.datetime.now():%Y-%m-%d %H:%M}，請勿手改。", "",
           "## 需求走到哪裡", "", "```mermaid", "flowchart LR"]
    names = {"L1": "L1 假設草稿", "L2": "L2 例子齊全", "L3": "L3 規格完成", "L4": "L4 已交付", "L5": "L5 已驗證"}
    for lv, label in names.items():
        out.append(f'  subgraph {lv}["{label}"]')
        got = [h for h in hyps if field(h["text"], "成熟度") == lv]
        for h in got:
            hid = re.sub(r"\W", "", h["path"].stem)
            out.append(f'    {hid}["{h["title"].replace(chr(34), "")}"]')
        if not got:
            out.append(f'    {lv}e[" "]')
        out.append("  end")
    out += ["  L1 --> L2 --> L3 --> L4 --> L5", "```", "",
            f"INBOX 未分類：{len(inbox_pending())} 項", "", "## 任務", "",
            "| 任務 | 狀態 | 角色 | 追溯 |", "| --- | --- | --- | --- |"]
    for t in tasks:
        out.append(f"| {t['title']} | {field(t['text'], '狀態')} | {field(t['text'], '執行角色')} | {field(t['text'], '追溯')} |")
    out += ["", "## 等待回答的問題", "", "| ID | 問題 | 期限 | 逾期 | 預設假設 |", "| --- | --- | --- | --- | --- |"]
    late_ids = {r["ID"] for r in oq["late"]}
    for r in oq["open"]:
        out.append(f"| {r['ID']} | {r.get('問題', '')} | {r.get('期限', '')} | {'是' if r['ID'] in late_ids else ''} | {r.get('預設假設', '')} |")
    out += ["", "## 一頁現況", "", "```text", *status_lines(), "```", ""]
    (STATE / "BOARD.md").write_text("\n".join(out), encoding="utf-8")
    say("已產生 .flywheel/state/BOARD.md")


def cmd_gc(a):
    arch = STATE / "tasks/archive"
    n = 0
    for t in items("tasks"):
        if field(t["text"], "狀態") == "完成":
            arch.mkdir(parents=True, exist_ok=True)
            t["path"].rename(arch / t["path"].name)
            n += 1
    say(f"已歸檔 {n} 個完成的任務單到 .flywheel/state/tasks/archive/")
    lines = len(read(STATE / "STATE.md").splitlines())
    limit = project().get("budget", {}).get("state_max_lines", 40)
    if lines > limit:
        say(f"STATE.md 有 {lines} 行，超過 {limit} 行：請刪掉過時的內容。")


# ------------------------------------------------------------------- run


def run_named(name: str, quiet_if_missing=False) -> int:
    cmd = (project().get("commands") or {}).get(name, "")
    if not cmd:
        if quiet_if_missing:
            return 0
        say(f"project.json 的 commands.{name} 尚未設定：無法執行。請執行 adopt，或手動填入這個專案的指令。")
        return 3
    t0 = time.time()
    r = subprocess.run(cmd, shell=True, cwd=ROOT)
    secs = time.time() - t0
    say(f"[fly] {name}：{'通過' if r.returncode == 0 else '失敗'}（{secs:.0f} 秒）")
    return r.returncode


def run_tree(cmd: str, timeout: int):
    """執行 shell 指令並收集輸出；逾時就結束整個程序樹（不只 shell），回傳 None。"""
    win = sys.platform == "win32"
    kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if win else {"start_new_session": True}
    p = subprocess.Popen(cmd, shell=True, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", errors="replace", **kw)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if win:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        else:
            import os
            import signal
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        p.communicate()
        return None
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def cmd_check(a):
    return run_named("check_fast" if a.fast else "check")


def cmd_run(a):
    return run_named(a.name)


def cmd_hook(a):
    if a.event == "session-start":
        say("=== fly 現況（由檔案產生，請以此為準，不要依賴對話記憶）===")
        say("\n".join(status_lines()))
        say("\n=== .flywheel/state/STATE.md ===")
        say(read(STATE / "STATE.md") or "(找不到 STATE.md)")
        oq = oq_summary()
        if oq["late"]:
            say("=== 逾期未答的 OQ（請依 oq 規則改為 assumed 並照預設假設進行）===")
            for r in oq["late"]:
                say(f"- {r['ID']} {r.get('問題', '')}｜預設：{r.get('預設假設', '')}")
        pend = inbox_pending()
        if pend:
            say(f"=== INBOX 有 {len(pend)} 項未分類 ===")
        say("\n=== 建議的下一步 ===")
        for ln in next_lines()[:3]:
            say(f"- {ln}")
        say("\n先核對以上內容與 repo 實際狀態。使用者開口後，用 brief 格式回報現況，"
            "最後一行給上面第一項建議，寫成他可以直接照著回的一句話。"
            "上手練習還沒做完時主動提議帶他做；學這套做法只透過對話，不要請他去讀教學文件。")
        return 0
    # post-edit：改到原始碼才跑快速檢查；失敗時 exit 2，錯誤訊息會回傳給模型
    try:
        fp = (json.load(sys.stdin).get("tool_input") or {}).get("file_path", "")
    except ValueError:
        return 0
    cfg = project()
    globs = (cfg.get("paths") or {}).get("source") or []
    cmd = (cfg.get("commands") or {}).get("check_fast", "")
    if not fp or not globs or not cmd:
        return 0
    try:
        rel = Path(fp).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return 0
    if not any(fnmatch.fnmatch(rel, g) for g in globs):
        return 0
    r = run_tree(cmd, 180)
    if r is None:
        sys.stderr.write("[fly] check_fast 超過 180 秒，已中止：請縮小快速檢查的範圍。\n")
        return 0
    if r.returncode != 0:
        tail = "\n".join((r.stdout + r.stderr).splitlines()[-40:])
        sys.stderr.write(f"[fly] 快速檢查失敗（由 {rel} 的修改觸發）。先修到通過再繼續：\n{tail}\n")
        return 2
    return 0


def cmd_doctor(a):
    ok = True

    def line(good, msg, warn=False):
        nonlocal ok
        mark = "✓" if good else ("!" if warn else "✗")
        ok = ok and (good or warn)
        say(f" {mark} {msg}")

    man = load_json(MANIFEST, None)
    cfg = project()
    line(sys.version_info >= (3, 8), f"Python {sys.version.split()[0]}")
    line(shutil.which("git") is not None, "git 可用", warn=True)
    line(man is not None, "已安裝（.flywheel/manifest.json）")
    sums = read(KIT / "SHA256SUMS")
    bad = [ln.split("  ", 1)[1] for ln in sums.splitlines()
           if "  " in ln and (not (FW / ln.split("  ", 1)[1]).exists()
                              or sha((FW / ln.split("  ", 1)[1]).read_bytes()) != ln.split("  ", 1)[0])]
    line(not bad, "kit 檔案完整" if not bad else f"kit 檔案與原版不同或缺少：{', '.join(bad[:5])}", warn=True)
    line(BEGIN.split("（")[0] in read(ROOT / "AGENTS.md"), "AGENTS.md 含 fly 規則區塊")
    for name in STATE_FILES[:7]:
        line((STATE / name).exists(), f".flywheel/state/{name}")
    if man:
        drift = [r for r, h in man.get("files", {}).items()
                 if not (ROOT / r).exists() or sha((ROOT / r).read_bytes()) != h]
        line(not drift, "投影與 kit 一致" if not drift else f"投影被改過或遺失：{', '.join(drift[:5])}（執行 fly sync）", warn=True)
        if man.get("target") == "claude":
            s = read(ROOT / ".claude/settings.json")
            line(".flywheel/bin/flywheel.py" in s, ".claude/settings.json 含 fly hook", warn=True)
    cmds = cfg.get("commands") or {}
    line(bool(cmds.get("check")), "commands.check 已設定" if cmds.get("check") else "commands.check 未設定：驗收無法自動化（執行 adopt）", warn=True)
    line(bool(cmds.get("check_fast")), "commands.check_fast 已設定" if cmds.get("check_fast") else "commands.check_fast 未設定：編輯後不會自動檢查", warn=True)
    line(bool((cfg.get("paths") or {}).get("source")), "paths.source 已設定", warn=True)
    n = len(read(STATE / "STATE.md").splitlines())
    line(n <= cfg.get("budget", {}).get("state_max_lines", 40), f"STATE.md {n} 行", warn=True)
    late = oq_summary()["late"]
    line(not late, "沒有逾期的 OQ" if not late else f"{len(late)} 個 OQ 逾期未答", warn=True)
    return 0 if ok else 1


def utf8_output():
    """Windows 繁中環境的預設編碼（cp950）印不出 ✓ 等字元；輸出被導向時會直接崩潰。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main():
    utf8_output()
    ap = argparse.ArgumentParser(prog="fly", description="開發飛輪工具")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("install")
    p.add_argument("--profile", choices=["bare", "core", "full"])
    p.add_argument("--target", choices=["auto", "claude", "generic"], default="auto")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-hooks", action="store_true")
    p.add_argument("--no-perms", action="store_true")
    p.set_defaults(fn=cmd_install)
    p = sub.add_parser("bootstrap")
    p.add_argument("target")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_bootstrap)
    p = sub.add_parser("sync")
    p.set_defaults(fn=cmd_install, profile=None, target="auto", dry_run=False, no_hooks=None, no_perms=None)
    p = sub.add_parser("uninstall")
    p.add_argument("--purge", action="store_true")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_uninstall)
    for name, fn in [("doctor", cmd_doctor), ("status", cmd_status), ("next", cmd_next), ("board", cmd_board), ("gc", cmd_gc)]:
        sub.add_parser(name).set_defaults(fn=fn)
    p = sub.add_parser("check")
    p.add_argument("--fast", action="store_true")
    p.set_defaults(fn=cmd_check)
    sub.add_parser("gen").set_defaults(fn=cmd_run, name="gen")
    p = sub.add_parser("run")
    p.add_argument("name")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("hook")
    p.add_argument("event", choices=["session-start", "post-edit"])
    p.set_defaults(fn=cmd_hook)
    a = ap.parse_args()
    sys.exit(a.fn(a) or 0)


if __name__ == "__main__":
    main()
