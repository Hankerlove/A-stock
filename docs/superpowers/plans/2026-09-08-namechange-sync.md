# namechange 独立表同步 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 新增可断点续传、完成校验后原子启用的 namechange 独立表，并执行一次经用户授权的全量名称历史获取。

**Architecture:** TushareClient 提供有限速且安全的名称历史及代码枚举调用；专用同步模块负责候选代码、检查点与快照提交，SyncManager/CLI 只接入注册。独立 schema 校验供同步与 verify_data 复用，不改既有行情和 stock_basic。

**Tech Stack:** Python 3.11+、现有 astock Conda 环境、pandas、DuckDB、Parquet、Tushare/requests、pytest、Typer。

**Spec:** `docs/superpowers/specs/2026-09-08-namechange-sync-design.md`（用户在对话中批准并要求执行，本文记录执行细节）。

## Global Constraints

- 新增第 8 张本地数据表；不实现 ML、不修改既有行情、不覆盖 stock_basic、不提交或推送 Git。
- 原始字段固定为 `ts_code,name,start_date,end_date,ann_date,change_reason`。日期采用 YYYYMMDD 字符串，结束日期允许为空。
- 完全重复记录去重；同 `(ts_code,start_date)` 不同内容保留并登记，不静默选择最后一条。2026-09-08用户批准Task4调整：语义冲突不阻断原始采集，严格训练状态校验仍拒绝，详见更新spec。
- 使用 HTTPS、证书校验、超时，不输出 Token、不把认证信息写入暂存文件。
- 按股票请求全部名称历史，不加近 5 年公告日期过滤。
- os.replace 为唯一提交点，提交前失败不影响原正式文件；提交后摘要失败须明确已提交，并用 prepared 文件摘要在下次联网前恢复。不把空结果或未完成代码当作完成。
- 不把名称开始/结束日期纳入 daily/adj_factor 的交易日对齐或“完整可用日期”交集。
- 不自动调用除名称历史及代码枚举之外的远程服务。实现子代理仅使用临时目录和假网络；全量请求由主会话在测试及审查后发起。
- 当前分支 feature/quant。用户没有要求 worktree，不新建 worktree；无 Git 提交授权，所有变更保留为工作区改动。

---

## 执行变更记录：Task4（2026-09-08用户批准）

以下Task1/2是初版执行记录；其中“语义冲突阻断采集”的要求已被本节替代，其余安全及断点要求不变。

- [x] 分离inspect原始检查与strict validate：同键不同内容、重叠、非末条结束空、end早于start登记冲突；字段/非法日期/空响应继续阻断。
- [x] 原始六列完整保留，冲突JSON按raw parquet SHA256存入data/namechange_conflicts；先写报告再提交原始表，manifest关联质量摘要及报告路径。
- [x] 补冲突继续采集、旧断点恢复、非相邻区间重叠、报告一致性和失败保护测试；verify报告采集完成与训练可用的区别，更新README。
- [x] 测试审查通过后续拉现有同日断点，仅namechange；统计全市场冲突及主板影响，核对原7表不变。

执行结果：155项测试通过；5896代码/14199记录全量成功；3只股票9项冲突标记，原7表未变。详见 `docs/namechange-conflicts-2026-09-08.md`。

## 文件职责与接口

| 文件 | 变更与职责 |
|---|---|
| `src/astock/data/source/client.py` | 扩展安全的 `fetch_namechange(ts_code)` 与 `fetch_stock_basic_history(list_status, exchange)`，不破坏旧接口 |
| `src/astock/data/namechange.py` | 6字段常量、A股代码识别、纯函数规范化与区间校验 |
| `src/astock/data/sync/namechange.py` | `sync_namechange(client, store) -> int`，代码并集、速率、进度暂存、锁、校验、原子启用 |
| `src/astock/data/sync/manager.py` | 第8表注册及独立调用路径，返回既有 SyncResult |
| `src/astock/cli/data_cmd.py` | sync/status名单注册，失败非零退出，名称区间不当作最新交易日 |
| `tools/verify_data.py` | 独立名称历史校验，复用纯函数，保持已有行情口径 |
| `README.md`, `.claude/CLAUDE.md` | 更新8表、名称同步命令、断点与数据局限 |
| `tests/data/test_namechange.py`, `tests/data/test_namechange_sync.py` | schema及真实临时文件同步单测 |
| `tests/data/test_source.py`, `tests/data/test_sync.py` | 接口/注册回归 |
| `tests/cli/test_data_cmd.py`, `tests/tools/test_verify_data.py` | CLI失败语义、校验与旧表兼容 |

`tools/deduplicate.py` 不改：其 keep-last 会掩盖名称区间冲突；README 明确此工具目前不修复 namechange。

### Task 1: 安全接口、区间校验及可恢复的独立表同步

**Files:**
- Create: `src/astock/data/namechange.py`
- Create: `src/astock/data/sync/namechange.py`
- Create: `tests/data/test_namechange.py`
- Create: `tests/data/test_namechange_sync.py`
- Create: `tests/cli/test_data_cmd.py`
- Modify: `src/astock/data/source/client.py`
- Modify: `src/astock/data/sync/manager.py`
- Modify: `src/astock/cli/data_cmd.py`
- Modify: `tests/data/test_source.py`
- Modify: `tests/data/test_sync.py`

**Interfaces:**
- Consumes: 现有 `DataStore.data_dir`、`DataStore.conn`、`SyncResult(table, mode, rows, status, error)`，不调用既有非原子 replace。
- Produces: `NAMECHANGE_COLUMNS: tuple[str, ...]`；`is_a_share(ts_code: str) -> bool`；`validate_namechange(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]`（失败抛 StoreError）；`sync_namechange(client: TushareClient, store: DataStore) -> int`（失败抛 AStockError 子类，manager转换失败结果）。
- Produces: `TushareClient.fetch_namechange(ts_code: str) -> pd.DataFrame`、`TushareClient.fetch_stock_basic_history(list_status: str, exchange: str) -> pd.DataFrame`。

- [ ] **Step 1: 先写 schema 与真实临时文件失败测试。**

```python
import pandas as pd
import pytest
from astock.core.exceptions import StoreError
from astock.data.namechange import validate_namechange


def test_preserves_pre_st_history_and_nullable_end():
    raw = pd.DataFrame([
        dict(ts_code="000005.SZ", name="世纪星源", start_date="20080625",
             end_date="20210505", ann_date="20080624", change_reason="撤销ST"),
        dict(ts_code="000005.SZ", name="ST星源", start_date="20210506",
             end_date=None, ann_date="20210430", change_reason="ST"),
    ])
    result, warnings = validate_namechange(raw)
    assert result["name"].tolist() == ["世纪星源", "ST星源"]
    assert pd.isna(result.iloc[1]["end_date"])
    assert warnings == []


def test_conflicting_same_key_is_not_keep_last():
    raw = pd.DataFrame([
        dict(ts_code="000001.SZ", name="甲", start_date="20200101",
             end_date=None, ann_date="20191230", change_reason="改名"),
        dict(ts_code="000001.SZ", name="乙", start_date="20200101",
             end_date=None, ann_date="20191230", change_reason="改名"),
    ])
    with pytest.raises(StoreError):
        validate_namechange(raw)
```

同文件追加参数化用例：完全重复去重；非法日期20240230；缺name；end早于start；闭区间重叠；中间行end空；公告日期空/晚于生效日和区间间隙产生WARN。ts_code仅允许合法A股格式，拒绝路径字符。上海60/68、深圳00/30、北交所4/8/92号段保留，B股900/200剔除；符合后缀和6位数字约束。

同步用测试本地 DataStore + 假client（只替换网络边界）验证：L/D/P按SSE/SZSE/BSE枚举；本地daily中额外代码也被查询；不写stock_basic；失败前后旧正式parquet字节不变；重试仅拉未完成代码；空响应/坏schema/错误ts_code不能算完成；完整快照后下一次需刷新；重复进程锁拒绝；未知正式目录布局拒绝；被截断基础名单拒绝；T+日期探测和其他表依赖不调用。

- [ ] **Step 2: 跑新测试，确认因功能缺失失败。**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/data/test_namechange.py tests/data/test_namechange_sync.py tests/cli/test_data_cmd.py -q`
Expected: 新接口尚不存在或语义未实现导致失败，记录具体证据。

- [ ] **Step 3: 实现 schema、安全请求和同步。**

schema遵循6列，pandas StringDtype/空值规范化，不将"nan"作为日期；结果稳定按ts_code/start_date排序。非法/冲突抛StoreError并附至多5个代码样本，WARN按类别聚合。

新网络路径仅用于此次两类调用，不改旧接口请求行为。已安装SDK使用明文默认地址，不能直接调用它发送新请求。采用经过本会话验证的地址与协议：

```python
response = requests.post(
    f"https://api.waditu.com/dataapi/{api_name}",
    json={"api_name": api_name, "token": token,
          "params": params, "fields": fields},
    timeout=(10, 30), verify=True, allow_redirects=False,
)
```

`params`包含SDK使用的 `ts_type_name="https://api.waditu.com/dataapi"`。只允许固定的namechange/stock_basic接口名，不接受任意URL。验证HTTP状态、JSON结构、code、fields、items；截断及脱敏错误文本。权限/Token/IP/频控错误不自动重试或换出口，临时网络错误至多3次指数退避；按接口限速：stock_basic 每次真实请求至少间隔1.3秒（名单50次/分钟限额）；namechange 至少间隔0.4秒（沿用项目约150次/分钟的保守默认，低于2000积分通用200次/分钟额度）。出现接口专用限频错误立即停止并保留断点，不通过重试冲击额度。测试替换sleep不等待。

断点布局固定为 `data/_namechange_staging/`：manifest含version、as_of日期、目标代码、已完成集合/状态；每股一个检查点parquet；非同日断点可拒绝并要求显式新快照，而不能自动把多日记录混成当天快照。完成条目只有parquet原子写成功且schema验证后才能标记。目录锁使用linux fcntl，进程退出自动释放。名单从远程L/D/P的9种组合与本地股票代码并集生成；必需L名单整体为空报错，D/P允许单交易所空。若请求命中6000上限拒绝发布并说明须细分。不使用DataStore.load的动态SQL拼接传入任意数据；日期范围不参与。

每100个代码打印进度/缓存数，错误保留断点并报告未完成数；不把某股空历史视为成功。最终concatenate检查点再全表validate，用同目录临时文件启用正式固定文件：

```python
frame.to_parquet(temporary_path, index=False)
os.replace(temporary_path, final_path)
```

初次目标目录不存在已由主会话核实；后续仅允许本模块固定文件布局。正式表保持6列；coverage摘要在暂存manifest记录代码总数、记录数、警告、completed状态，不另加股票字段。

manager的 `namechange` 无依赖、date_col=None、sync_order放末尾；namechange路径不调 `_get_safe_today()`，inc/full均刷新完整快照但可续同一未完成任务。CLI显式失败exit1，status显示记录数而不把start_date当行情截止日期。既有7表调用保持兼容。

- [ ] **Step 4: 跑覆盖测试及回归。**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/data tests/cli/test_data_cmd.py -q`
Expected: PASS，外部网络全部由测试替身隔离。
Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest -q`
Expected: 原81测试及新增测试全部PASS。

- [ ] **Step 5: 自审工作区diff，报告结果，不提交。**

```bash
git diff --check
git diff --stat
```

将RED/GREEN命令与摘要、文件清单、接口细节写入任务报告。未获Git提交授权，不执行git add/commit。

### Task 2: 第8表校验、覆盖报告与文档

**Files:**
- Modify: `tools/verify_data.py`
- Modify: `tests/tools/test_verify_data.py`
- Modify: `README.md`
- Modify: `.claude/CLAUDE.md`

**Interfaces:**
- Consumes: `validate_namechange(df) -> (normalized_df, warnings)`，`is_a_share(ts_code)`，Task1正式快照/manifest布局。
- Produces: `verify(conn) -> bool` 保持签名及现有Reporter计数；新增独立namechange检查，缺表WARN但旧7表可验证，有表异常ERROR。

- [ ] **Step 1: 写失败测试。**

```python
def test_namechange_overlap_is_reported(tmp_path, monkeypatch, capsys):
    import duckdb
    import pandas as pd
    from tools.verify_data import verify
    _base_tables(tmp_path)
    _write_table(tmp_path, "namechange", pd.DataFrame([
        dict(ts_code="000001.SZ", name="甲", start_date="20200101",
             end_date="20210101", ann_date="20191231", change_reason="其他"),
        dict(ts_code="000001.SZ", name="乙", start_date="20201231",
             end_date=None, ann_date="20201230", change_reason="改名"),
    ]))
    monkeypatch.chdir(tmp_path)
    conn = duckdb.connect(":memory:")
    try:
        assert verify(conn) is False
    finally:
        conn.close()
    output = capsys.readouterr().out
    assert "namechange" in output
    assert "ERROR" in output
```

按现有 `_base_tables` 签名适配输入参数；补充候选键完全重复也被verify报错、坏字段日期、不完整代码覆盖WARN并包含代码样例、缺表WARN兼容、正常名称与行情完整可用日期互不影响。覆盖数据为本地 stock_basic/daily A股代码并集；若manifest存在报告完整任务目标计数和完成状态，不把本地并集当全部退市名单。

- [ ] **Step 2: 验证红灯。**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/tools/test_verify_data.py -q`
Expected: 新增namechange坏数据尚不报错导致FAIL。

- [ ] **Step 3: 实现独立校验接入和文档。**

verify TABLES增加 `"namechange": ("ts_code, start_date", None)`，但缺表逻辑需单独WARN。调用纯函数验证时要在规范化去重前统计原始主键重复，避免去重掩盖落盘重复。所有WARN/ERROR走既有Reporter。不要把namechange加入行情date/key交集；SQL只读参数化本地Parquet。

README新增以下使用内容，并说明无需重同步其他7表：

```bash
astock data sync --table namechange --mode full
astock data status
astock data query namechange --filter ts_code=000005.SZ --limit 20
python tools/verify_data.py
```

明确raw6列、一对多、inc仍全量快照刷新、同日失败续跑、成功后重新运行会新取数据、断点未知或过期如何保留并重新开始；以os.replace为提交点，提交前失败旧表不变，提交后摘要失败明确已提交且下次联网前通过prepared/hash恢复；不要承诺所有时刻的终止均不改变正式表，也不要给未经实现的flag。说明不因当前ST删除历史、end空不表示未退市、全量成功不保证上游完整、旧deduplicate不处理此表。`.claude/CLAUDE.md`更新8表列表/边界，不改非相关项目规范。

- [ ] **Step 4: 测试与审查。**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/tools/test_verify_data.py -q`
Expected: PASS。
Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest -q`
Expected: PASS。

- [ ] **Step 5: 报告变更，不提交。**

```bash
git diff --check
git diff --stat
```

### Task 3: 审查后执行授权全量获取与本地验证

**Files:**
- Create at runtime: `data/namechange/namechange.parquet`
- Create at runtime: `data/_namechange_staging/` 下不含凭证的检查点与审计摘要
- No modifications: 既有7表parquet

**Interfaces:**
- Consumes: Task1同步命令、Task2校验；主会话才使用当前token，代理不联网。
- Produces: 真实同步行数/代码数、WARN/ERROR分类、进度与完整快照状态。

- [ ] **Step 1: 独立审查完整工作区diff，处理重要问题；记录全测试与git diff --check结果。**
- [ ] **Step 2: 记录既有7表文件名/大小/mtime摘要和namechange目标布局，运行只读status。**

```bash
/home/hongao/miniconda3/envs/astock/bin/astock data status
```

- [ ] **Step 3: 仅发起此表全量同步，后台运行并等待完成通知。**

```bash
/home/hongao/miniconda3/envs/astock/bin/astock data sync --table namechange --mode full
```

失败后先核对错误原因和检查点；仅临时错误可按已有授权续跑，IP/权限阻断报告而不绕过。不得静默放宽schema以换取成功。

- [ ] **Step 4: 验证正式表6字段、主键、完整manifest以及覆盖；复核7表摘要未变。**

```bash
/home/hongao/miniconda3/envs/astock/bin/python tools/verify_data.py
```

- [ ] **Step 5: 汇报同步/校验checklist、明确旧数据WARN与新表问题、行数与代码数，不夸称无幸存者偏差；不自动推进ML训练或其他表补数。**

## 自审

- Task1实现用户批准的独立表、6字段、全历史和不覆盖旧表；Task2负责第8表检验与README；Task3仅执行已授权的获取与验证。
- 共享接口集中于Task1产生、Task2消费；namechange既不是交易日表也不依赖行情安全截止日期。
- 不采用默认DataStore.save(replace)，防止旧文件先删除后写失败；不使用未经TLS保护的SDK默认网络路径。
- 全量名单包含远程L/D/P但不写stock_basic，避免破坏现有策略与同步的当前名单假设。
