# Crossref 学术文献元数据

按关键词查询 `https://api.crossref.org/works` 的第一页。每项作品输出一行，而不是把整个响应写成一行；一次最多 100 项，不进行游标翻页，也不下载正文。

## 字段怎么读

- `doi`、`title`、`type`、`url` 对应作品的 DOI、首个作品标题、类型和登记链接。期刊名不会充当缺失的作品标题。
- `authors` 是原始作者对象数组，保留来源的顺序；`publisher` 是出版者。
- `published` 保留日期分量（如 `[2024, 4]`）；优先使用 `published`，缺失时依次尝试线上、纸本出版日期。只有年份时不会补出月日。
- `license` 是来源登记的第一条 `license[].URL`，不是涵盖所有版本的通行许可。缺失字段在原始记录中省略；没有许可链接不等于作品可自由再利用。

## 参数与范围

填写检索词 `query` 和愿意发送给 Crossref 的联系邮箱 `contact_email`；该邮箱会作为 `mailto` 查询参数发送。无需 API 密钥。模板设置单并发、1 秒请求间隔并遵守 robots；线上运行仍应遵守 [Crossref REST API 使用说明](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)。配置启用 JSONL、CSV、XLSX；结构化字段以 JSONL 最易保留。

## 不联网试读

在支持样本试读的客户端安装已验签版本后，可在模板市场试读两项**合成**作品：第一项有备选标题和多个许可条目，第二项没有许可并只提供精确到年的线上出版日期。试读验证提取结果，不验证线上端点、配额或搜索覆盖率。
