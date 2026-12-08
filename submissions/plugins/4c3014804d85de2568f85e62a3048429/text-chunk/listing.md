# text-chunk · 1.0.2

一对多分段在 processor.process 上进行，不注册不支持多行输出的逐条转换器。输入 JSON 对象数组或 items 数组，options.field 指定文本字段。

分块保留原文半开区间 [start, end)。若重叠会从代码围栏中段开始，则缩短这一处重叠；一整个长代码块可超过 size，不产生只有收尾标记的碎片。
