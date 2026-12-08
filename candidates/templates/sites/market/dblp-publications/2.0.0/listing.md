# DBLP 论文检索（显式偏移窗口）
填写 `query`、`last_offset`；可选 `first`（默认 0）、`hits`（默认 100）。发送的偏移为 first、first+hits、……，不超过最后一个起始偏移 last_offset。示例：first=0、hits=2、last_offset=2 会取 f=0 和 f=2；三条样例依次得到 A/B/C。
**本窗口不等于全部匹配结果**；last_offset=first 明确表示单批。此模板一次支持偏移 0–1000，每批 1–1000 项；超过范围的值不启动。不会因为一批足量就暗示已抓全；若要核查完整性，请将窗口与响应的 result.hits 总数及实际交付条数对照。不跟随论文外链。
