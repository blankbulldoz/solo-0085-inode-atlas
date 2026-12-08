# 盘迹

盘迹把 POSIX 文件系统的目录用量、inode 硬链接与清理试算集中到一个本地浏览器工作台。采集端只读取元数据。分析端用 SQLite 保存可跨机器传递的不可变采集证据。

## 启动

使用 Python 3.11 或更新版本，工作台和采集器已在 macOS 验证。采集器需要支持 `dir_fd`、`O_NOFOLLOW` 和 `st_blocks` 的 POSIX 文件系统与 Python 运行环境。工作台使用 Python 标准库和原生 HTML、CSS、JavaScript。

```sh
python3 -m inodeatlas serve
```

打开 `http://127.0.0.1:8768`，点击「载入演示」。选择 `staging` 可查看链接，勾选 `staging` 与 `retained` 可联立试算，页面底部可比较两份演示证据。默认历史文件为 `.inode-atlas/captures.sqlite3`，也可用 `--catalog` 单独指定。

## 采集与传递

用稳定且足以区分机器与挂载来源的 `--source` 标识重复采集同一个根。将输出放在采集范围之外。

```sh
python3 -m inodeatlas collect /path/to/storage-root --source node-a --limit 20000 --depth 96 > /tmp/atlas-capture.json
python3 -m inodeatlas ingest /tmp/atlas-capture.json
```

也可通过「导入 JSON」收取清单。需要交接整份传递证据时使用「导出采集」。只想复核某目录的度量、链接归因和缺口，可下载「范围审阅单」。采集不读取文件内容，外部设备和符号链接不向下遍历。

| 口径 | 含义 |
| --- | --- |
| 逐路径逻辑量 | 同一文件有多个目录项时，各路径分别累计逻辑长度。 |
| 已观测分配量 | 同一设备的同一 inode 去重，取该组观测到的最小 `st_blocks × 512`。 |
| 排他候选量 | 同组链接全选、链接数可对齐、元数据一致且所选范围无阻断缺口时累计。 |

目录分配、跨设备条目、符号链接和其他特殊条目不计入普通文件用量。实际卷释放可能受到打开引用、地址共享和保留快照影响。并发写入的采集是带时间窗的观察，相关缺口会在试算和差分中明示。证据可能包含敏感路径。

## 核验

```sh
python3 -m compileall -q inodeatlas
python3 -m inodeatlas.verify all
python3 -m unittest discover -s tests -t .
```

核验命令从临时目录和本机端口启动生产入口，输出可观察的字节、集合和状态。`tests` 内的验收用例在同一入口上重放相邻范围试算，并对照起点基线逐项比较候选量、组归属、原始名字与阻断原因；请求级时延用例在同机、同一证据、同样预热后比较两版完整响应的中位耗时。

工作台按冻结采集编号复用已解析的清单：采集正文以规范摘要登记且不可覆盖，同一编号始终对应同一份目录证据，因此复用的只是译码与拓扑校验结果。选区校验、归并与试算仍按每次请求重新计算，选区变化不会沿用上一次的条件。缓存仅保留少量最近使用的采集，服务重启后的首次试算直接重新解析。

[产品与数据规格](PROJECT_SPEC.md)
