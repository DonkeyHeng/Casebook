# 安装与试用说明(给拿到本项目的同学)

> **面向使用者**：本文只讲怎么装、怎么启动、怎么排错，不需要读代码；实现细节与维护约定见 [docs/README.md](README.md) 第二张表。

> 这份文档写给**第一次用、不写代码**的人:从零开始装到能在浏览器里看到自己的 Aspen 模型。
> 全程都是复制粘贴,不需要编译器、不需要 Node、不需要动系统设置。
>
> 不想看 markdown 的话:下载包里根目录有一份纯文本的 **`安装说明.txt`**,内容一样,记事本就能看。
>
> 只想看看界面、手头没有 Aspen?跳到 **§6 没有 Aspen 也能先看界面**。
> 想知道管路选型要额外准备什么,见 **§7**。

## 0. 一句话版本

```bash
git clone https://github.com/DonkeyHeng/Casebook.git
cd Casebook
python -m pip install -r requirements.txt
python -m app.api          # 浏览器会自动打开 http://127.0.0.1:8000
```

然后**在 Aspen Plus 里打开你的 `.apw` 并算完**,回到网页点左上角「读取当前工况」。

下面是把每一步拆开、加上校验与排错的长版本。

## 1. 先决条件

| 项 | 要求 | 怎么确认 |
| --- | --- | --- |
| 系统 | **Windows 10 / 11**(唯一支持平台,Aspen 的 COM 只有 Windows 有) | 桌面上能看到「此电脑」 |
| Aspen Plus | **实时 COM 读取**需自备正版许可证（V15 实测，兼容 V11 / V12.1+ 常见节点布局）；导入离线文件与载入示例工况无需运行 Aspen | 实时读取时能正常打开 `.apw` 并算完一次 |
| Python | **3.13 及以上**(本机实测 3.15；免安装版不需要) | 命令行里 `python --version` |
| 依赖 | 以 `requirements.txt` 为准：核心运行库为 `pywin32`、`openpyxl`、`python-docx` | 见 §3 |
| 权限 | 能装 Python、能在自己的用户目录写文件(不需要管理员) | —— |
| 会话 | **真实桌面会话**:远程桌面/服务会话里看不到 Aspen 的 COM 对象 | —— |

> 本项目**只读** Aspen:不调用 Run / Reinit,也不会保存你的模型。
> 但它必须和 Aspen **同一权限**运行 —— 如果 Aspen 是"以管理员身份运行",本工具也要。

## 2. 拿到项目文件(三选一)

### 2.1 Windows 包(给不装 Python 的同学,推荐)

1. 打开 <https://github.com/DonkeyHeng/Casebook/releases>
2. 下载 `Casebook-windows-x64.zip`（大小与 SHA-256 以 Release 说明的资产校验表为准）
3. 解压到一个**路径里没有空格、不要放 OneDrive 同步盘**的地方,比如 `D:\Casebook`
   - 解压后是一个 `Casebook` 文件夹:里面是 `Casebook-Desktop.exe`、`_internal\`、
     `安装说明.txt`、`LICENSE` —— 整个文件夹一起留着,别只把 exe 拖出来
4. 双击 `Casebook-Desktop.exe`:**自带窗口**(WebView2),不弹黑窗、不打开浏览器
   - 不用装 Python、不用 pip、不用改系统设置
   - 依赖系统的 WebView2 运行时 —— Windows 10/11 装过 Edge 就自带;真缺时窗口会提示
   - 首次启动若被杀软拦,选"允许";本地服务只监听本机 `127.0.0.1`,不主动上传工况数据
   - 没有 Aspen 想先看界面:首页提示「还没有工况」时点卡片里的 **「载入示例工况(无需 Aspen)」**
     (会替换当前工况库，原库先备份成 `cases.db.bak`)
5. 怎么停:直接关窗口;或点左下角「退出」,确认后窗口直接关闭(后台服务跟着停)

> 数据都放在 `Casebook` 文件夹里的 `data\`:工况库 `data\cases.db`、日志 `data\desktop.log`、
> 导出文件 `data\exports\`。想和源码版共用一份数据,启动时加
> `--data-dir "D:\Casebook-Source\data"`（请换成源码目录的实际路径）。

### 2.2 源码压缩包(有 Python 的同学)

1. 打开 <https://github.com/DonkeyHeng/Casebook/releases>
2. 下载名为 `Casebook-<版本号>.zip` 的源码资产（例如 `Casebook-1.13.0.zip`；不要与 Windows 自动附带的 `Source code (zip)` 混淆）
3. 解压到一个**路径里没有空格、不要放 OneDrive 同步盘**的地方,比如 `D:\Casebook`
   - 解压后是一个 `Casebook` 文件夹,根目录能看到 `start.cmd`、`requirements.txt`、
     `安装说明.txt`、`app`
   - 只给开发者的 `AGENTS.md`、`.github/`(贡献指南、安全策略)与 `model/`、
     `standards/` 等占位目录**不在包里**(见 `.gitattributes` 的 `export-ignore`)

> 压缩包里**没有** Aspen 模型、**没有**标准 PDF 原文、**没有**你自己的本地工况库(`data/cases.db`);
> 它附带一份示例工况库 `samples/case-23-error.db`,用来离线看界面(见 §6)。

### 2.3 git clone(要跟着更新的人)

```bash
git clone https://github.com/DonkeyHeng/Casebook.git
cd Casebook
```

以后更新就是 `git pull`。

## 3. 装 Python 与依赖

### 3.1 装 Python

到 <https://www.python.org/downloads/windows/> 下载 **Python 3.13 或更新的 64 位安装包**,
安装第一屏**务必勾上 `Add python.exe to PATH`**,然后一路下一步。

装完**新开一个**命令行窗口验证:

```bash
python --version          # 应该显示 Python 3.13.x 或更高
python -m pip --version   # 应该显示 pip 版本
```

> **坑**:如果输入 `python` 弹出的是微软应用商店,说明系统里那个"应用执行别名"占了位置。
> 要么到「设置 → 应用 → 高级应用设置 → 应用执行别名」把 `python.exe` / `python3.exe` 关掉,
> 要么用 `py -3 --version`(项目里的 `start.cmd` 会自动退回到 `py -3`)。

### 3.2 装依赖

在**项目文件夹里**(能看到 `requirements.txt` 的那一层)执行:

```bash
python -m pip install -r requirements.txt
```

`requirements.txt` 会安装核心运行库 `pywin32`（读写 Aspen 的 COM 接口）、`openpyxl`（读写 Excel）和 `python-docx`（导出 Word 报告），以及页面巡检辅助库 `websocket-client`。

国内网络慢的话加上清华镜像,下载更快:

```bash
python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

不放心可以验证一下(两行都不报错即可):

```bash
python -c "import win32com.client, openpyxl; print('依赖就绪')"
```

> **坑**:如果之后运行时报 `ModuleNotFoundError: No module named 'win32com'`,
> 多半是「装依赖的 Python」和「运行项目的 Python」不是同一个。用
> `python -m pip show pywin32` 和 `where python` 对照一下路径。

## 4. 启动

> 用的是 **Windows 包(exe)** 的话,第 2.1 节的"双击 exe"就是这一步;
> 常用命令行参数对 exe 同样适用,只是把 `python -m app.api` 换成 `.\Casebook-Desktop.exe`
>（Release 的桌面包入口是 `Casebook-Desktop.exe`，不是早期浏览器版的 `Casebook.exe`）。

### 4.1 双击 `start.cmd`(最省事)

它会依次检查 Python、检查依赖、启动服务,并自动打开浏览器;
保持那个黑色窗口开着,关掉窗口服务就停了。

### 4.2 命令行启动(要看报错时用这个)

```bash
python -m app.api
```

看到 `127.0.0.1:8000` 字样就说明起来了,浏览器没自动开就手动访问 <http://127.0.0.1:8000>。

常用参数:

```bash
python -m app.api --port 8001            # 8000 被占用时换端口
python -m app.api --no-browser           # 不自动开浏览器
python -m app.api --db data/cases.db      # 指定工况库位置(默认就在 data/ 下)
python -m app.api --sample                # 装入内置示例工况(原库备份成 .bak)
```

停止服务:网页左下角的「退出」按钮,或者直接关掉那个命令行窗口。

### 4.3 第一次打开会看到什么

- 首页提示"还没有工况" —— **正常**,仓库不带本地工况库(那是私人数据)
- 第一次启动会自动生成 `data/cases.db`(空库)
- 左栏「管道」页直接可用:常用参数表已内置,不需要导入(见 §7)

## 5. 接上自己的 Aspen 模型

1. **先在 Aspen Plus 里打开 `.apw`**,并让计算正常收敛(Aspen 窗口标题形如 `xxx.apw - Aspen Plus V15`)
2. 回到网页,点左上角蓝色按钮 **「读取当前工况」**
3. 等进度条走完(百来条流股大约 15–40 秒),之后左栏会多出这个工况
4. 读数存在本地库里,**存完就可以关掉 Aspen**,流股、设备、流程、对比都还能看

### 5.1 报"没有找到打开着的 Aspen 模型"

这是最常见的一条,按顺序排查:

1. Aspen 是否**已经打开**并加载了 `.apw`(没打开的话本工具不会替你启动,冷启动太慢)
2. Aspen 是否"以管理员身份运行"—— 若是,本工具也必须同样提权运行
3. 是否在**远程桌面 / 服务会话 / 沙箱**里跑 —— 这类会话里 ROT 是空的,看不到 Aspen 的对象,
   必须在正常桌面会话里运行

仍不行就用诊断脚本,把输出发给维护者:

```bash
python tools/probe_aspen.py
```

### 5.2 离线导入工况文件

没有正在运行的 Aspen（或模型在另一台电脑上）时，可以在左侧栏「读取当前工况」下方点 **「离线解析 bkp 文件」**，导入本机已有的结果文件。整个解析过程只在本机完成。

1. 点击左侧栏 **「离线解析 bkp 文件」**，选择文件，或在右侧填写本机文件的绝对路径（两种方式选一种）。
2. 点击 **「预览解析」**。这一步不会写入工况库；核对工况名、来源徽标、流股/设备计数、收敛判定、告警和缺失项。
3. 确认无误后点击 **「确认导入」**。程序会再次核对文件哈希，确认预览后文件没有被改动，再一次性写入工况库并自动打开该工况。若提示文件已变化，重新预览一次即可。
4. 默认勾选「沿用同名模型历史工况的泵 p_v 手填值」：仅当库内存在拓扑相同的历史工况时才沿用泡点压力手填值，其它人工参数不自动合并；不需要可取消勾选。

支持的文件与填写格式：

| 输入 | 要求 |
| --- | --- |
| **Aspen `.bkp` 备份** | 必须已在 Aspen Plus 中**运行计算并另存/导出**（带有结果数据）。`.apw` 工程文件不支持直接导入，请先在 Aspen 中「文件 → 另存为」保存为 `.bkp`；未运行的纯输入备份会被拒绝 |
| **单文件 `.csv`** | 第一张非注释表头需含必填列 `name,temperature_c,pressure_bar,mass_flow_kgh`（单位分别为 ℃、bar、kg/h）。可选列含 `mole_flow_kmolh`、`vap_frac`（0–1 小数）、`vol_flow_m3h`、`enthalpy_kjkg`；可在表头前用 `# key: value` 行补充 `case_name` 等元信息 |
| **多表 `.zip`** | 压缩包根目录含 `meta.csv` 与 `streams.csv`；`meta.csv` 为 `key,value` 两列且必须含 `template_version`（当前填 `1`），可选填 `case_name`、`convergence_status`（`converged` / `unconverged` / `unknown`）。`streams.csv` 列规则同上 |
| **多 sheet `.xlsx`** | 含 `meta` 与 `streams` 两个 sheet，列规则同 ZIP；可选 sheet 为 `stream_comp`、`blocks`、`connections`、`components` |

`streams` / `streams.csv` 的最小示例（下面数值全部为**虚构演示值**）：

```csv
name,temperature_c,pressure_bar,mass_flow_kgh
S1,25,1.5,1000
S2,80,1.4,1000
```

可选表的最小必填列：

- `stream_comp`：`stream`、`component`，并至少给出 `mole_frac`、`x_liq`、`y_vap` 之一（0–1 小数），可选 `mass_flow_kgh`。
- `blocks`：必填 `name`；可选 `type`、`duty_kw`、`power_kw`、`head_m`、`flow_m3h`、`pump_eff`（0–1 小数）等。
- `connections`：必填 `block`、`direction`（`in` / `out`）、`stream`；引用的流股名和设备名必须在对应表中存在。
- `components`：必填 `component`；可选 `cas`、`dbname`。

口径与边界：

- **缺失不补 0**：留空、`N/A` 等缺失值写为 `None` 并记入缺失项；依赖标准状态温压的体积流量等无法可靠换算的单位也会留空提示，不猜系数。负温度是有效物理值，不会当成缺失。
- **模板收敛状态不冒充 COM 复核**：CSV / Excel 模板没有 Aspen 运行状态证明；即使填写 `converged`，界面也会显示「CSV 模板导入」或「Excel 模板导入」来源徽标与「模板声明已收敛（离线导入未经 Aspen COM 复核）」提示。`.bkp` 则尽量按文件内保存的 Aspen 状态码判定。
- 离线导入后的工况与实时 COM 读取共用流股、设备、流程图、选型、衡算与导出功能；但离线文件未提供的字段仍为空，相应依赖项（如部分换热器物性、逐板组成）会显示缺项，不会自动编造。

### 5.3 两个读取勾选项与泵/换热 Word 导出

左侧栏「读取当前工况」下方有两个勾选框，**先勾选、再点「读取当前工况」**才生效（勾选框本身不会单独开始读取）：

- **读全部流股组成**：主读取时把每条流股的组分比例和质量组成一起读进来。耗时明显增加（每条流股需数十次节点读取），导出《物料衡算报告》需要各组分质量流量时建议勾选。
- **读泵和换热详细数据**：主数据入库后，在同一任务里继续批量重读全部泵的扬程、流量、泡点压力、粘度等参数并回写设备表，同时补齐全部换热器四端流股物性（比热、导热系数、粘度）缓存。泡点压力为手填值的泵不会被覆盖，已缓存齐全的换热器直接复用缓存。若 Aspen 中换了模型或重跑过模型导致详细数据读不了，**主工况数据仍会保留**，顶部进度提示会写明原因。

泵与换热器的 Word 导出有两个入口，列数不同：

- **设备分类页工具条「导出 Word」**：进入设备页选「泵」或「换热」页签后点工具条上的「导出 Word」，导出 **12 列初算简表**（只列初算数值与状态；泵简表含台账「型号」与纯台账「配套电机」，未保存台账的写 `—`，不回退成建议值）。
- **单台详情抽屉里的导出按钮**：泵在「选型台账」区域点「导出泵选型 Word」，换热器在详情抽屉里导出 Word，得到 **15 列详细台账**（含完整核对与备注信息）。

## 6. 没有 Aspen 也能先看界面

仓库里带了一份**已脱敏的全流程工况快照**(121 流股 / 77 模块 / 6 台泵；主收敛块已收敛、部分塔带非致命相稳定性告警，整体判定为 `warning`),
用来演示界面和判定逻辑,不需要 Aspen、不需要许可证。

源码包（有 `samples` 目录）：

- 推荐直接在首页空态点击 **「载入示例工况(无需 Aspen)」**（或执行 `python -m app.api --sample`）。
- 若要手动换库，先关闭服务并备份自己的 `data\cases.db`，再执行 `copy samples\case-23-error.db data\cases.db`。

Windows 包（exe，示例库已经打进程序里）：双击 `Casebook-Desktop.exe` 打开界面，首页空态点
**「载入示例工况(无需 Aspen)」** 即可；命令行方式：

```powershell
.\Casebook-Desktop.exe --sample
```

以上载入方式会替换当前工况库，并先把原库备份为 `cases.db.bak`。打开后可以看到流股、设备、告警横幅、流程图与导出。
细节见 [`samples/README.md`](../samples/README.md)。

## 7. 管路 / 换热器选型:内置表直接用,要扩展才导入

「管道」页按流股算管径与壁厚,依赖三张表:**GB/T 17395-2024 表 1 / 表 4** 和 **GB/T 20801.1-2025 表 B.1**;
换热器 L2 依赖 **GB/T 28712.2-2023** 的标准系列。仓库已经把常用的**精简数值表**放在
`datasets/`(不含任何标准原文),启动即加载,新用户**不需要导入**。

清单、行数与依据标准见 [`datasets/data-manifest.md`](../datasets/data-manifest.md)。

### 7.1 想补充冷门牌号 / 特种材料 / 企业标准

1. 回首页点「标准表」,下载对应组的 CSV 模板(只有表头与虚构示例值)
2. 按同样的列名整理自己的数据;需要"交给 AI 抄数"的提示词见
   [`docs/pipe-standards-extract-prompt.md`](pipe-standards-extract-prompt.md),
   页码与分页结构见 [`docs/pipe-standards-index.md`](pipe-standards-index.md)
3. 「导入并立即生效」,不用重启服务

导入只写本机 `data/preview/…`,按主键覆盖同名条目、追加新条目,**不会冲掉内置表**。
例如只导入 3 个牌号,其余 100 多个内置牌号照常可用。

导入时会自动认 Excel 常见的 UTF-8 / GBK / UTF-16 编码和逗号 / 分号 / Tab 分隔符,并校验文件名、
必需列、行数与外径/壁厚/许用应力的物理区间;只要有一个文件不合格就整单不写,不会留下半份坏数据。

> 如果你的首页上**没有**「标准表」这个模块,说明拿到的是更早的版本:直接把 CSV
> 放进 `data/preview/std/docx/`(没有就新建),然后重启服务再刷新页面。

### 7.2 页面仍提示"标准表未录入"

正常安装不会出现。先确认程序目录下 `datasets/pipe/` 与 `datasets/hx/` 的 5 个 CSV 还在
(解压不完整、被安全软件隔离、或手工清过目录都会导致缺表);补齐后重启服务即可。
缺表时程序不会拿 0 硬算,而是明确报错并给出补录入口。

## 8. 数据存在哪里、怎么升级、怎么卸载

| 内容 | 位置 | 要不要备份 |
| --- | --- | --- |
| 工况库(所有读过的快照) | `data/cases.db` | **要** |
| 自定义标准表(覆盖/扩展内置表) | 管路:`data/preview/std/versions/` 与指针 `data/preview/std/current.txt`;换热:`data/preview/hx-std/versions/` 与指针 `data/preview/hx-std/active.txt` | 建议要(内置表本身在程序目录 `datasets/`,无需备份;早期无版本指针的旧目录 `std/docx/` 仅作回退读取) |
| 管道等级表配置 | `data/config/piping-classes.json` | 建议要 |
| 导出物(Excel / Word / AI 包) | 源码浏览器版:浏览器下载目录;桌面版自动写入 `data/exports/` | —— |

`data/` 整个目录都不入库、不上传,换机器拷走它就行。

- **升级**:下载新压缩包解压到新目录,把旧目录的 `data/` 整个拷过去。旧库会自动补齐新增的表结构,不用重建。
- **检查更新**:侧栏底部「检查更新」按钮会向 GitHub 查询最新 **Release 正式版的版本号**,这是程序唯一的出站请求
  ——只带版本号,不上传任何本地数据,也不下载、不安装、不替换文件。它比对的是 Releases 发布的版本标签,**不是 `main` 分支的最新源码提交**:
  只往 `main` 推代码、还没发新 Release 时,点它不会提示有新版本(源码运行版想立刻拿最新代码可手动 `git pull`)。发现新版本时给出下载页链接,
  升级仍按上一条手动完成。不点按钮就完全不联网;离线或网络受限时只会提示检查失败,其余功能不受影响。
- **卸载**:删掉项目文件夹即可,不写注册表、不装服务。
- **清空数据**:关掉服务后删 `data/cases.db`(先备份),下次启动会重新建空库。

## 9. 常见问题

| 现象 | 处理 |
| --- | --- |
| `python` 不是内部或外部命令 | 装 Python 时没勾 `Add python.exe to PATH`;重装或改用 `py -3` |
| 输入 `python` 弹出应用商店 | 关掉应用执行别名(见 §3.1),或用 `py -3` |
| 双击 `start.cmd` 黑窗口一闪而过 | 在该文件夹里按住 Shift 右键 → 「在此处打开 PowerShell 窗口」→ 手动跑 `python -m app.api`,看报错 |
| 端口 8000 被占用 | `python -m app.api --port 8001`,再访问 `http://127.0.0.1:8001` |
| 浏览器没自动打开 | 手动访问 `http://127.0.0.1:8000` |
| 点「读取当前工况」说找不到 Aspen | 见 §5.1 三条:Aspen 打开了吗、权限一致吗、是不是远程/沙箱会话 |
| 读取很慢、像卡住了 | 大模型逐节点读,百条流股 15–40 秒;页面上有进度与"卡在哪一步"的提示 |
| 表格里有很多 `—` | 不是没结果,是单位没被换算表覆盖(多见于老模型的 ENG 单位集),顶部「单位诊断」有计数 |
| 管道页显示"标准表未录入" | 正常安装不会出现;检查程序目录下 `datasets/pipe`、`datasets/hx` 的 5 个 CSV 是否完整,见 §7.2 |
| 关掉命令行窗口后网页打不开了 | 服务跟着窗口一起停了;重新启动即可 |
| 想换一台电脑继续看历史工况 | 把 `data/` 拷过去(工况已存在库里,不需要 Aspen) |
| 想核对下载是否完整 | 命令行执行 `certutil -hashfile <你下载的文件名> SHA256`,与 Release 说明里的 SHA-256 对比 |
| 点「检查更新」提示检查失败 | 该功能需要访问 GitHub;离线或网络受限时属正常,其余功能不受影响。可手动打开 [Releases](https://github.com/DonkeyHeng/Casebook/releases) 查看 |

## 10. 用 AI 助手接入（MCP Server，可选）

Casebook 自带本地 MCP Server（`stdio` 方式，不开网络端口、不需要联网）。支持 MCP 的 AI 宿主（如 Claude Desktop、Cherry Studio 等）可以直接查询已存工况、跑泵/管道/换热纯计算，并在你确认后实时读取 Aspen、导入文件或导出表格。

**权限边界（默认安全）**：
- 10 个只读 / 纯计算工具直接调用，不弹确认；查历史工况不碰 Aspen。
- 4 个有副作用的工具（实时读 Aspen、导出文件写盘、离线导入入库、写选型/边界配置）默认通过宿主弹出确认表单请你同意；拒绝或未确认一律不执行。
- 若你的 AI 宿主不支持弹出确认表单，可在启动参数里加 `--allow-action <动作>` 单独预授权非破坏动作（如 `aspen.read` 仅实时读不入库、`aspen.read` 与 `case.import_live` 或 `export.files` / `case.import`），多个动作重复写 `--allow-action`。**改配置（`config.write`）不会被 `--allow-action` 放行**，必须每次弹表单同意（只有显式加 `--allow-destructive-actions` 才免表单，慎用）。

### 10.1 源码方式（已装 Python）

先额外安装 MCP 依赖（只装一次，不影响原有依赖）：

```bash
python -m pip install -r requirements-mcp.txt
```

在 AI 宿主的 MCP 配置（JSON）里填下面任一种写法（把 `D:\path\to\Casebook` 换成你电脑上的实际解压路径）：

```json
{
  "mcpServers": {
    "casebook": {
      "command": "python",
      "args": [
        "-m", "app.mcp.server",
        "--db", "D:\\path\\to\\Casebook\\data\\cases.db"
      ],
      "cwd": "D:\\path\\to\\Casebook"
    }
  }
}
```

也可以用桌面入口分流（把上面的 `"args"` 换成 `["-m", "app.desktop", "--mcp", "--db", "D:\\path\\to\\Casebook\\data\\cases.db"]` 即可），效果一样，都不会弹出软件窗口。常用可选参数：
- `--allow-action aspen.read`：预先允许「只读 Aspen 不入库」，免每次弹窗；其余动作仍按上面规则确认。
- `--model-path "D:\\models\\my.apw"`：指定实时读取默认附着的模型路径（也可以让 AI 在调用工具时传路径）。
- `--data-dir "D:\\path\\to\\data"`：指定配置与默认导出目录位置（默认在 `--db` 同级或软件 `data` 目录）。

### 10.2 打包好的 exe 方式（免装 Python）

从 **v1.12.0** 起，Release 的 Windows 免安装包默认编入 MCP 支持，宿主配置直接指向解压目录里的 `Casebook-Desktop.exe`（整个 `Casebook` 文件夹要一起保留）：

```json
{
  "mcpServers": {
    "casebook": {
      "command": "C:\\Tools\\Casebook\\Casebook-Desktop.exe",
      "args": ["--mcp", "--allow-action", "aspen.read"]
    }
  }
}
```

把 `command` 换成你本地实际的 `Casebook-Desktop.exe` 完整路径即可（若是你自行用 `python -m tools.build_exe` 打出的单文件浏览器版 `Casebook.exe`，同样支持 `--mcp`）。带 `--mcp` 启动时它只做后台数据服务，**不会打开浏览器窗口，也不会启动桌面窗口**。若与正在运行的桌面版同时操作，建议错开实时读取 Aspen 的时间。

---

## 开发者与维护说明

### 安装回归记录

- 2026-11-07:把 Release 的 `Casebook-1.0.3.zip`(该版本现已按新编号并入 v1.0.1,资产名不变)解压到干净目录,按 §3 装好依赖后
  `python -m app.api` 启动成功;首次启动自动创建 `data/cases.db`,首页返回 200,
  `/api/cases` 返回 `[]`(空库),`/api/pipe-standards` 正常返回三张表的状态 ——
  与 §4.3、§7 的描述一致。
- 精确体积、文件数与 SHA-256 见 Release 说明;每次重打包都会变,以 Release 为准。
  这几项曾在正文里写死过(写 603,400,实际 625,100),发版后不要再抄回正文。
- 读数与导出在同一天用 Aspen Plus V15 + Python 3.15 验证过;其它 Aspen 版本、其它 Python 版本
  **未验证**,遇到问题请提 issue 并附 `python --version` 与报错原文。

### 实现备注

- 旧库升级的建表与加列迁移在 `app/store/db/schema.py` 的 `init_schema`(`CREATE TABLE IF NOT EXISTS` 与 `ALTER TABLE … ADD COLUMN`,由包门面 `app.store.db` 导出;含 `cases.source_kind` / `source_json` 来源列),不需要手工改库。
- 改安装步骤时同步 [`install-text.txt`](install-text.txt)(发布包根目录里改名为 `安装说明.txt`)。
