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

采集只读元数据。若采集的是一次只读快照，可加 `--snapshot 快照标识` 把共同快照身份写入格式 2 证据（不带该参数时仍生成格式 1，可正常导入与联立）。

也可通过「导入 JSON」收取清单。需要交接整份传递证据时使用「导出采集」。只想复核某目录的度量、链接归因和缺口，可下载「范围审阅单」。采集不读取文件内容，外部设备和符号链接不向下遍历。

## 跨分区联合试算

大卷的同一快照常由两班分别采集 `stage` 与 `hold` 两个挂接范围。同一文件的两个硬链接分落两边时，单份采集都会显示未闭合的链接数。把两份已存档分区按共同快照标识与挂接范围联立，可得到与同一次快照全根采集同口径的试算：

```sh
# 1) 两个分区分别真实采集（各自根目录就是挂接范围本身）
python3 -m inodeatlas collect /vol/snap/stage --source shift-stage --snapshot snap-20261208 > /tmp/stage.json
python3 -m inodeatlas collect /vol/snap/hold  --source shift-hold  --snapshot snap-20261208 > /tmp/hold.json
# 2) 登记到同一目录数据库（不可变证据，相同清单同一编号）
python3 -m inodeatlas ingest /tmp/stage.json --catalog .inode-atlas/captures.sqlite3
python3 -m inodeatlas ingest /tmp/hold.json  --catalog .inode-atlas/captures.sqlite3
# 3) 联立：--part 为「采集编号:统一快照根下的挂接路径」，恰好两份
python3 -m inodeatlas joint --catalog .inode-atlas/captures.sqlite3 --snapshot snap-20261208 \
  --part <stage-capture-id>:stage --part <hold-capture-id>:hold > /tmp/joint.json
# 重开冻结的联合单（不重新读取源采集、不访问原卷）
python3 -m inodeatlas joint --catalog .inode-atlas/captures.sqlite3 --get <joint-id>
```

工作台「跨分区联合试算」面板提供同样的操作，并把每个统一名字标注到原采集编号与「原始证据」下载入口。HTTP 入口为 `POST /api/joint`（请求体 `{"snapshot": "...", "parts": [{"id": "...", "mount": "stage"}, {"id": "...", "mount": "hold"}]}`）、`GET /api/joint?id=<联合单编号>`、`GET /api/joints` 与 `GET /api/joint-receipt?id=...`；`/api/reconcile` 为同义别名。

联合单是冻结证据：编号由规范结果摘要决定，后续窗口导入同路径新快照不会改变已生成的联合单；重开后两个源采集身份仍可经 `/api/evidence?id=<源采集编号>` 独立复查。证据不足时结果为 `blocked` 且 `cleanable=false`，`blocker_codes` 标明类别：

| 阻断码 | 含义 | 典型触发 |
| --- | --- | --- |
| `snapshot_mismatch` | 快照身份不一致 | 其中一份换成相同路径的另一快照（采集绑定的 `snapshot` 与请求共同标识不符） |
| `coverage_gap` | 采集覆盖缺口 | 分区采集带 `depth_limit`、`entry_limit`、`unreadable` 等相交阻断缺口 |
| `observation_conflict` | 观测事实冲突 | 相同覆盖路径或同一 inode 组的块数/链接数/时间等事实互相矛盾 |
| `device_mismatch` | 挂接设备不一致 | 两份分区根设备不同，跨区硬链接无法在同一卷归并 |

健康联立时，跨区硬链接组的两个统一名字分别溯源到两份原采集，同组分配量按 `(设备, inode)` 去重只计一次；单独稀疏文件仍按 `st_blocks × 512` 计已观测分配，指向另一分区的符号链接只作条目保留、不下钻不计量。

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
python3 -m inodeatlas.verify joint   # 跨分区联合试算的临时目录端到端复核
```

核验命令从临时目录和本机端口启动生产入口，输出可观察的字节、集合和状态。`verify joint` 会真实构造跨区硬链接、稀疏文件与跨分区符号链接，跑两份分区采集与全根 oracle，并演练另一快照替换、深度缺口、冲突观测、并发导入与联合单重开。基线自动化测试延期建设。

[产品与数据规格](PROJECT_SPEC.md)
