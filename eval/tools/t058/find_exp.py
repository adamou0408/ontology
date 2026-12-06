"""找出會讓 sqlglot 指數回退的寫法：每個 (方言, 字, 分隔) 量 n=4、6、8 的 _advance 次數，成長倍數大的列出。
用法：python find_exp.py OUT.txt [dialects]；每例用 SIGALRM 限 2 秒（外層另有 timeout）。"""
import os
import re
import signal
import sys

sys.setrecursionlimit(10000)
import sqlglot
from sqlglot.dialects.dialect import Dialect, Dialects
from sqlglot.parser import Parser

cnt = [0]
orig = Parser._advance


def adv(self, times=1):
    cnt[0] += 1
    if cnt[0] > 3_000_000:
        raise TimeoutError
    orig(self, times)


Parser._advance = adv


class Alarm(Exception):
    pass


def _alarm(*_):
    raise Alarm


signal.signal(signal.SIGALRM, _alarm)


def steps(d, sql):
    cnt[0] = 0
    signal.alarm(2)
    try:
        sqlglot.parse(sql, read=d)
    except (Alarm, TimeoutError):
        return 10**9
    except Exception:  # noqa: BLE001
        pass
    finally:
        signal.alarm(0)
    return cnt[0]


def words():
    base = os.path.dirname(sqlglot.__file__)
    ws = set()
    for root, _, files in os.walk(base):
        for f in files:
            if f.endswith(".py"):
                ws |= set(re.findall(r'"([A-Za-z_][A-Za-z_0-9]{0,30})"', open(os.path.join(root, f)).read()))
    for d in Dialects:
        D = Dialect.get_or_raise(d.value)
        for k in [*D.tokenizer_class.KEYWORDS, *D.parser_class.FUNCTIONS, *D.parser_class.NO_PAREN_FUNCTION_PARSERS,
                  *D.parser_class.FUNCTION_PARSERS]:
            if isinstance(k, str) and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", k):
                ws.add(k)
    return sorted(ws)


SEPS = [" - ", ", ", " AND ", " = ", " * ", " || ", " ", " + ", " / ", " % ", " < ", " OR ", " IS ", " - - ", " -", "-", " ^ ", " & ", " | ", " :: ", "."]


def main():
    out = open(sys.argv[1], "a")
    dialects = sys.argv[2].split(",") if len(sys.argv) > 2 else ["postgres", "mysql", "", "tsql", "oracle", "sqlite"]
    ws = words()
    for d in dialects:
        dd = d or None
        for w in ws:
            for sep in SEPS:
                s = [steps(dd, "SELECT " + sep.join([w] * n)) for n in (6, 8, 10)]
                if s[2] >= 10**9 or (s[1] > 0 and s[2] / max(s[1], 1) > 2.5 and s[2] > 1500):
                    out.write(f"{d!r}\t{w}\t{sep!r}\t{s}\n")
                    out.flush()
    out.write("DONE\n")


if __name__ == "__main__":
    main()
