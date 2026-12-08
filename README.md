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

## 归档副本验收

两份归档副本可能来自不同根目录、不同设备，inode 编号和本地块数都不能直接对齐，只有根下的相对名字是共同坐标。`accept` 命令按相对名字比对两份采集的硬链接共享关系，每组异常都携带具体相对名字，并把真实分配差异与共享关系变化分别交待：

```sh
python3 -m inodeatlas accept 原件采集.json 副本采集.json
# 已导入目录库后，也可按采集编号验收
python3 -m inodeatlas accept <左编号> <右编号> --catalog .inode-atlas/captures.sqlite3
```

| 结论 | 含义 |
| --- | --- |
| `preserved` | 可比较名字的共享分组在两份采集中完全一致 |
| `changed` | 存在被拆开（一组变多组）或合错（多组并一组）的名字，逐条给出相对名字 |
| `incomplete` | 有确定缺失、类型互换，或阻断缺口导致证据不足，确定差异与证据不足分开列出 |

- 同组名字在副本拆成多组报 `split`，独立文件在副本合到同一组报 `merged`，仍共享的名字计入 `preserved_groups`。
- `allocated_bytes.from_sharing_changes` 只汇总共享关系变化连通块的分配差额；块数等本地事实差异进入 `from_other_facts`，两者之和恒等于总 `delta`。逻辑长度总量单列并标注是否相等。
- 阻断缺口覆盖的名字归入 `insufficient_evidence` 并携带缺口见证；设备边界不是阻断缺口，跨设备名字登记在 `boundary_names`，仍属确定判断。
- 一次验收对每份采集原件最多整读一次；结论绑定两个采集身份，重复以原身份打开得到相同判断。工作台入口为 `POST /api/acceptance`，正文为 `{"left": 编号, "right": 编号}`。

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
```

核验命令从临时目录和本机端口启动生产入口，输出可观察的字节、集合和状态。基线自动化测试延期建设。

[产品与数据规格](PROJECT_SPEC.md)
