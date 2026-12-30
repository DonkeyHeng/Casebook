"""工况域:列表、明细、流股 / 设备 / 拓扑、工段边界、组成、删除。

这一层只管参数解析、调用应用服务并把结果/错误映射成 JSON;业务逻辑在
`app.services`,算法在 `app.design` / `app.store`;方法都挂在 `Handler` 上
(见 `routes/__init__.py` 的 mixin 组装),所以直接用 `self._json` / `self._error`。
"""

from __future__ import annotations

from app.services.case_sections import CaseSectionsService
from app.services.cases import CaseService
from app.services.errors import ServiceError
from app.store import db


class CaseRoutes:
    """工况域的路由与处理。"""

    def _case_service(self) -> CaseService:
        return CaseService(self.db_path)

    def _sections_service(self) -> CaseSectionsService:
        return CaseSectionsService(self.db_path)

    def _delete_case(self, raw_id: str) -> None:
        try:
            case_id = int(raw_id)
        except ValueError:
            self._error("工况 id 必须是整数")
            return
        try:
            self._json(self._case_service().delete_case(case_id))
        except ServiceError as exc:
            self._error(exc.message, exc.status)

    def _inherit_sections(self, raw_id: str) -> None:
        """把同模型更早工况保存过的工段边界搬过来,省掉重新拉一遍。

        只在当次请求里搬 —— 搬完写进 data/config/sections.json 的当前工况键下,
        之后照常可编辑、可保存。源工况没有保存过边界就报 404,不去猜。
        """
        try:
            case_id = int(raw_id)
        except ValueError:
            self._error("工况 id 必须是整数")
            return
        try:
            payload, status = self._sections_service().inherit_sections(case_id)
        except ServiceError as exc:
            self._error(exc.message, exc.status)
            return
        self._json(payload, status)

    def _set_component_cas(self, raw_id: str) -> None:
        """手动填写某个组分的 CAS 号;body 里 cas 为空表示清除。

        为什么按**模型**存、不写回 components 表:
        组分是模型的属性,而且重读工况会整份重建 components(= 手填会被冲掉)。
        手填只补空缺 —— 该组分从 Aspen / 模型文件读得到 CAS 时,以读数为准。
        """
        try:
            case_id = int(raw_id)
        except ValueError:
            self._error("工况 id 必须是整数")
            return
        body = self._read_json_body()
        try:
            payload = self._case_service().set_component_cas(
                case_id, body.get("component"), body.get("cas")
            )
        except ServiceError as exc:
            self._error(exc.message, exc.status)
            return
        self._json(payload)

    def _stream_composition(self, conn, case_id: int, stream: str) -> None:
        """GET /api/cases/{id}/streams/{流股}/composition

        先看工况库里存过没有;没存过就去当前打开的 Aspen 现读一条(约 0.3 s)并缓存。
        组成不跟着主读取一起读 —— 全量读会让 121 条流股从 9 s 变 41 s。
        """
        from app.api import composition

        case = db.get_case(conn, case_id)
        if case is None:
            self._error(f"没有 id={case_id} 的工况", 404)
            return
        try:
            payload = composition.get(conn, case, stream)
        except composition.CompositionError as exc:
            # 409:不是接口有问题,是"现在这个状态给不了",原因原样显示给用户
            self._json({"error": str(exc), "stream": stream}, 409)
            return
        self._json(payload)

    def _sections(self, case_id: int) -> None:
        """GET /api/cases/{id}/sections —— 工段(界区)边界:草稿 + 已确认 + 合并。"""
        try:
            payload, status = self._sections_service().get_sections(case_id)
        except ServiceError as exc:
            self._error(exc.message, exc.status)
            return
        self._json(payload, status)

    def _save_sections(self, raw_id: str) -> None:
        """POST /api/cases/{id}/sections —— 保存边界(只写 data/config/,不碰工况库)。"""
        try:
            case_id = int(raw_id)
        except ValueError:
            self._error("工况 id 必须是整数")
            return
        try:
            # 先确认工况存在再解析请求体,保留原有 404 的优先级
            self._case_service().require_case(case_id)
        except ServiceError as exc:
            self._error(exc.message, exc.status)
            return
        body = self._read_json_body()
        try:
            payload, status = self._sections_service().save_sections(case_id, body)
        except ServiceError as exc:
            self._error(exc.message, exc.status)
            return
        self._json(payload, status)

    def get_cases(self, m, query):
        """GET /api/cases —— 工况列表(带来源标记 source_kind)。"""
        self._json(self._case_service().list_cases())

    def get_case(self, conn, case, m, query):
        """GET /api/cases/{id} —— 单个工况详情(首页仪表盘要用连接条数与焓平衡四态)。"""
        self._json(self._case_service().case_detail(int(m["case_id"])))

    def get_case_streams(self, conn, case, m, query):
        """GET /api/cases/{id}/streams —— 流股表。"""
        self._json(self._case_service().get_streams(int(m["case_id"])))

    def get_case_composition(self, conn, case, m, query):
        """GET /api/cases/{id}/streams/{流股}/composition —— 按需读单条流股组成。"""
        self._stream_composition(conn, int(m["case_id"]), m["stream"])

    def get_case_blocks(self, conn, case, m, query):
        """GET /api/cases/{id}/blocks —— 设备表(家族现算,老工况不用迁移)。

        泵块额外补 `motor_suggested_kw` 与功率口径:与泵选型页、Excel、AI 包同源,
        页面表格不再回落到 Aspen 轴功率口径的旧 `motor_kw`。
        """
        self._json(self._case_service().get_device_table(int(m["case_id"])))

    def get_case_connections(self, conn, case, m, query):
        """GET /api/cases/{id}/connections —— 设备 ↔ 流股连接关系。"""
        self._json(self._case_service().get_connections(int(m["case_id"])))

    def get_case_flowsheet(self, conn, case, m, query):
        """GET /api/cases/{id}/flowsheet —— 流程图数据(节点 = 设备,边 = 流股)。"""
        self._json(self._case_service().get_flowsheet(int(m["case_id"])))

    def get_case_impact(self, conn, case, m, query):
        """GET /api/cases/{id}/impact —— 报错设备的波及范围。"""
        self._json(self._case_service().get_impact(int(m["case_id"])))

    def get_case_columns(self, conn, case, m, query):
        """GET /api/cases/{id}/columns —— 塔列表。"""
        self._json(self._case_service().get_columns(int(m["case_id"])))

    def get_case_column_stages(self, conn, case, m, query):
        """GET /api/cases/{id}/columns/{块名} —— 塔逐板剖面。"""
        self._json(self._case_service().get_column_stages(int(m["case_id"]), m["block"]))

    def delete_case(self, m, query):
        """DELETE /api/cases/{id} —— 删掉一个工况及其明细。"""
        self._delete_case(m["case_id"])
