# 生命週期指南網頁

從 `docs/lifecycle-guide.md` 產生單頁 HTML（已發佈為 artifact「語意層生命週期指南」）。

    python3 docs/site/build.py docs/lifecycle-guide.md docs/site/index.html docs/site/tpl.html

首屏的四個領域數字寫在 `tpl.html` 的 `R` 陣列，改 md 的數字時一起改。
