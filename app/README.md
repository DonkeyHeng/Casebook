# app/ — 应用代码

> **面向开发者**：本目录为源码/测试/维护脚本，普通软件使用者无需阅读或修改此处内容。

代码按「离 Aspen 多远」分层,各层职责单一,便于阅读和修改。

```
app/
  version.py 版本号与 GitHub 仓库常量的唯一来源(运行期 / 发布包共用;exe 内没有 .git)
  paths.py 运行期基准目录:只读资源(app/web、assets)与可写数据(data/)分开;
           打包成 exe 后前者在临时解包目录,后者在 exe 旁边
  values.py  与层无关的数值口径:p_v 有效性、摩尔密度→质量密度、电机档位查表
  component_names.py 组分中文名:CAS 号 → 中文名(内置 Wikidata 大表 datasets/names + 人工核对覆盖;aspen / design / 导出共用)
  provenance.py 中性来源元数据:SourceKind(aspen_com / aspen_bkp / csv_template / xlsx_template)与 SourceInfo
  services/  应用服务层(不依赖 api / web / HTTP):连接生命周期、来源注册、实时读取网关与副作用审批
    errors.py       ErrorCode 与 ServiceError / ConfirmationRequiredError(各入口统一映射)
    confirmation.py ActionAuthorizer 与进程内一次性 ApprovalGrant(HMAC + nonce 防重放,不可 JSON 化)
    sources.py      CaseSourceAdapter 协议、SourceRegistry、normalize_snapshot(只补容器不补物理值)
    registry.py     默认来源注册表工厂 default_source_registry()(bkp / CSV-ZIP / Excel 适配器惰性装配)
    bkp_source.py   已运行 Aspen .bkp 离线解析:真实 IDSET/LSET/UNITSET 向量模式((D,U) 单位表换算,已对拍验证) + 旧合成夹具兼容模式;结果段硬闸、judge/mark_empty、balance 自检
    bkp_unit_table.py Aspen 内置 Unit Table 纯软件常量(量纲 D -> 变体 U 单位字符串,不含模型数据)
    template_source.py 分层 CSV / ZIP / Excel 模板解析(列白名单与别名换算、不补 0、组成相态映射)
    offline_import.py  OfflineImportService:preview(HMAC 预览收据)/ commit(sha256 核对 + 单事务入库)
    cases.py        CaseService:短连接读写、来源元数据读写与旧库回填兼容;设备表 / 流程图 / 波及范围与手填 CAS
    case_sections.py CaseSectionsService:工段边界草稿合并、保存 / 沿用、工况存在校验与 revision 409
    compare.py      CompareService:流股 / 设备对比字段、差值舍入与摘要
    live.py         LiveAspenGateway 协议、ComAspenGateway 与 LiveReadService(实时读取→入库)
  cli.py     命令行入口:--list / --read / --cases / --show ID 四个 flag(不启 HTTP;支持 --json 让 stdout 只输出 JSON)
  desktop.py 桌面壳入口:内置 WebView2 窗口(页面就绪后安装自绘顶栏,失败回退原生标题栏),导出落到 data/exports/,窗口几何按逻辑像素保存;带 `--mcp` 时极早分流到 MCP stdio(不加载 webview / 不启 HTTP)
  winframe.py 桌面壳无标题栏窗口(Windows ctypes):保留缩放 / Aero 贴靠 / 最大化限制;读取/恢复窗口位置、按 DPI 换算并按所在显示器工作区夹回
  mcp/     MCP Server 适配层(依赖 `requirements-mcp.txt`,不依赖 api / http.server;仅经 services 读写)
    server.py       MCPServer 工厂(create_server)、CLI 参数解析与 stdio 入口(日志只写 stderr)
    context.py      ServiceContext 组合根、工具注解、统一 ServiceError 映射(run_safe)与分页助手
    approvals.py    Resolve + Elicit 表单确认:ConfirmForm、能力判定与 config.write 预授权硬门槛
    com_worker.py   单 STA 线程 COM 执行器、命名互斥锁 Local\Casebook.AspenLiveRead 与 McpWorkerAspenGateway
    tools/          query.py(6 只读) / compute.py(3 纯计算) / import_tools.py(离线导入 2 个) /
                    live_export.py(实时读取、导出、配置写入 3 个),合计 14 个工具
  aspen/   与 Aspen COM 打交道的唯一地方
    connect.py    附着已打开的 Aspen 实例,把 COM 异常翻成可读的提示
    reader.py     只读门面(留 read_case 与全量 re-export,保持 reader.xxx 导入兼容)
    reader_fields.py 字段路径映射与常量;reader_nodes.py COM 节点底层取值助手
    reader_convergence.py 收敛状态读取与唯一判定入口 judge();reader_streams.py 流股/组成/单位缺口
    reader_components.py 组分字典元数据;reader_blocks.py 设备/连接/公用工程/塔剖面;reader_props.py 物性与泵参数
    units.py      单位归一(℃ / bar / kg·h⁻¹ / kW);不认识的单位留空并计数
    balance.py    焓平衡自检 ΔH vs 热负荷 / 轴功率(纯函数,可回算)
    bkp_components.py 从模型文件(.bkp / .apw)纯文本解析组分字典与 CAS,不需要 Aspen 在跑
  store/   只碰本地数据,不连 Aspen
    db/           SQLite 工况库子包(__init__.py 门面保持 db.xxx 兼容,内部子模块 import 图无环):
      schema.py / queries.py / writer.py  表结构迁移、查询与单事务写入(source_kind / source_json 落库)
      components.py / pumps.py / pump_catalog.py / lines.py / heat.py
                    组分、泵台账与厂商曲线库、管段与换热持久化
    flowsheet.py  连接关系 → 流程图数据(纯函数)
    impact.py     报错设备 → 受影响流股(纯函数,分「不可用 / 仅告警」)
    sections_config.py 工段(界区)边界配置读写 data/config/sections.json + 结构校验
    heat_config.py 换热器配置读写 data/config/hx-*.json(用户覆盖;非法回退内置)
    pump_line.py  PumpLineStore:向 design/pump_line_context 注入的泵管路取数端口(pipe_run / pipe_setting / 泵人工设计)
  design/  计算与取数适配:纯计算不碰 Aspen,也不直接读库;pump_line_context 经取数端口取数,不写库
    sections.py    工段(界区)判定:设备名段号推草稿、配置归一化、草稿与确认结果合并
    stream_table.py 物料平衡宽表:流股做列、属性与组分做行(工段级 + 全流程 + 年量)
    mass_balance.py 物料衡算:界区 Σ进界=Σ出界 + 逐设备 Σ进口=Σ出口(纯函数)
    mole_balance.py 摩尔守恒:无反应设备的 Σ摩尔进口=Σ摩尔出口,补质量守恒看不见的
                   流量口径错(纯函数,反应器与塔不判)
    energy_report.py 能量衡算表与全流程汇总(ΔH 由调用方注入 compute() 的结果)
    block_family.py 设备家族:把 Aspen 几十种块类型收敛成 9 个页签
    model_identity.py 模型身份:内容哈希优先,文件名兜底(选型台账按模型去重靠它)
    hydraulics.py  管路阻力:流速 / Re / λ / Σhf(供选泵的设计扬程用)
    pump.py        泵的派生量:密度、自算扬程、NPSHₐ、建议电机功率
    pump_selection.py 选型台账实时计算层:只算不存;NPSH 三态、配套电机核对与综合核对
    pump_line.py   泵两侧管段的水力计算:管径 / 管长 / Σζ → u、Re、λ、Σhf,
                   缺项返回 None;NPSH 默认法兰含速度头,也可按上游液面扣吸入位差管损
    pump_line_context.py 把 pipe_run、管道页选型结果和泵读数拼成同一份泵管路视图,
                   页面、Excel、AI 包与自测共用,缺省自动带上台账 saved;经 PumpLineStore 端口取数,不直接触 SQLite
    pump_prompt.py 选泵提示词正文(唯一来源,三个出口都读它)
    pump_catalog.py 厂商曲线 CSV 与中联官网 CSV/XLSX 选型表解析、插值/单点匹配选泵(不外推)
    pipe/         管路选型(改一处要一起看的三块,放在一个包里)
      constants.py  跨步骤共用常量(相态容差、默认流速、DN 上限)与 TablesNotReady
      calc.py       十步选型主流程:相态 → 流速 → 内径 → 选 DN → 设计压力/温度 → [σ] →
                    壁厚 → 圆整(含负偏差)→ 等级号;单步实现拆在同目录
      step_phase.py / step_dn.py / step_design.py / step_wall.py / step_grade.py
                    十步里各步的独立函数:相态与目标流速、选 DN(含 DN1000 容差)、
                    设计压力/温度/σ、壁厚与圆整、PN 与等级号
      step_test.py  GB 50235-2010 §8.6 试压压力与屈服校核(纯函数)
      data.py       标准表门面 + 有状态加载与可变快照(路径、指针、等级表配置、快照刷新都在本模块;
                    缺表抛 TablesNotReady,绝不以 0 硬算)
      std_tables.py 纯常量表(壁厚偏差、Y 值、PN/材质代号、DN→外径、R1E 参数等)
      std_csv.py / std_rules.py  纯 CSV 解析/模板校验与纯壁厚/负偏差规则(不碰运行期全局状态)
      overrides.py  人工覆盖(DN,或自定义外径 + 壁厚)与自动选档的合并层:页面、Word/Excel
                    导出与 validate() 都走它;自动原值另存 auto_dn / auto_od_mm / auto_wall_mm
      validate.py   校验 V1–V22(V1 为历史校验、无产出方;V14 未实现)
      prompt.py     「复制填写提示词」的正文:文件名/必需列取自 STD_FILES,
                    示例行取自 samples/pipe-standards-template/(唯一来源)
    heat/        换热器选型 L1/L2(纯函数;唯一给结论的地方是 rating.py)
      channels.py   两条提取通道(HeatX 双侧 / Heater 工艺侧 + 公用工程):
                    归通道、滤零负荷、按两侧相态选 U 键
      params.py     L1 工况整理与计算:ΔTm、U 反算、设计温压、拦截原因与溯源标签
      assemble.py   把库里的设备 / 流股 / 人工输入拼成 L1 结果行(API 与导出共用)
      data.py       内置默认字典(权威默认值;用户覆盖由 store.heat_config 负责)
      model_code.py GB/T 151-2014 换热器型号编码(缺段只给部分码)
      rating.py     L2 五态判定(blocked / unknown / fail / reference / pass)
      geometry.py   L2 几何初选 + 水力估算(简捷级,不代替 EDR rating)
      prop_gaps.py  物性缺口码:页面 / 判定 / EDR 导出共用同一份
      utility_props.py 公用工程侧物性(内置饱和水表 + 由 Aspen 焓差反推)
      standards.py  GB/T 28712.2 标准系列表导入 / 校验 / 版本切换 / 缺表降级
      prompt.py     「复制填写提示词」正文(标准表与 EDR 送审同源)
  export/  数据 → 文件字节(.docx / .xlsx / zip);不认 HTTP,网页与命令行共用同一套
    docx_kit.py       Word 版式骨架(衡算报告 / 管道 / 换热 / 泵选型一览表共用)
    report.py         衡算报告 .docx(物料 + 能量,三线表;python-docx 懒导入)
    pipe_schedule.py  管道选型一览表 .docx(复用 report 的封面 / 页眉 / 三线表骨架)
    hx_schedule.py    换热器选型一览表 .docx(默认 15 列台账;build_hx_initial_docx 出 12 列 L1 初算简表)
    pump_rows.py      泵三条导出共用取数组装(compute_view 与台账同源;前 23 列位不动)
    pump_schedule.py  泵选型一览表 .docx(默认 15 列台账;build_pump_initial_docx 出 12 列初算简表)
    family_xlsx.py    按设备分类导出 .xlsx(设备页「导出 Excel」)
    workbook.py       整本 Excel(概览 / 流股 / 设备 / 泵 / 连接 / 塔剖面 / 管道计算书)
    heat.py           换热器 EDR 输入清单 .xlsx(四页签,含 EDR物性)
    aipack.py         AI 分析包门面(build_zip);实现拆在 aipack_common.py / aipack_csv.py / aipack_readme.py
  api/     HTTP 服务(标准库,零第三方 Web 框架)
    server.py      HTTP 外壳:安全闸、响应、静态文件、查表分发、启停
    __main__.py   让 `python -m app.api` 可执行(转调 server.main)
    router.py      路由表原语(Route / match)
    routes/        按域拆开的处理逻辑,一个域一个文件
      __init__.py  两张路由表:ROUTES / CASE_ROUTES —— 接口清单的唯一来源
      cases.py     工况:列表、明细、流股 / 设备 / 拓扑、工段、组成、删除
      lines.py     两侧管段:按流股读写 pipe_run,保存时带版本号防覆盖
      pumps.py     泵:设计扬程、水力、p_v、选型台账、厂商曲线库与泵选型 Word
      pipes.py     管路:一览表、标准表导入、管道等级表、模板下载
      heat.py      换热器:选型表、详情、设计输入/台账、配置与标准表、EDR 与换热器 Word 导出
      exports.py   整本/分类 Excel、AI 包、管道 Word、衡算报告(换热导出在 heat.py)
      meta.py      健康检查、版本、读取任务、工况对比、示例库
      imports.py   离线工况导入:预览与确认入库(JSON 路径或原始字节上传)
    serialize.py   行转换与标准表状态(server 与 routes 共用)
    errors.py      请求级异常(BadBody / BadQuery)
    update_check.py 「检查更新」的版本比对(HEAD 302 → tag);唯一的出站请求,不下载不安装
    read_job.py   「读取当前工况」后台任务(状态机 + 进度 + 卡住提示)
    detail_read.py 泵参数与换热四端物性批读逻辑(由 read_job 顺带调用,写缓存、回写泵字段,不回写台账)
    composition.py 组成按需读(先校验模型与运行 ID,避免旧快照混入)
    hx_props.py   换热器四端流股物性按需读(cp / λ / μ)并缓存到 hx_props
    window.py     窗口几何记忆(ctypes)
  web/     零构建前端(原生 ES Module):index.html + static/
    app.js       入口:事件绑定与导出 init();未设 __CASEBOOK_NO_AUTO_INIT__ 时自动启动;页面实现在 views/
    download.js  导出的落盘端:浏览器交给下载栏,桌面壳改由主进程写 data/exports/
    titlebar.js  桌面壳自绘顶栏:拖动 / 双击最大化 / 最小化 / 关闭接主进程,浏览器模式不显示
    lib/core.js  请求封装、数字格式化与来源徽标文案(全部页面共用)
    lib/store.js 共享页面状态(state 是唯一数据源,字段归属表见文件头)
    lib/ui.js    界面外壳公用件:主题、提示条、徽章、判定条
    lib/tip.js   悬停气泡(单例,挂 body 按视口定位,避开表格 overflow 裁切)
    lib/clipboard.js / empty-state.js / pump-npsh.js  复制兜底、空态切换与 NPSH 口径(避免页面模块循环依赖)
    theme-init.js 首屏主题预置(独立脚本,代替内联脚本以满足 CSP)
    views/table.js       数据页表格:流股 / 设备 / 对比 / 家族页签 / 泵列
    views/pump.js        泵参数悬浮窗:详细参数、设计扬程 / 两侧管段、选型台账
    views/pump-catalog.js 泵选型抽屉里的厂商曲线库面板(导入 CSV / 匹配 / 填入台账表单)
    views/heat.js        换热器悬浮窗:L1 只读结果 + L2 几何初选 + 人工决定
    views/standards.js   首页「标准表」卡片与统一导入弹窗(管路 3 张 + 换热 2 张)
    views/props.js       Aspen 物性组配置教程弹窗(首页卡片与 p_v 浮层共用)
    views/import.js      首页「导入离线工况」弹窗:选文件/路径、预览面板、确认入库
    views/composition.js 塔剖面详情与流股组成 / CAS 编辑
    views/column.js      塔剖面图(曲线)
    views/report.js      衡算报告页
    views/read.js        读取进度与两个随读勾选项(读全部流股组成 / 读泵和换热详细数据):启动、轮询、完成与错误
    views/flow.js        流程图:布局、缩放、聚焦、导出
    views/shell.js       应用外壳:工况载入、页面路由、首页、更新检查
    views/pipe.js        管道页门面(参数条/管表/状态提示;导出入口)
    views/pipe-base.js / pipe-cells.js / pipe-modal.js  管道页常量与共享状态、单元格格式、等级表弹窗
    style.css    样式
```

`api/routes/` 按 URL 前缀分域,加接口是"表里加一行 + 对应域加一个方法",不用在
三个 `do_*` 里找分支;表里写了不存在的方法名,自测的 `test_routes()` 会直接报错。

`export/` 单独一层,是因为导出逻辑既被网页路由调用,也被命令行工具调用
(`tools/balance_report.py`、`tools/make_pipe_schedule.py`):放在 `api/` 里会让
命令行为了生成一份 Word 把整个 HTTP 服务拖进来。

`services/` 是 HTTP、命令行与 MCP 共用的应用服务层:入库一律经 `CaseService` 短连接事务写入,
实时 Aspen 读取经 `LiveReadService`(只附着、只读),新来源实现 `CaseSourceAdapter` 注册进
`SourceRegistry`;离线工况导入(`OfflineImportService`)支持已运行 `.bkp` 与分层 CSV / ZIP / Excel 模板,
预览不写库、确认时重算 sha256 核对后走同一个 `CaseService.save_bundle`;写库/覆盖配置等副作用由
`ActionAuthorizer` 做启动预授权或进程内一次性人类审批。

`design/` 的纯计算模块不依赖 `aspen/` 与 `store/`:它们只接收「流股数值 + 配置」并算出一张表。
`design/pump_line_context.py` 要把 `pipe_run`、管道页选型结果与泵读数拼成视图,但不直接读库:
取数经 `app/store/pump_line.py` 的 `PumpLineStore` 端口,`app/store/__init__.py` 导入时创建并绑定实现;
未绑定会直接报错。依赖方向仍是 `store → design`,SQL 只留在 `store/`。衡算相关的纯函数连 `from app.aspen import balance` 都不写 ——
`app/aspen/__init__.py` 会把 `connect.py` 的 `import pythoncom` 拖进来,那样 `design/` 就不再能
离线跑了;所以 `compute()` 的结果由调用方(api 层 / 工具)当参数传进来。

反过来 `aspen/` 也不依赖 `design/`:读取层要用的那几条数值口径(p_v 有效性、
摩尔密度→质量密度、电机档位)放在与层无关的 `app/values.py`,两边都只依赖它。
依赖方向是单向的:`aspen → values`、`design → values`、`store → design`、
`export → design/store`、`services → aspen / store / design / export / provenance`、
`api / cli / mcp → services`。入口层另可按 `tests/test_architecture.py` 的白名单直达下层数据包
(历史直连保留现状);新增业务逻辑(尤其写操作)应下沉到 `services`,不反向依赖 `api` / `http.server`。
`app/values.py`、`app/component_names.py`、`app/provenance.py` 是中性层,任何层都可依赖。

## 运行

```bash
python -m app.api            # 起服务,浏览器开 http://127.0.0.1:8000
python -m app.cli --cases    # 命令行看已存工况(不用开网页)
python -m app.mcp.server     # MCP stdio 服务(需先 pip install -r requirements-mcp.txt)
```

前端是原生 HTML/JS/CSS:**改完刷新即生效**;Python 改完**必须重启服务**。

## 修改前的注意事项

1. **判定**只在 `judge()`(实现于 `aspen/reader_convergence.py`,经门面 `aspen/reader.py` 导出)里改;改完先跑
   `python -m tools.selftest --db data/cases.db`(`--db` 只在原库的临时副本上核对,不改原库),再按根目录 `AGENTS.md` 跑五道闸门。
2. **单位**换算表在 `aspen/units.py`;新增单位同样先跑自测。
3. **焓平衡**口径在 `aspen/balance.py`(纯函数);同样先跑自测。

判定 / 单位 / 焓平衡的口径变化会改历史工况的结论,改完可以用
`python -m tools.repair_cases --apply` 按新规则重算库里的工况,不需要回 Aspen 重读。
