"""語意內容的儲存：semantics/<語意包>/<資料夾>/<id>.yaml。

載入時依元模型驗證，並建立：全域索引、同義詞索引、反向索引、共通規則展開。
所有規則都從 entities.py 的宣告推得（RefTo、Gap、Executable），這裡沒有任何特定物件的寫死邏輯。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import ValidationError

from . import entities  # noqa: F401  註冊所有 entity
from .meta import REGISTRY, Semantic, by_folder, iter_gaps, iter_refs


@dataclass
class Problem:
    where: str
    message: str
    level: str = "error"   # error / gap

    def __str__(self):
        return f"{self.where}: {self.message}"


@dataclass
class Package:
    name: str
    imports: list[str] = field(default_factory=list)
    description: str = ""
    approvals_required: int = 1


class Store:
    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.packages: dict[str, Package] = {}
        self.objects: dict[str, Semantic] = {}       # 全名 pkg.id → 物件
        self.files: dict[str, Path] = {}
        self.problems: list[Problem] = []
        self.used_by: dict[str, list[tuple[str, str]]] = {}   # 被參照者 → [(參照者, 欄位)]
        self.terms: dict[tuple[str, str, str], list[str]] = {}  # (pkg, 層, 詞) → [全名]
        self.load()

    # ------------------------------------------------------------ 載入

    def load(self):
        folders = by_folder()
        for pdir in sorted(p for p in self.root.iterdir() if p.is_dir()):
            meta = {}
            if (pdir / "package.yaml").exists():
                meta = yaml.safe_load((pdir / "package.yaml").read_text(encoding="utf-8")) or {}
            pkg = Package(pdir.name, meta.get("imports", []), meta.get("description", ""),
                          meta.get("approvals_required", 1))
            self.packages[pkg.name] = pkg
            for sub in sorted(p for p in pdir.iterdir() if p.is_dir()):
                cls = folders.get(sub.name)
                if cls is None:
                    self.problems.append(Problem(str(sub), "不認得的資料夾；可用的有 " + "、".join(sorted(folders))))
                    continue
                for f in sorted(sub.glob("*.yaml")):
                    self._load_file(pkg, cls, f)
        for pkg in self.packages.values():
            for imp in pkg.imports:
                if imp not in self.packages:
                    self.problems.append(Problem(f"{pkg.name}/package.yaml", f"引用了不存在的語意包 {imp}"))
        self._resolve()

    def _load_file(self, pkg: Package, cls: type[Semantic], f: Path):
        where = str(f.relative_to(self.root))
        try:
            raw = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as e:
            self.problems.append(Problem(where, f"YAML 格式錯誤：{e}"))
            return
        raw.setdefault("id", f.stem)
        if raw["id"] != f.stem:
            self.problems.append(Problem(where, f"id「{raw['id']}」必須和檔名相同"))
            return
        try:
            obj = cls.model_validate(raw)
        except ValidationError as e:
            for err in e.errors():
                loc = ".".join(str(x) for x in err["loc"])
                self.problems.append(Problem(where, f"{loc}：{err['msg']}"))
            return
        full = f"{pkg.name}.{obj.id}"
        if full in self.objects:
            self.problems.append(Problem(where, f"id 與 {self.files[full].relative_to(self.root)} 重複（同一語意包內 id 不可重複）"))
            return
        self.objects[full] = obj
        self.files[full] = f

    # ------------------------------------------------------------ 參照、同義詞、反向索引

    def package_of(self, full: str) -> str:
        return full.split(".", 1)[0]

    def visible(self, pkg: str) -> list[str]:
        """這個語意包看得到的語意包：自己＋引用的（遞迴）。"""
        seen, todo = [], [pkg]
        while todo:
            p = todo.pop(0)
            if p in seen or p not in self.packages:
                continue
            seen.append(p)
            todo.extend(self.packages[p].imports)
        return seen

    def resolve(self, ref: str, from_pkg: str) -> str | None:
        if "." in ref and ref.split(".", 1)[0] in self.packages:
            return ref if ref in self.objects else None
        for p in self.visible(from_pkg):
            if f"{p}.{ref}" in self.objects:
                return f"{p}.{ref}"
        return None

    def _resolve(self):
        for full, obj in self.objects.items():
            pkg = self.package_of(full)
            where = str(self.files[full].relative_to(self.root))
            for path, marker, ref in iter_refs(obj):
                target = self.resolve(ref, pkg)
                if target is None:
                    self.problems.append(Problem(where, f"{path} 指到不存在的「{ref}」"))
                    continue
                kind = self.objects[target].kind
                if marker.target != "*" and kind != marker.target:
                    self.problems.append(Problem(where, f"{path} 應該指到 {marker.target}，但「{ref}」是 {kind}"))
                    continue
                self.used_by.setdefault(target, []).append((full, path))
            if obj.status == "deprecated" and not obj.replaced_by:
                self.problems.append(Problem(where, "停用（deprecated）的物件要寫 replaced_by"))
            if obj.status == "approved":
                for path, label in iter_gaps(obj):
                    self.problems.append(Problem(where, f"已核可但「{label}」（{path}）還是空的"))
            for t in obj.terms:
                self.terms.setdefault((pkg, obj.layer, t.strip().lower()), []).append(full)
        for (pkg, layer, term), owners in self.terms.items():
            if len(owners) > 1:
                names = "、".join(owners)
                self.problems.append(Problem(f"語意包 {pkg}（{layer} 層）", f"「{term}」同時是 {names} 的名稱或同義詞（H-002 R6）"))
        for full, obj in self.objects.items():
            if obj.kind == "codeset":
                seen: dict[str, str] = {}
                for v in obj.values:
                    for t in [v.label, *v.aliases]:
                        k = t.strip().lower()
                        if k in seen and seen[k] != v.code:
                            self.problems.append(Problem(str(self.files[full].relative_to(self.root)),
                                                         f"「{t}」同時指向代碼 {seen[k]} 與 {v.code}"))
                        seen[k] = v.code

    # ------------------------------------------------------------ 查詢

    def errors(self) -> list[Problem]:
        return [p for p in self.problems if p.level == "error"]

    def gaps(self) -> list[Problem]:
        out = []
        for full, obj in self.objects.items():
            if obj.status == "draft":
                for path, label in iter_gaps(obj):
                    out.append(Problem(full, f"缺「{label}」（{path}）", "gap"))
        return out

    def find(self, term: str, pkg: str = "core") -> list[str]:
        """依名稱或同義詞找物件（含引用的語意包）。業務用語優先，其次語意型別、結構；
        同一個詞在不同語意包有不同意思時回傳全部候選。"""
        t = term.strip().lower()
        out = []
        for layer in ("business", "type", "schema"):
            for p in self.visible(pkg):
                out.extend(self.terms.get((p, layer, t), []))
        return out

    def rules_for(self, full: str) -> list[str]:
        """直接或間接（經由 uses、表、欄位）適用於這個物件的共通規則。"""
        targets = {full}
        obj = self.objects[full]
        for _, _, ref in iter_refs(obj):
            r = self.resolve(ref, self.package_of(full))
            if r:
                targets.add(r)
        rules = []
        for rfull, robj in self.objects.items():
            if robj.kind != "rule" or robj.status == "deprecated":
                continue
            applies = {self.resolve(a, self.package_of(rfull)) for a in robj.applies_to}
            if applies & targets and rfull not in rules:
                rules.append(rfull)
        return rules

    def impact(self, full: str) -> list[tuple[str, str]]:
        """刪除或改名前看影響範圍：誰直接參照了它（H-002 R8）。"""
        return self.used_by.get(full, [])

    def of_kind(self, kind: str) -> dict[str, Semantic]:
        if kind not in REGISTRY:
            raise KeyError(kind)
        return {k: v for k, v in self.objects.items() if v.kind == kind}
