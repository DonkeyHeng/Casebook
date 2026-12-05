# HTTP 接口参考

> **面向开发者**：本文记录实现细节、口径与维护约定，普通软件使用者无需阅读；使用说明见 [docs/README.md](README.md) 第一张表。

工具是一个本地网页应用:Python 标准库 `http.server` 提供接口,前端是原生 HTML/JS。
默认端口 `8000`,数据存在 `data/cases.db`(可用 `python -m app.api --port` 改端口)。

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/api/version` | 当前版本号、Releases 页地址与运行形态(`frozen` = 是否为 exe);只读本地常量,**不联网** |
| POST | `/api/update/check` | **手动检查更新**:向 GitHub 查最新 tag 并与本地版本比对;不下载、不安装、不写盘;需带 `X-Casebook-Client: 1` |
| POST | `/api/read` | 起一次后台读取;已有任务在跑时返回 409。body 可选 `{"include_composition": true}`,勾选后连流股组成一起读(慢:每条流股 36 次 COM 调用) |
| GET | `/api/read/status` | 读取进度 / 结果(前端每 0.6 s 轮询) |
| GET | `/api/compare?base=1&other=2` | 逐流股 + 逐设备对比两个工况(A / B / 差值 / 状态变化) |
| GET | `/api/cases/{id}/connections` | 设备 ↔ 流股连接关系(方向 / 换热器冷热侧 / 塔进料板 / 来源) |
| GET | `/api/cases/{id}/flowsheet` | 流程图数据(节点 = 设备、边 = 设备间流股、边界进料 / 产品) |
| GET | `/api/cases/{id}/impact` | 报错设备的波及范围(哪些流股的数据不可用 / 仅告警) |
| GET | `/api/cases/{id}/pipes` | **管路选型**(实时算、不写库);参数见下;标准表未录入时返回 409 |
| GET | `/api/pipe-tables` | 管路选型依赖的三张标准表录到什么程度(不需要工况) |
| GET | `/api/pipe-standards` | 三张标准表对应的 CSV 各自有没有、多少行、什么时候放进来的(导入弹窗用) |
| POST | `/api/pipe-standards` | **导入标准表**:校验 → 写 `data/preview/std/docx/` → 立即重新加载,不用重启 |
| POST | `/api/sample/install` | 把内置示例工况装进当前库(**先备份原库为 `cases.db.bak`**);首页「载入示例工况」按钮用它,效果同 `--sample` |
| DELETE | `/api/cases/{id}` | 删除工况及其全部明细(流股 / 设备 / 连接 / 塔剖面 / 组成) |
| GET | `/api/cases/{id}/streams/{流股}/composition` | 单条流股的组成(含 CAS / 中文名);没存过就现从 Aspen 读一条并缓存,读不了时返回 409 + 原因 |
| POST | `/api/cases/{id}/sections/inherit` | **沿用上一工况**的工段(界区)边界:取同一模型(见下「模型身份」,内容哈希变了也算同一份文件)更早的工况已保存的结果,写进当前工况;响应带 `match`(`same-version` / `same-path`)说明是从哪一档找的;没有更早工况或那边没保存过 → 404 |
| POST | `/api/cases/{id}/components/cas` | **手填组分 CAS**(body `{component, cas}`,`cas` 为空表示清除);按**模型**保存,重读工况不丢 |
| GET | `/api/cases/{id}/pumps/{位号}/hydraulics` | 算 Σhf 需要的默认输入:进口流股、流量、密度、粘度、管道选型 DN 与内径、默认粗糙度 |
| POST | `/api/cases/{id}/pumps/{位号}/head-loss` | 按管路参数算 Σhf(body `{l_m, zeta_sum, d_mm?, eps_mm?, mu_cp?, method?, lam?}`);`method` 为 `colebrook` / `gu` / `manual`,选 `manual` 时 `lam` 必填;返回 u / Re / λ / 口径 / Σhf 与缺失项,**只算不存** |
| GET | `/api/cases/{id}/pumps/{位号}/design-head` | 该泵手填的 ΔZ / Σhf / 管长 L / Σζ / 管件数量 / 覆盖值 / λ 口径;没填过都是 `null`。借自同模型旧版本时带 `source`(`{case_id, read_at, match}`) |
| POST | `/api/cases/{id}/pumps/{位号}/design-head` | 存上述项(body `{dz_m, hf_m, l_m, zeta_json}`,后者含 `zeta_sum` / `fittings` / `overrides` / `lambda`;全空表示清除);按模型身份键+位号保存 |
| GET | `/api/cases/{id}/pumps/{位号}/selection` | 选型台账:手填结果 `saved` + 按当前工况实时算出的设计点与三态(数值不落库);借自同模型旧版本时 `sources` 里给 `{selection, design}` 各自的来源 |
| POST | `/api/cases/{id}/pumps/{位号}/selection` | 整份保存人工决定的台账字段(型号/名称/台数/材质/配套电机/NPSHᵣ/余量/备注);不收计算值,全空即清除 |
| GET | `/api/cases/{id}/export.xlsx` | 导出 Excel(给人看);标准表录入后多出「管道计算书」「未选型流股」两张审计表(管道选型表本身走下面的 `.docx`,版面表不进工作簿) |
| GET | `/api/cases/{id}/export-family.xlsx?family=pump` | 设备页右上角「导出 Excel」:只导**当前分类**的设备明细;分类键见 `/api/block-families`,泵分类含 p_v / NPSHₐ / 建议电机 |
| GET | `/api/cases/{id}/export.ai.zip` | 导出 AI 分析包(给 AI 读);多一份 `pipe_schedule.csv` |
| GET | `/api/cases/{id}/sections` | 工段(界区)边界:自动草稿 + 已确认 + 合并结果;含配置文件现状 |
| POST | `/api/cases/{id}/sections` | 保存工段边界(写 `data/config/sections.json`,按工况 id;不碰工况库) |
| GET | `/api/cases/{id}/balance-report.docx?blocks=&families=` | 物料与能量衡算报告(Word);`blocks` / `families` 取并集,不给就是全部设备 |
| GET | `/api/cases/{id}/pipes.docx` | 管道选型一览表(Word);九列与设计院附录二对齐,版式与衡算报告同一套骨架(封面 / 页眉页脚 / 三线表),分册主题色为墨绿 |
| GET | `/api/manuals/pipe.docx`、`/api/manuals/pump.docx`、`/api/manuals/hx.docx` | 三册《计算说明书》的**原件**:直接下发仓库 `docs/casebook-{pipe,pump,hx}-calc-manual.docx`(不按工况现算);管道页 / 泵页「导出计算书」与换热页「导出说明书」就走这里。附件名用 RFC 5987 的 `filename*=UTF-8''…` 给中文名,并带一个 ASCII 兜底名 |

## 流股组成 `/api/cases/{id}/streams/{流股}/composition`

`components` 每项带 `component`(Aspen 原名)/ `x_liq` / `y_vap` / `cas` / `cn`:

| 字段 | 内容 |
| --- | --- |
| `cas` | CAS 号;Aspen 里读不到(自定义组分)时为 `null` |
| `cn` | 中文名,按 CAS 查 `app/component_names.py`;查不到为 `null` |
| `cas_source` | `aspen`(从 Aspen / 模型文件读到) 或 `manual`(手填);都没有时为 `null` |
| `cas_found` / `cas_total` | 本条流股"认出几个 CAS"(含手填) / 组分总数,页面底部直接显示 |

**模型身份键**:`cases.model_hash`(模型文件内容 sha256)优先,老工况没有该列时
退回 `cases.model_name`(文件名)。**写入**一律用当前键,同名不同内容的两份模型不会被当成同一个。

**读手填数据的兜底(2026-11-19)**:内容哈希只说明"这一版内容",模型每保存一次就变一版。
当前键查不到时,按 `same-version`(同哈希)→ `same-path`(同文件路径)的顺序找同一份模型的旧版本;**借来的值必须带 `source` / `sources`**,页面标出"来自 #N"再由用户决定,
不静默换键,也不跨模型搬数值(只有文件名相同、路径不同的一律不借)。手填 CAS 会按组分合并旧版本,已有值不覆盖。

**手填 CAS 的规则**:存在 `component_cas` 表里,键 = (模型身份键, 组分),只能**补空缺** ——
该组分从 Aspen / 模型文件读得到 CAS 时以读数为准,手填不覆盖。显示上:"读不到 CAS"的组分
才会出现「补录 CAS」按钮;填了之后第一行用原组分名、第二行显示 CAS(查不到中文名时不编造)。

显示约定:**有 `cn` 就显示"中文名 + CAS"两行,悬浮**只**显示 Aspen 原名(用来对回模型里的叫法);
没有就只显示 Aspen 原名、不给悬浮。**
Word / Excel 两个出口刻意保持 Aspen 原名;AI 包的 `composition.csv` 用 CAS,没有 CAS 才退回原名。

---

## 管路选型 `/api/cases/{id}/pipes`

```
GET /api/cases/21/pipes?liquid=1.5&gas=15&two=8&pump_inlet=0.8&factor=1.1&floor=1.0&max_dn=600&material=S30408
```

参数全部可省(省了用 `app/design/pipe/calc.py` 的默认值):流速 m/s(液 / 气 / 两相 / 泵入口)、
设计压力系数与下限 MPa、DN 上限、默认牌号。

响应:

| 字段 | 内容 |
| --- | --- |
| `rows` | 逐流股的选型结果 + 计算书(`dn` / `od_mm` / `wall_mm` / `grade_code` / `t_calc_mm` / `warnings` …) |
| `missing` | 没法选型的流股及原因(缺体积流量、超出 DN 表) |
| `summary` | 流股数 / 已选型 / 缺数据 / 有提示 |
| `validation` | V1–V9 校验:`findings[{stream, code, level, message, field}]` + 错误 / 警告计数,`field` 是这条发现该标在哪一列 |
| `options` | 服务端**实际采用**的口径(前端拿它核对有没有被静默换掉) |
| `tables` | 三张标准表的录入状态;`ready=false` 时表能出,但缺的那部分列为空 |

**409** = 标准表没录全(`DN→外径` 或许用应力为空),响应里有 `error` 与 `tables`。
这时改参数不会让结果变好 —— 缺的是标准数据。

## 标准表导入 `/api/pipe-standards`

常用数值已随仓库内置(`datasets/pipe/`,只含数值、不含原文),正常安装无需导入;这个接口
用于用户补充冷门牌号 / 企业标准:导入只写本机 `data/preview/…`,按主键覆盖同名条目。
文件名固定:`t1-17395-table1.csv`、`t4-17395-table4.csv`(`D_mm`、`S_mm`)、
`t3-20801-tableB1.csv`(`标准`、`牌号`、`许用应力_<温度>…`)。

```
POST /api/pipe-standards
{"files": {"t1-17395-table1.csv": "<CSV 文本>", "t4-17395-table4.csv": "<CSV 文本>"}}
```

| 字段 | 内容 |
| --- | --- |
| `ok` | 是否写入;**任一文件不合格就整单不写**(不会留半份坏数据) |
| `errors` | 逐条原因:文件名不在白名单、乱码 / 非 UTF-8、缺列、行数不够、外径/壁厚/许用应力超出物理区间 |
| `warnings` | 非阻塞提示:表 B.1 许用应力随温度上升等疑似串列,导入仍成功;缺值点不参与比较 |
| `files` | 三个 CSV 当前状态(是否已录 / 行数 / 修改时间) |
| `status` | 同 `/api/pipe-tables` |
| `loaded` | 仅成功时给出:加载到的外径数(普通管 / 不锈钢)、许用应力覆盖的牌号 |

写入前会先把新文件与已有的拼进一个临时目录**试加载一遍**,外径或许用应力读不出来就拒绝;
成功后立即替换内存里的表,下一次 `/api/cases/{id}/pipes` 就用新数据(不用重启服务)。

## 使用注意

**写接口要带一个客户端标记头。** 所有 `POST` / `DELETE` 都必须带:

```
X-Casebook-Client: 1
```

**所有请求的 `Host` 必须是 `127.0.0.1:<端口>` / `localhost:<端口>` / `[::1]:<端口>`。**

这两条是防「任意网页向本机 8000 端口发请求」和「DNS rebinding 读数据」:

- 跨站页面要带自定义头会触发预检,而本服务不回应预检,浏览器直接不发请求;
- 假 `Host` 一律 403,所以把攻击者域名解析到 127.0.0.1 也读不到响应。

不满足时返回 **403**(而不是 400),方便和普通参数错误区分。浏览器里的页面本身就是同源的,
不需要额外配置;只有自己写脚本调接口时要注意。

- `{流股}` 要用工况里的流股名,特殊字符请做 URL 编码。
- 组成接口在「没缓存 + 当前 Aspen 不是这份工况的来源模型或已重跑」时返回 **409**,
  原因原样写在响应里,前端直接显示。
- 删除是物理删除,工况的明细(流股 / 设备 / 连接 / 塔板 / 组成)一并清掉。
- 导出 Excel 需要 `openpyxl`(见 `requirements.txt`)。

## 版本与检查更新 `/api/version`、`/api/update/check`

`/api/version` 只回 `app/version.py` 里的常量,不联网、不读 git(exe 内没有 `.git`):
`{"version": "1.3.0", "releases_url": "…", "frozen": false}`。

`/api/update/check` 是工程中**唯一的出站请求**,由用户在侧栏点击触发。实现用 `HEAD` 请求
`github.com/DonkeyHeng/Casebook/releases/latest`,从 302 的 `Location` 解析最新 tag;
不用 REST API 是因为未认证请求限额为 60 次/小时/IP(GitHub 官方文档),而这个端点不占配额。
请求只带 `User-Agent`,不跟随重定向、不携带任何本地数据、超时 5 秒。

| 字段 | 内容 |
| --- | --- |
| `ok` | 是否取到远端版本;离线 / 超时 / 响应异常时为 `false`,并给 `message` |
| `current` / `latest` | 本地版本号 / GitHub 最新 tag(可能为 `null`) |
| `has_update` | `true` 有新版本、`false` 已是最新、`null` 版本号非三段数字无法比对 |
| `release_url` / `releases_url` | 该 tag 的下载页 / Releases 总页;前端链接需过域名白名单 |
| `frozen` | 是否为 PyInstaller 单文件 exe(决定提示下载哪个包) |

**只提示,不执行**:接口不下载、不解压、不替换任何文件,升级由用户手动完成。
检查失败时 HTTP 状态仍为 200、`ok=false` —— 离线属预期情况,不是请求格式错误。
因为是 POST,同样要过 `X-Casebook-Client` 校验:任意网页不能借本地服务替用户发起外网请求。

## 相关代码

| 文件 | 职责 |
| --- | --- |
| `app/version.py` | 版本号与 GitHub 仓库常量的唯一来源(运行期 / 发布包共用) |
| `app/api/server.py` | HTTP 外壳:安全闸、响应、静态文件、查表分发、启停 |
| `app/api/routes/__init__.py` | **接口清单的唯一来源**:路由表 `ROUTES` / `CASE_ROUTES` |
| `app/api/routes/cases.py` | 工况:列表、明细、流股 / 设备 / 拓扑、工段、组成、删除 |
| `app/api/routes/pumps.py` | 泵:设计扬程、水力、p_v、选型台账 |
| `app/api/routes/pipes.py` | 管路:一览表、标准表导入、管道等级表、模板下载 |
| `app/api/routes/exports.py` | Excel / AI 包 / 管道 Word / 衡算报告 |
| `app/api/routes/meta.py` | 健康检查、版本、读取任务、工况对比、示例库 |
| `app/api/update_check.py` | 手动检查更新的版本比对与网络降级 |
| `app/api/read_job.py` | 读取后台任务(进度 / 状态机) |
| `app/api/composition.py` | 组成按需读与缓存 |
| `app/export/aipack.py` | AI 分析包生成 |
