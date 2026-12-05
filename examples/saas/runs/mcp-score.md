# SaaS（PG saas_mock）經 MCP 作答計分

作答者只經 MCP（強模型、C4：先 compute，表達不了才 query）；計分 `score_rows.py`（整組列多重集合、相對誤差 0.5%）。

| 題組 | 沒有語意（baseline） | 經 MCP（專家審核後） | 路徑 |
| --- | --- | --- | --- |
| b1 S01–S20（建置與專家看過題意） | 0/20 | **20/20** | compute 18、自由 SQL 2 |
| b2 S21–S30（未見題） | — | **嚴格 6/10，數值全對 10/10** | compute 5、compute＋一步 3、自由 SQL 2 |

b2 嚴格判錯的 4 題，數值都對，差在格式：

| 題 | gold | 作答 | 差異 |
| --- | --- | --- | --- |
| S22 帳齡 | `0_current`…`4_90+` | `current`…`90+` | 標籤前綴 |
| S23 新客留存 | (113, 88.50) | (88.5)，note 有 113 | 少一欄分母 |
| S29 退款＋爭議占收款 | 0.312 | 0.31（未四捨五入 0.3119） | 小數位 |
| S30 方案席次 | `enterprise`、`legacy` | `Enterprise`、`Pro (legacy)` | 標籤寫法 |

觀察：季流失不再把月相加（照規則 multi_month_period_compare 比季初季末，71 家）；沒有誤遮罩（只有 billing_email 是敏感欄）。
