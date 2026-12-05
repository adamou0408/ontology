"""語意內容的儲存：semantics/<語意包>/<資料夾>/<id>.yaml。

載入時依元模型驗證，並建立：全域索引、同義詞索引、反向索引、共通規則展開。
所有規則都從 entities.py 的宣告推得（RefTo、Gap、Executable），這裡沒有任何特定物件的寫死邏輯。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import ValidationError

from . import entities  # noqa: F401  註冊所有 entity
from .meta import REGISTRY, Semantic, by_folder, iter_executables, iter_gaps, iter_refs, norm_term

_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]*$")   # 語意包名稱與 id：不得含「.」


@dataclass
class Problem:
    where: str
    message: str
    level: str = "error"   # error：擋下；warning：提醒；gap：草稿的空格

    def __str__(self):
        return f"{self.where}: {self.message}"


@dataclass
class Package:
    name: str
    imports: list[str] = field(default_factory=list)
    description: str = ""
    approvals_required: int = 1


def norm_sql(sql: str) -> str:
    """規則覆蓋檢查用：小寫、空白合併、去掉表別名前綴（g.tg023 → tg023）。"""
    s = " ".join(sql.lower().split())
    return re.sub(r"\b[a-z_][a-z0-9_]*\.(?=[a-z_])", "", s)


class Store:
    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.packages: dict[str, Package] = {}
        self.objects: dict[str, Semantic] = {}       # 全名 pkg.id → 物件
        self.files: dict[str, Path] = {}
        self.problems: list[Problem] = []
        self.refs: dict[str, list[tuple[str, str, str]]] = {}  # 參照者 → [(欄位, 被參照者全名, 種類)]
        self.used_by: dict[str, list[tuple[str, str]]] = {}    # 被參照者 → [(參照者, 欄位)]
        self.terms: dict[tuple[str, str, str], set[str]] = {}  # (pkg, 層, 正規化詞) → {擁有者}
        self.load()

    # ------------------------------------------------------------ 載入

    def _where(self, full: str) -> str:
        return str(self.files[full].relative_to(self.root))

    def _yaml(self, f: Path):
        where = str(f.relative_to(self.root))
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            self.problems.append(Problem(where, f"YAML 格式錯誤：{e}"))
            return None
        if data is None:
            return {}
        if not isinstance(data, dict):
            self.problems.append(Problem(where, f"最外層必須是鍵值對（mapping），這裡是 {type(data).__name__}"))
            return None
        return data

    def load(self):
        folders = by_folder()
        if not self.root.is_dir():
            self.problems.append(Problem(str(self.root), "語意目錄不存在"))
            return
        for pdir in sorted(p for p in self.root.iterdir() if p.is_dir()):
            if not _NAME.match(pdir.name):
                self.problems.append(Problem(pdir.name, "語意包名稱只能用英數字、底線、連字號，且不得含「.」"))
                continue
            meta = self._yaml(pdir / "package.yaml") if (pdir / "package.yaml").exists() else {}
            if meta is None:
                meta = {}
            imports = meta.get("imports", [])
            if not isinstance(imports, list) or not all(isinstance(i, str) for i in imports):
                self.problems.append(Problem(f"{pdir.name}/package.yaml", "imports 必須是語意包名稱的清單"))
                imports = []
            self.packages[pdir.name] = Package(pdir.name, imports, meta.get("description", ""),
                                               int(meta.get("approvals_required", 1)))
            for sub in sorted(p for p in pdir.iterdir() if p.is_dir()):
                cls = folders.get(sub.name)
                if cls is None:
                    self.problems.append(Problem(str(sub.relative_to(self.root)),
                                                 "不認得的資料夾；可用的有 " + "、".join(sorted(folders))))
                    continue
                for f in sorted(sub.iterdir()):
                    if f.suffix == ".yml":
                        self.problems.append(Problem(str(f.relative_to(self.root)), "副檔名請用 .yaml，.yml 不會被載入"))
                    elif f.suffix == ".yaml":
                        self._load_file(self.packages[pdir.name], cls, f)
        self._check_packages()
        self._resolve()

    def _load_file(self, pkg: Package, cls: type[Semantic], f: Path):
        where = str(f.relative_to(self.root))
        raw = self._yaml(f)
        if raw is None:
            return
        raw.setdefault("id", f.stem)
        if raw["id"] != f.stem:
            self.problems.append(Problem(where, f"id「{raw['id']}」必須和檔名相同"))
            return
        if not _NAME.match(str(raw["id"])):
            self.problems.append(Problem(where, "id 只能用英數字、底線、連字號，且不得含「.」"))
            return
        try:
            obj = cls.model_validate(raw)
        except ValidationError as e:
            for err in e.errors():
                loc = ".".join(str(x) for x in err["loc"])
                self.problems.append(Problem(where, f"{loc}：{err['msg']}"))
            return
        if not obj.name.strip():
            self.problems.append(Problem(where, "name 不可為空"))
        full = f"{pkg.name}.{obj.id}"
        if full in self.objects:
            self.problems.append(Problem(where, f"id 與 {self._where(full)} 重複（同一語意包內 id 不可重複）"))
            return
        self.objects[full] = obj
        self.files[full] = f

    def _check_packages(self):
        for pkg in self.packages.values():
            for imp in pkg.imports:
                if imp not in self.packages:
                    self.problems.append(Problem(f"{pkg.name}/package.yaml", f"引用了不存在的語意包 {imp}"))
                elif imp == pkg.name:
                    self.problems.append(Problem(f"{pkg.name}/package.yaml", "不能引用自己"))
            # 循環引用
            stack, seen = [(pkg.name, [pkg.name])], set()
            while stack:
                cur, path = stack.pop()
                for nxt in self.packages.get(cur, Package(cur)).imports:
                    if nxt == pkg.name and len(path) > 1:
                        self.problems.append(Problem(f"{pkg.name}/package.yaml", "循環引用：" + " → ".join(path + [nxt])))
                        stack = []
                        break
                    if nxt not in seen and nxt in self.packages:
                        seen.add(nxt)
                        stack.append((nxt, path + [nxt]))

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
        """依可見範圍解析參照；全名（pkg.id）也必須在可見範圍內。"""
        vis = self.visible(from_pkg)
        if "." in ref:
            p = ref.split(".", 1)[0]
            return ref if p in vis and ref in self.objects else None
        for p in vis:
            if f"{p}.{ref}" in self.objects:
                return f"{p}.{ref}"
        return None

    def _resolve(self):
        for full, obj in self.objects.items():
            pkg = self.package_of(full)
            where = self._where(full)
            for path, marker, ref in iter_refs(obj):
                target = self.resolve(ref, pkg)
                if target is None:
                    hint = "（不在這個語意包引用的範圍內）" if "." in ref and ref in self.objects else ""
                    self.problems.append(Problem(where, f"{path} 指到不存在的「{ref}」{hint}"))
                    continue
                kind = self.objects[target].kind
                if marker.target != "*" and kind != marker.target:
                    self.problems.append(Problem(where, f"{path} 應該指到 {marker.target}，但「{ref}」是 {kind}"))
                    continue
                self.refs.setdefault(full, []).append((path, target, kind))
                self.used_by.setdefault(target, []).append((full, path))
            self._check_status(full, obj, where)
            owner_terms = {norm_term(t) for t in obj.terms if t.strip()}
            for t in owner_terms:
                self.terms.setdefault((pkg, obj.layer, t), set()).add(full)
            if obj.kind == "codeset":
                self._check_codeset(full, obj, pkg)
        for (pkg, layer, term), owners in self.terms.items():
            if len(owners) > 1:
                names = "、".join(sorted(owners))
                self.problems.append(Problem(f"語意包 {pkg}（{layer} 層）", f"「{term}」同時是 {names} 的名稱或同義詞（H-002 R6）"))
        self._check_replacements()
        self._check_rule_coverage()

    def _check_status(self, full: str, obj: Semantic, where: str):
        if obj.status == "deprecated" and not (obj.replaced_by or "").strip():
            self.problems.append(Problem(where, "停用（deprecated）的物件要寫 replaced_by"))
        if obj.status == "approved":
            for path, label in iter_gaps(obj):
                self.problems.append(Problem(where, f"已核可但「{label}」（{path}）還是空的"))

    def _check_codeset(self, full: str, obj, pkg: str):
        where = self._where(full)
        codes: dict[str, str] = {}
        seen: dict[str, str] = {}
        for v in obj.values:
            if v.code in codes:
                self.problems.append(Problem(where, f"代碼 {v.code} 重複（{codes[v.code]}、{v.label}）"))
            codes[v.code] = v.label
            for t in {norm_term(x) for x in [v.label, *v.aliases] if x.strip()}:
                if t in seen and seen[t] != v.code:
                    self.problems.append(Problem(where, f"「{t}」同時指向代碼 {seen[t]} 與 {v.code}"))
                seen[t] = v.code
                # 代碼值也是業務用語：和其他業務用語撞名要擋，但同一個代碼表內不重複計
                self.terms.setdefault((pkg, "business", t), set()).add(f"{full}={v.code}")

    def _check_replacements(self):
        for full, obj in self.objects.items():
            if not obj.replaced_by:
                continue
            target = self.resolve(obj.replaced_by, self.package_of(full))
            if not target:
                continue  # 不存在已在 _resolve 回報
            where = self._where(full)
            if target == full:
                self.problems.append(Problem(where, "replaced_by 不能指向自己"))
            elif self.objects[target].kind != obj.kind:
                self.problems.append(Problem(where, f"replaced_by 必須是同一種物件（{obj.kind}），「{obj.replaced_by}」是 {self.objects[target].kind}"))
            seen, cur = {full}, target
            while cur:
                if cur in seen:
                    self.problems.append(Problem(where, "replaced_by 形成循環"))
                    break
                seen.add(cur)
                nxt = self.objects[cur].replaced_by
                cur = self.resolve(nxt, self.package_of(cur)) if nxt else None

    def _check_rule_coverage(self):
        """受規則約束的物件，SQL 必須真的含有規則的條件（規則文字與 SQL 不會各說各話）。"""
        for full, obj in self.objects.items():
            if not obj.accepts_rules:
                continue
            sqls = [norm_sql(sql) for _, sql, _ in iter_executables(obj)]
            if not sqls:
                continue
            for rfull in self.rules_for(full):
                frags = [norm_sql(f) for f in self.objects[rfull].sql_any]
                if frags and not any(f in s for s in sqls for f in frags):
                    self.problems.append(Problem(self._where(full),
                                                 f"受規則 {rfull} 約束，但 SQL 裡沒有它要求的條件（{' 或 '.join(self.objects[rfull].sql_any)}）"))

    # ------------------------------------------------------------ 查詢

    def errors(self) -> list[Problem]:
        return [p for p in self.problems if p.level == "error"]

    def warnings(self) -> list[Problem]:
        out = [p for p in self.problems if p.level == "warning"]
        for full, obj in self.objects.items():
            if obj.status != "approved":
                continue
            for path, target, _ in self.refs.get(full, []):
                if path == "replaced_by":
                    continue
                st = self.objects[target].status
                if st != "approved":
                    out.append(Problem(full, f"已核可，但 {path} 用到的 {target} 是 {st}", "warning"))
        return out

    def gaps(self) -> list[Problem]:
        out = []
        for full, obj in self.objects.items():
            if obj.status == "draft":
                for path, label in iter_gaps(obj):
                    out.append(Problem(full, f"缺「{label}」（{path}）", "gap"))
        return out

    def find(self, term: str, pkg: str = "core") -> list[str]:
        """依名稱或同義詞找物件（含引用的語意包）。業務用語優先，其次語意型別、結構；
        同一個詞在不同語意包有不同意思時回傳全部候選。代碼值以「代碼表全名=代碼」表示。"""
        t = norm_term(term)
        out: list[str] = []
        for layer in ("business", "type", "schema"):
            for p in self.visible(pkg):
                for o in sorted(self.terms.get((p, layer, t), set())):
                    if o not in out:
                        out.append(o)
        return out

    def closure(self, full: str) -> list[str]:
        """沿參照（不含 replaced_by）遞迴走到的所有物件，包含自己；有循環也會停。"""
        if full not in self.objects:
            raise KeyError(f"沒有這個語意物件：{full}（請用全名，例如 core.revenue）")
        seen, todo = [full], [full]
        while todo:
            cur = todo.pop()
            if cur != full and self.objects[cur].kind == "rule":
                continue  # 規則的 applies_to 是掛載點，不是依賴；不從規則往外走
            for path, target, _ in self.refs.get(cur, []):
                if path == "replaced_by" or target in seen:
                    continue
                seen.append(target)
                todo.append(target)
        return seen

    def rules_for(self, full: str) -> list[str]:
        """適用於這個物件的共通規則：規則套用的目標，落在這個物件的參照閉包裡（含多層間接）。
        只有 accepts_rules 的物件會被套用；草稿與停用的規則不套用。"""
        obj = self.objects.get(full)
        if obj is None:
            raise KeyError(f"沒有這個語意物件：{full}（請用全名，例如 core.revenue）")
        if not obj.accepts_rules:
            return []
        reach = set(self.closure(full))
        out = []
        for rfull, robj in self.objects.items():
            if robj.kind != "rule" or robj.status != "approved":
                continue
            if rfull in reach:  # 直接寫在 uses 裡的規則
                out.append(rfull)
                continue
            targets = {self.resolve(a, self.package_of(rfull)) for a in robj.applies_to}
            if targets & reach:
                out.append(rfull)
        return out

    def impact(self, full: str, transitive: bool = False) -> list[tuple[str, str]]:
        """刪除或改名前看影響範圍：誰參照了它；transitive=True 時包含間接參照（H-002 R8）。"""
        if full not in self.objects:
            raise KeyError(f"沒有這個語意物件：{full}（請用全名，例如 core.revenue）")
        out = list(self.used_by.get(full, []))
        if transitive:
            seen = {full} | {u for u, _ in out}
            todo = [u for u, _ in out]
            while todo:
                cur = todo.pop()
                for u, path in self.used_by.get(cur, []):
                    if u not in seen:
                        seen.add(u)
                        out.append((u, f"間接（經 {cur}）"))
                        todo.append(u)
        return out

    def can_delete(self, full: str) -> tuple[bool, list[tuple[str, str]]]:
        """還有人參照就不能刪（H-002 R8）；回傳 (可否刪除, 擋住它的參照者)。"""
        users = [(u, p) for u, p in self.impact(full) if u != full]
        return (not users, users)

    def of_kind(self, kind: str) -> dict[str, Semantic]:
        if kind not in REGISTRY:
            raise KeyError(kind)
        return {k: v for k, v in self.objects.items() if v.kind == kind}
