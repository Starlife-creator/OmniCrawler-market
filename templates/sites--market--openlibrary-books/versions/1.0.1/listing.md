# Open Library 图书

通过 Open Library 主题 API 采集作品书名、作者、出版年和源数据提供的封面标识。

## 参数

- `subject`：主题（英文小写，如 science_fiction）
- `limit`：每页条数

主题参数填写目录中的主题标识，例如 science_fiction。每条记录对应一个作品，版本级 ISBN 不属于此主题接口的交付范围。封面标识可能为空。

## 离线样例

每行对应一个作品，原样保留 works[] 中的封面标识。版本级 ISBN 需另查版本接口。

样例使用合成数据，可安装后离线试跑。
