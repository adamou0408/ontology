"""語意物件的元模型：每一種語意物件只在這裡定義一次（SSOT）。

新增一種物件 = 新增一個類別並加上 @entity。存放位置、驗證、參照檢查、空格清單
都會自動跟上（見 meta.py 與 store.py）。
"""
from __future__ import annotations

from typing import Annotated, Literal

from annotated_types import MinLen
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from .meta import Example, Ref, Semantic, Sensitivity, content_hash, entity, executable, gap


@entity("source", layer="schema")
class Source(Semantic):
    """一個原生系統：資料庫或 API。連線字串不寫在語意裡，只寫環境變數名稱。"""
    type: Literal["database", "api"]
    dialect: str = ""                       # postgresql / sqlite / mssql / openapi …
    url_env: str = ""                       # 正式連線字串所在的環境變數
    # 受控計算用的連線（D-065，T-022）：較高權限的資料庫角色，只給 compute 跑已核可指標的 SQL；
    # query／fanout／profile 一律用 url_env 的受限角色。沒寫就沿用 url_env
    compute_url_env: str = ""
    # 讀到機密欄位的指標，受細粒度限制的身分（business 等）分組後某組明細列數少於這個數 → 該組指標值回 ***（D-070）
    min_group_rows: int = Field(default=3, ge=1)
    dev_url: str = ""                       # 開發用連線，可用相對路徑
    refreshed: str = ""                     # 資料新鮮度說明，例如「每天 02:00 從來源系統同步」


@entity("semantic_type", folder="types", layer="type")
class SemanticType(Semantic):
    """語意型別：跨表、跨系統都是同一種東西的值。函式之間靠它串接（H-003 R1）。"""
    base: Literal["string", "number", "date", "boolean"] = "string"
    format: str = ""                        # 例如 'YYYYMMDD'
    examples: list[str] = []


class CodeValue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    label: str
    aliases: list[str] = []
    description: str = ""


@entity("codeset")
class CodeSet(Semantic):
    """代碼對照（H-001 R2）。代碼值也可以有同義詞。"""
    values: list[CodeValue] = gap("代碼值與意思")


@entity("table", accepts_rules=True, layer="schema")
class Table(Semantic):
    source: Ref["source"]
    physical: str                           # 實體表名，例如 COPTC
    grain: str = gap("一列代表什麼", default="")
    keys: list[str] = []


@entity("field", accepts_rules=True, layer="schema")
class Field(Semantic):
    table: Ref["table"]
    column: str                             # 實體欄位名，例如 TC003
    meaning: str = gap("欄位的業務意思", default="")
    semantic_type: Ref["semantic_type"] | None = None
    codeset: Ref["codeset"] | None = None
    format: str = ""
    sensitivity: Sensitivity = "internal"
    # row＝每列幾乎唯一的細粒度欄位（單號、序號…；D-065）：business 角色對讀到機密欄位的指標不能依它分組／篩選。
    # 表的主鍵欄不用寫，自動算細粒度
    grain: Literal["", "row"] = ""


@entity("relation", layer="schema")
class Relation(Semantic):
    """關聯路徑。同一個詞有多條路徑時，寫明什麼情況走這條（H-001 R5）。"""
    from_fields: list[Ref["field"]]
    to_fields: list[Ref["field"]]
    cardinality: Literal["1-1", "1-n", "n-1", "n-n"] = "n-1"
    use_when: str = gap("什麼情況走這條路徑", default="")


@entity("concept", accepts_rules=True)
class Concept(Semantic):
    """業務用語（非數值）：一群符合條件的對象，例如「有效會員」「逾期未還」。"""
    source: Ref["source"] | None = None
    definition: str = gap("定義", default="")
    not_: list[str] = gap("不是什麼")
    sql: str = executable(default="")       # 回傳符合這個概念的對象
    uses: list[Ref["*"]] = []
    examples: list[Example] = gap("正反例")


class Output(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column: str
    type: Ref["semantic_type"] | None = None
    description: str = ""


class Shift(BaseModel):
    """衍生指標的項取哪一期（T-081-3）：只能寫一個鍵，值 -60～-1（驗證在 derived.py）。"""
    model_config = ConfigDict(extra="forbid")
    years: StrictInt | None = None
    quarters: StrictInt | None = None
    months: StrictInt | None = None


class Term(BaseModel):
    """衍生指標的一個項：一個已核可指標＋期間位移（不寫＝本期）。"""
    model_config = ConfigDict(extra="forbid")
    name: str
    metric: Ref["metric"]
    shift: Shift | None = None


class Derived(BaseModel):
    """衍生指標（T-081-3）：用哪幾個指標（terms）、怎麼加減乘除（formula）；伺服器組 SQL，不寫 sql。"""
    model_config = ConfigDict(extra="forbid")
    terms: list[Term]
    formula: str


@entity("metric", accepts_rules=True)
class Metric(Semantic):
    """可計算的指標。sql 回傳「每筆貢獻一列」的明細，彙總方式寫在 aggregate。"""
    source: Ref["source"]
    definition: str = gap("定義（口徑）", default="")
    not_: list[str] = gap("不是什麼")
    sql: str = executable(default="", required_for_approval=True)
    value_column: str = "value"
    aggregate: Literal["sum", "count", "count_distinct", "avg", "ratio"] = "sum"
    time_field: Ref["field"] | None = None
    # D-037（compute 用）：宣告 sql 的輸出欄與語意型別。時間欄＝型別與 time_field 相同的欄；鍵欄＝型別可接到某表主鍵的欄；
    # 度量欄＝value_column。沒寫時退回慣例（時間欄 doc_date、欄名等於語意型別 id 的欄是鍵欄）。
    outputs: list[Output] = []
    # snapshot＝存量（餘額類）：compute 不跨期間加總（不依時間分組、不做期間比較）；給 period 時取期末的存量（D-064）
    # per_period＝跨期不可加的流量（流失家數、新客數…）：每個 period_grain 桶位各自成立，跨多個桶位相加會失真，
    #   compute 拒絕跨多個桶位的 period（沒有依同粒度或更細的時間分組時）與更粗的時間分組（D-064）
    additivity: Literal["additive", "snapshot", "per_period"] = "additive"
    period_grain: Literal["day", "month", "quarter", "year"] = "month"   # per_period 指標的粒度（其他 additivity 不用）
    # 實體快照表（T-022）：time_field 的實體欄本身就是快照日（每個快照日一整份存量）。宣告後 snapshot 指標給 period 時
    # 只取期間內最後一個快照日，多期不相加；要與 time_field 相同（沒寫 time_field 時當成 time_field）
    snapshot_field: Ref["field"] | None = None
    # 存量型給 period 時的算法（T-043）：as_of＝時間欄是事件日、sql 用 :as_of 算期末存量（期末求值，不依時間欄篩列）；
    # event＝依期間篩事件日（目前的餘額）；last＝時間欄是快照日，只取期間內最後一個。存量型必填（D-104、T-053；
    # 寫了 snapshot_field 等於 last）：沒寫時 compute 拒絕、propose／update／approve 擋下，附上從 sql 推斷的建議（只當建議）
    snapshot_mode: Literal["", "as_of", "event", "last"] = ""
    # 衍生指標（T-081-3）：寫了就不寫 sql（核可前也不要求 sql），格式規則見 derived.py
    derived: Derived | None = None
    uses: list[Ref["*"]] = []
    examples: list[Example] = gap("正反例")


@entity("rule")
class Rule(Semantic):
    """共通規則：寫一次，自動附到 applies_to 列出的物件與用到它們的物件（H-002 R3）。"""
    statement: str
    applies_to: list[Ref["*"]] = gap("套用到哪些物件")
    condition_sql: str = ""                 # 機器可套用的條件（P1 query 會用）
    sql_any: list[str] = []                 # 受這條規則約束的 SQL 必須至少含其中一段（fly check 會驗證）


class Param(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    type: Ref["semantic_type"]
    description: str = ""


@entity("function", accepts_rules=True)
class Function(Semantic):
    """函式池裡的一個參數化 SQL。參數一律是一組值（:name 會依方言展開）。"""
    source: Ref["source"]
    params: list[Param]
    outputs: list[Output] = gap("輸出欄位與語意型別")
    sql: str = executable()


@entity("action")
class Action(Semantic):
    """可對原生系統做的事。讀由 MCP 執行；寫要人確認（D-009、architecture 3.6）。"""
    executor: Literal["sql", "http", "human"]
    side_effect: Literal["read", "write"]
    function: Ref["function"] | None = None
    endpoint: str = ""
    source: Ref["source"] | None = None


@entity("shortcut")
class Shortcut(Semantic):
    """常用組合存成的捷徑（H-004 R2），例如「週報」。"""
    steps: list[str] = gap("要執行的問題或函式")
    uses: list[Ref["*"]] = []


@entity("document")
class Document(Semantic):
    """一份文件：SOP、指標定義書、規格書。是語意物件（可被 basis 引用），也是語意來源（收集器讀它）。
    檔案放在語意包的 docs/ 資料夾；sha256 在 check 時重算，不符代表文件改版，引用它的物件要重新核對。"""
    path: str                               # 相對於語意包，例如 docs/collection_sop.md
    version: str = ""
    owner: str = ""
    sha256: str = content_hash("path")


@entity("question", layer="question")
class Question(Semantic):
    """語意包驗收題（T-081-4）：analyst 提案、steward（非作者）核可後才進核可關卡與 evaluate 分數。
    不進任何同義詞層，search／context 不回傳（DQ-R5）；gold／naive 提案時在受限連線驗證可執行（DQ-R6）。
    source 可省略：語意包只看得到一個 Source 時用它（同題目檔）；多 Source 的包要寫。"""
    source: Ref["source"] | None = None
    question: str
    uses: Annotated[list[Ref["*"]], MinLen(1)]
    gold: str = executable()
    naive: str = executable()
    expect: str | int | float | list | None = None    # 格式同題目檔（docs/semantic-guide.md 第 5 節）
    compute: dict | None = None                         # 作答呼叫（T-081-7）
