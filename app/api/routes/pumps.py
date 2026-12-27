"""泵域:设计扬程、水力、p_v、选型台账。

口径在 `app/design/pump.py` 与 `docs/pump-selection-plan.md`;这里只负责把
库里的数读出来、把用户填的存回去。
"""

from __future__ import annotations

import json
import math

from app.design import block_family, hydraulics, pump_line_context
from app.design import pipe as pipe_calc
from app.design import pump_selection as selection_rules
from app.design.pipe.constants import TablesNotReady
from app.store import db


class PumpRoutes:
    """泵域的路由与处理。"""

    def _set_pump_stream_pick(self, raw_id: str, block: str) -> None:
        """POST …/pumps/{位号}/streams —— 拓扑认不出唯一流股时人工指定。

        只在候选里选:不是这台泵的进出口流股一律拒,避免把别人的管子挂上来。
        空值 = 取消指定,回到自动认唯一流股。
        """
        try:
            case_id = int(raw_id)
        except ValueError:
            self._error("工况 id 必须是整数")
            return
        body = self._read_json_body()
        conn = db.open_db(self.db_path)
        try:
            blocks = [dict(b) for b in db.read_blocks(conn, case_id)]
            if not any(b.get("name") == block for b in blocks):
                self._error(f"没有设备 {block}(工况 {case_id})", 404)
                return
            conns = [dict(c) for c in db.read_connections(conn, case_id)]
            allowed = {
                "suction": {
                    str(c.get("stream"))
                    for c in conns
                    if str(c.get("block")) == block and str(c.get("direction")) == "in"
                },
                "discharge": {
                    str(c.get("stream"))
                    for c in conns
                    if str(c.get("block")) == block and str(c.get("direction")) == "out"
                },
            }
            picked = {}
            for side, key in (("suction", "suction"), ("discharge", "discharge")):
                raw = body.get(key)
                name = str(raw).strip() if raw not in (None, "") else None
                if name is not None and name not in allowed[side]:
                    self._error(
                        f"{name} 不是这台泵的{'进口' if side == 'suction' else '出口'}流股;"
                        f"可选 {', '.join(sorted(allowed[side])) or '(无)'}"
                    )
                    return
                picked[side] = name
            db.save_pump_stream_pick(
                conn,
                db.model_key(conn, case_id),
                block,
                picked["suction"],
                picked["discharge"],
            )
        finally:
            conn.close()
        self._json({"ok": True, "block": block, **picked})

    def _set_pump_pv(self, raw_id: str, block: str) -> None:
        """保存一台泵的饱和蒸气压(bar);body 里 pv_bar 为 null 表示清空。

        读取工况时会自动填 Aspen 进口流股的泡点压力,这里只用于**覆盖 / 补空**:
        例如 Aspen 没给读数,或用户要改用厂家实测值。程序本身不估算 p_v。
        """
        try:
            case_id = int(raw_id)
        except ValueError:
            self._error("工况 id 必须是整数")
            return
        body = self._read_json_body()
        raw = body.get("pv_bar")
        pv = None
        if raw not in (None, ""):
            try:
                pv = float(raw)
            except (TypeError, ValueError):
                self._error("pv_bar 必须是数字")
                return
            if not 0.0 < pv <= 500.0:
                self._error("pv_bar 须在 0~500 bar 之间且大于 0")
                return
        conn = db.open_db(self.db_path)
        try:
            if not db.set_pump_pv(conn, case_id, block, pv, source="manual"):
                self._error(f"没有设备 {block}(工况 {case_id})", 404)
                return
        finally:
            conn.close()
        self._json(
            {
                "ok": True,
                "case_id": case_id,
                "block": block,
                "pv_bar": pv,
                "pv_source": "manual" if pv is not None else None,
            }
        )

    def _pump_design(self, raw_id: str, block: str) -> None:
        """GET …/pumps/{位号}/design-head —— 手填的设计扬程修正项与管路输入。

        zeta_json 在库里是文本,这里解析成对象;坏 JSON 只让这一项为空,
        不让 ΔZ / Σhf / 管长跟着一起读不出来。
        """
        try:
            case_id = int(raw_id)
        except ValueError:
            self._error("工况 id 必须是整数")
            return
        conn = db.open_db(self.db_path)
        try:
            row = conn.execute("SELECT id FROM cases WHERE id = ?", (case_id,)).fetchone()
            if row is None:
                self._error(f"没有 id={case_id} 的工况", 404)
                return
            found = db.find_pump_design(conn, case_id, block)
            data = dict(
                found["row"] or {"dz_m": None, "hf_m": None, "l_m": None, "zeta_json": None}
            )
            source = found["source"]
            block_row = next(
                (dict(b) for b in db.read_blocks(conn, case_id) if b["name"] == block), None
            )
            selection = db.find_pump_selection(conn, case_id, block)
            lines = None
            legacy = None
            if block_row is not None:
                lines = pump_line_context.lines_for(
                    conn,
                    case_id,
                    block_row,
                    blocks=[dict(b) for b in db.read_blocks(conn, case_id)],
                    streams=[dict(r) for r in db.read_streams(conn, case_id)],
                    connections=[dict(c) for c in db.read_connections(conn, case_id)],
                    saved=selection["row"],
                )
                legacy = pump_line_context.legacy_of(conn, case_id, block)
        finally:
            conn.close()
        raw = data.get("zeta_json")
        try:
            data["zeta_json"] = json.loads(raw) if raw else None
        except (TypeError, ValueError):
            data["zeta_json"] = None
        self._json(
            {
                "ok": True,
                "block": block,
                **data,
                "source": source,
                "lines": lines,
                "legacy": legacy,
                "saved": selection["row"] or {},
            }
        )

    def _pump_hydraulics(self, raw_id: str, block_name: str) -> None:
        """GET …/pumps/{位号}/hydraulics —— 手算 Σhf 需要的输入(含管道选型内径)。

        内径优先取「管道」页同一套选型结果(od − 2×wall);标准表没录全时给空,
        让用户手填 —— 不做假设性默认值。
        """

        try:
            case_id = int(raw_id)
        except ValueError:
            self._error("工况 id 必须是整数")
            return
        conn = db.open_db(self.db_path)
        try:
            block = next(
                (dict(b) for b in db.read_blocks(conn, case_id) if b["name"] == block_name), None
            )
            if block is None:
                self._error(f"没有设备 {block_name}(工况 {case_id})", 404)
                return
            conns = [dict(c) for c in db.read_connections(conn, case_id)]
            inlet = next(
                (
                    c["stream"]
                    for c in conns
                    if c["block"] == block_name and str(c.get("direction")) == "in"
                ),
                None,
            )
            dn = od = wall = id_mm = None
            id_note = ""
            if inlet:
                try:
                    result = pipe_calc.build(
                        [dict(r) for r in db.read_streams(conn, case_id)],
                        [dict(b) for b in db.read_blocks(conn, case_id)],
                        conns,
                    )
                    row = next(
                        (r for r in result.get("rows", []) if r.get("stream") == inlet), None
                    )
                    if row:
                        dn, od, wall = row.get("dn"), row.get("od_mm"), row.get("wall_mm")
                        if od and wall:
                            id_mm = round(od - 2 * wall, 2)
                        else:
                            # 标准档位里没有合适规格(内径超 DN600 等),管道页也是这么记的
                            id_note = str(row.get("reason") or "")
                    else:
                        miss = result.get("missing") or []
                        hit = next(
                            (m for m in miss if isinstance(m, dict) and m.get("stream") == inlet),
                            None,
                        )
                        if hit:
                            id_note = str(hit.get("reason") or "")
                except TablesNotReady:
                    # 标准表没录入(打包版 data/ 里没有 preview/std/ 时就这样):
                    # 内径算不出来,但必须说清原因,否则页面只留一个空白输入框
                    id_note = "标准表未录入:无法确定内径。导入入口:首页 › 标准表"
                except Exception:
                    pass  # 标准表没录全 / 缺数据:不给默认内径,前端手填
        finally:
            conn.close()
        self._json(
            {
                "ok": True,
                "block": block_name,
                "inlet_stream": inlet,
                "flow_m3h": block.get("flow_m3h"),
                "rho_kgm3": block.get("rho_kgm3"),
                "mu_cp": block.get("mu_cp"),
                "dn": dn,
                "od_mm": od,
                "wall_mm": wall,
                "id_mm": id_mm,
                "id_note": id_note,
                "eps_default_mm": hydraulics.EPS_DEFAULT_MM,
            }
        )

    def _pump_head_loss(self, raw_id: str, block_name: str) -> None:
        """POST …/pumps/{位号}/head-loss —— 按管路参数算 Σhf(只算,不存)。

        需要 body 至少给 `l_m` 与 `zeta_sum`;内径/粘度/粗糙度可覆盖。返回 u / Re / λ / Σhf。
        缺什么就在 `missing` 里列出来,不返回半真半假的结果。
        """

        try:
            case_id = int(raw_id)
        except ValueError:
            self._error("工况 id 必须是整数")
            return
        body = self._read_json_body()

        def pick(key: str, lo: float, hi: float):
            raw = body.get(key)
            if raw in (None, ""):
                return None
            try:
                val = float(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} 必须是数字") from exc
            if not lo <= val <= hi:
                raise ValueError(f"{key} 超出合理范围({lo}~{hi})")
            return val

        try:
            l_m = pick("l_m", 0.0, 100000.0)
            zeta = pick("zeta_sum", 0.0, 10000.0)
            d_mm = pick("d_mm", 1.0, 5000.0)
            eps = pick("eps_mm", 0.0, 50.0)
            mu = pick("mu_cp", 0.0001, 1e6)
            lam_manual = pick("lam", 0.0001, 1.0)
        except ValueError as exc:
            self._error(str(exc))
            return
        method = str(body.get("method") or hydraulics.METHOD_COLEBROOK).strip().lower()
        if method not in (
            hydraulics.METHOD_COLEBROOK,
            hydraulics.METHOD_GU,
            hydraulics.METHOD_MANUAL,
        ):
            self._error("method 只能是 colebrook / gu / manual")
            return
        side = str(body.get("side") or "").strip().lower() or None
        if side not in (None, "suction", "discharge"):
            self._error("side 只能是 suction / discharge")
            return

        conn = db.open_db(self.db_path)
        try:
            block = next(
                (dict(b) for b in db.read_blocks(conn, case_id) if b["name"] == block_name), None
            )
            if block is None:
                self._error(f"没有设备 {block_name}(工况 {case_id})", 404)
                return
            flow = block.get("flow_m3h")
            rho = block.get("rho_kgm3")
            mu_default = block.get("mu_cp")
            if side:
                lines = pump_line_context.lines_for(
                    conn,
                    case_id,
                    block,
                    streams=[dict(r) for r in db.read_streams(conn, case_id)],
                    connections=[dict(c) for c in db.read_connections(conn, case_id)],
                )
                line = lines.get(side) or {}
                flow = line.get("flow_m3h")
                rho = line.get("rho_kgm3")
                mu_default = line.get("mu_cp")
                d_mm = d_mm or line.get("id_mm")
                if d_mm is None:
                    self._error(f"{side} 侧没有可用内径:先在「管道」页选型,或手填 d_mm", 409)
                    return
        finally:
            conn.close()

        result = hydraulics.solve(
            vol_m3h=flow,
            rho_kgm3=rho,
            mu_cp=mu if mu is not None else mu_default,
            id_mm=d_mm,
            l_m=l_m,
            zeta_sum=zeta,
            eps_mm=eps,
            method=method,
            lam_manual=lam_manual,
        )
        # 缺项由 hydraulics.solve 统一报(它同时知道流量/密度/粘度/内径缺不缺),
        # 这里不再重复 append,否则同一个缺失项会出现两次
        self._json({"ok": True, "block": block_name, "side": side, **result})

    def _set_pump_design(self, raw_id: str, block: str) -> None:
        """POST …/pumps/{位号}/design-head —— 存 ΔZ、Σhf 与算 Σhf 的人填输入。

        工具只负责 `H = 压升扬程 + ΔZ + Σhf` 的加法和 1.1 取整,**不估算这几项**
        (ΔZ 是标高几何,Σhf 要管长/管件/λ,都属于人工程序)。
        管长 L 与管件数量只做校验和持久化,不替用户补默认数量;全部为空 = 清除。
        λ 口径只存用户的白名单选择,不替用户挑公式。
        """

        try:
            case_id = int(raw_id)
        except ValueError:
            self._error("工况 id 必须是整数")
            return
        body = self._read_json_body()

        def pick(key: str):
            raw = body.get(key)
            if raw in (None, ""):
                return None
            try:
                val = float(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} 必须是数字") from exc
            if not -1000.0 <= val <= 5000.0:
                raise ValueError(f"{key} 超出合理范围(-1000~5000 m)")
            return val

        # 与前端 PUMP_FITTINGS 的 key 对齐;前端加管件时这里要同步
        fitting_keys = ("el90", "gate", "globe", "check", "reducer")
        # 手填覆盖的自动取值:原本刷新即丢,现在随设计扬程一起存;缺项不补默认值
        override_keys = ("id_mm", "mu_cp", "eps_mm")

        def pick_zeta() -> str | None:
            """管件数量 + 手填 Σζ + 覆盖值 → JSON 文本;全空返回 None(不落空记录)。"""
            raw = body.get("zeta_json")
            if raw in (None, ""):
                return None
            if not isinstance(raw, dict):
                raise ValueError("zeta_json 必须是对象")
            zsum = raw.get("zeta_sum")
            if zsum is not None:
                if isinstance(zsum, bool) or not isinstance(zsum, (int, float)):
                    raise ValueError("zeta_sum 必须是数字")
                if not 0 <= float(zsum) <= 100000:
                    raise ValueError("zeta_sum 超出合理范围(0~100000)")
            fits = raw.get("fittings") or {}
            if not isinstance(fits, dict):
                raise ValueError("fittings 必须是对象")
            clean: dict[str, int] = {}
            for key, val in fits.items():
                if key not in fitting_keys:
                    raise ValueError(f"不认识的管件:{key}")
                if isinstance(val, bool) or not isinstance(val, int) or not 0 <= val <= 10000:
                    raise ValueError(f"{key} 的数量必须是 0~10000 的整数")
                clean[key] = val
            ov = raw.get("overrides") or {}
            if not isinstance(ov, dict):
                raise ValueError("overrides 必须是对象")
            clean_ov: dict[str, float] = {}
            for key, val in ov.items():
                if key not in override_keys:
                    raise ValueError(f"不认识的覆盖项:{key}")
                if val in (None, ""):
                    continue
                if isinstance(val, bool) or not isinstance(val, (int, float)):
                    raise ValueError(f"{key} 必须是数字")
                if not 0 < float(val) <= 100000:
                    raise ValueError(f"{key} 超出合理范围(0~100000]")
                clean_ov[key] = float(val)
            lam = raw.get("lambda") or {}
            if not isinstance(lam, dict):
                raise ValueError("lambda 必须是对象")
            method = str(lam.get("method") or hydraulics.METHOD_COLEBROOK).strip().lower()
            if method not in (
                hydraulics.METHOD_COLEBROOK,
                hydraulics.METHOD_GU,
                hydraulics.METHOD_MANUAL,
            ):
                raise ValueError("lambda.method 只能是 colebrook / gu / manual")
            lam_raw = lam.get("manual")
            if lam_raw in (None, ""):
                lam_manual = None
            elif isinstance(lam_raw, bool) or not isinstance(lam_raw, (int, float)):
                raise ValueError("lambda.manual 必须是数字")
            elif not 0.0001 <= float(lam_raw) <= 1.0:
                raise ValueError("lambda.manual 超出合理范围(0.0001~1.0)")
            else:
                lam_manual = float(lam_raw)
            # 默认口径 + 没手填值时不落这个 key,免得给每台泵都留一条空挂账
            clean_lam = (
                {"method": method, "manual": lam_manual}
                if method != hydraulics.METHOD_COLEBROOK or lam_manual is not None
                else {}
            )
            if zsum is None and not any(clean.values()) and not clean_ov and not clean_lam:
                return None
            payload = {"zeta_sum": zsum, "fittings": clean, "overrides": clean_ov}
            if clean_lam:
                payload["lambda"] = clean_lam
            return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

        try:
            dz_m, hf_m = pick("dz_m"), pick("hf_m")
            l_m = pick("l_m")
            if l_m is not None and l_m < 0:
                raise ValueError("l_m 不能为负")
            zeta_json = pick_zeta()
        except ValueError as exc:
            self._error(str(exc))
            return
        conn = db.open_db(self.db_path)
        try:
            row = conn.execute("SELECT id FROM cases WHERE id = ?", (case_id,)).fetchone()
            if row is None:
                self._error(f"没有 id={case_id} 的工况", 404)
                return
            key = db.model_key(conn, case_id)
            if not key:
                self._error("这个工况没有可用的模型身份,无法挂手填值")
                return
            db.save_pump_design(conn, key, block, dz_m, hf_m, l_m, zeta_json)
        finally:
            conn.close()
        self._json(
            {
                "ok": True,
                "block": block,
                "dz_m": dz_m,
                "hf_m": hf_m,
                "l_m": l_m,
                "zeta_json": json.loads(zeta_json) if zeta_json else None,
            }
        )

    def _pump_selection(self, raw_id: str, block: str) -> None:
        """GET …/pumps/{位号}/selection —— 台账手填结果 + 实时设计点 + 三态。

        数值一律按当前工况实时算(不落库、不从外部 Excel 导入);台账只回
        人工决定的字段。三态里的「无法判定」必须写明缺什么。
        """

        try:
            case_id = int(raw_id)
        except ValueError:
            self._error("工况 id 必须是整数")
            return
        conn = db.open_db(self.db_path)
        try:
            row = conn.execute(
                "SELECT * FROM blocks WHERE case_id = ? AND name = ?", (case_id, block)
            ).fetchone()
            if row is None:
                self._error(f"没有位号 {block} 的泵", 404)
                return
            design_found = db.find_pump_design(conn, case_id, block)
            selection_found = db.find_pump_selection(conn, case_id, block)
            blocks = [dict(b) for b in db.read_blocks(conn, case_id)]
            lines = pump_line_context.lines_for(
                conn,
                case_id,
                dict(row),
                blocks=blocks,
                streams=[dict(r) for r in db.read_streams(conn, case_id)],
                connections=[dict(c) for c in db.read_connections(conn, case_id)],
                saved=selection_found["row"],
            )
            view = selection_rules.compute_view(
                dict(row), design_found["row"], selection_found["row"], lines=lines
            )
            sources = {"selection": selection_found["source"], "design": design_found["source"]}
        finally:
            conn.close()
        self._json(
            {
                "ok": True,
                "block": block,
                "saved": selection_found["row"] or {},
                **view,
                "sources": sources,
            }
        )

    def _set_pump_selection(self, raw_id: str, block: str) -> None:
        """POST …/pumps/{位号}/selection —— 整份提交人工决定的字段。

        不收任何计算值(流量 / 扬程 / NPSHₐ / 三态),那些由 GET 实时算;
        也就不存在「外部 Excel 数值进库」这条路径。
        """
        try:
            case_id = int(raw_id)
        except ValueError:
            self._error("工况 id 必须是整数")
            return
        body = self._read_json_body()
        text_fields = ("model_no", "pump_name", "material", "note")
        num_fields = ("motor_kw", "npshr_m", "margin_m")
        values: dict = {}
        try:
            for field in text_fields:
                raw = body.get(field)
                if raw in (None, ""):
                    values[field] = None
                elif not isinstance(raw, str):
                    raise ValueError(f"{field} 必须是文字")
                elif len(raw) > 200:
                    raise ValueError(f"{field} 太长(最多 200 字)")
                else:
                    values[field] = raw.strip()
            qty = body.get("qty")
            if qty in (None, ""):
                values["qty"] = None
            elif isinstance(qty, bool) or not isinstance(qty, int) or not 1 <= qty <= 999:
                raise ValueError("qty 必须是 1~999 的整数")
            else:
                values["qty"] = qty
            basis = body.get("npsh_basis")
            if basis in (None, ""):
                values["npsh_basis"] = None
            elif basis not in ("flange", "surface"):
                raise ValueError("npsh_basis 只能是 flange(泵口)或 surface(上游液面)")
            else:
                values["npsh_basis"] = basis
            for field in num_fields:
                raw = body.get(field)
                if raw in (None, ""):
                    values[field] = None
                    continue
                if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                    raise ValueError(f"{field} 必须是数字")
                if not 0 <= float(raw) <= 100000:
                    raise ValueError(f"{field} 超出合理范围(0~100000)")
                values[field] = float(raw)
            p_surf = body.get("p_surface_bar")
            if p_surf in (None, ""):
                values["p_surface_bar"] = None
            elif (
                isinstance(p_surf, bool)
                or not isinstance(p_surf, (int, float))
                or not 0 < float(p_surf) <= 500
            ):
                raise ValueError("p_surface_bar 须在 0~500 bar(绝压)之间且大于 0")
            else:
                values["p_surface_bar"] = float(p_surf)
            for field in ("cv_dp_bar", "equip_dp_bar"):
                raw = body.get(field)
                if raw in (None, ""):
                    values[field] = None
                elif (
                    isinstance(raw, bool)
                    or not isinstance(raw, (int, float))
                    or not 0 <= float(raw) <= 1000
                ):
                    raise ValueError(f"{field} 须在 0~1000 bar 之间")
                else:
                    values[field] = float(raw)
        except ValueError as exc:
            self._error(str(exc))
            return
        conn = db.open_db(self.db_path)
        try:
            row = conn.execute("SELECT id FROM cases WHERE id = ?", (case_id,)).fetchone()
            if row is None:
                self._error(f"没有 id={case_id} 的工况", 404)
                return
            key = db.model_key(conn, case_id)
            if not key:
                self._error("这个工况没有可用的模型身份,无法挂台账")
                return
            db.save_pump_selection(conn, key, block, values)
        finally:
            conn.close()
        self._json({"ok": True, "block": block, "saved": values})

    def _inherit_pump_pv(self, raw_id: str) -> None:
        """把同一模型更早工况填过的 p_v 按位号沿用过来(只填空行,不覆盖手填值)。"""
        try:
            case_id = int(raw_id)
        except ValueError:
            self._error("工况 id 必须是整数")
            return
        conn = db.open_db(self.db_path)
        try:
            result = db.inherit_pump_pv(conn, case_id)
        finally:
            conn.close()
        if result is None:
            self._error(f"没有 id={case_id} 的工况", 404)
            return
        if result["source_case_id"] is None:
            self._error(
                "没有可沿用的工况:需要同一个模型文件(同文件路径)、且更早的工况里填过 p_v", 404
            )
            return
        payload = {"ok": True, "case_id": case_id, **result}
        self._json(payload)

    def get_pump_spec(self, m, query):
        """GET /api/pump-spec —— 泵口径常量(前端算 NPSHₐ 与悬浮说明用)。"""
        from app.design import pump

        self._json(pump.spec())

    def get_pump_prompt(self, m, query):
        """GET /api/pump-prompt —— 「复制选泵提示词」的正文(唯一来源在 design)。"""
        from app.design import pump_prompt

        self._json(
            {"version": pump_prompt.PROMPT_VERSION, "text": pump_prompt.PUMP_SELECTION_PROMPT}
        )

    def get_pump_hydraulics(self, conn, case, m, query):
        """GET /api/cases/{id}/pumps/{块名}/hydraulics —— 管路阻力 Re / λ / Σhf。"""
        self._pump_hydraulics(m["case_id"], m["block"])

    def get_pump_design(self, conn, case, m, query):
        """GET /api/cases/{id}/pumps/{块名}/design-head —— 设计扬程辅助。"""
        self._pump_design(m["case_id"], m["block"])

    def get_pump_selection(self, conn, case, m, query):
        """GET /api/cases/{id}/pumps/{块名}/selection —— 选型台账。"""
        self._pump_selection(m["case_id"], m["block"])

    def post_pump_pv(self, m, query):
        """POST /api/cases/{id}/pumps/{块名}/pv —— 保存饱和蒸气压。"""
        self._set_pump_pv(m["case_id"], m["block"])

    def post_pump_design(self, m, query):
        """POST /api/cases/{id}/pumps/{块名}/design-head —— 保存设计扬程参数。"""
        self._set_pump_design(m["case_id"], m["block"])

    def post_pump_streams(self, m, query):
        """POST /api/cases/{id}/pumps/{块名}/streams —— 人工指定两侧流股。"""
        self._set_pump_stream_pick(m["case_id"], m["block"])

    def post_pump_selection(self, m, query):
        """POST /api/cases/{id}/pumps/{块名}/selection —— 保存选型台账。"""
        self._set_pump_selection(m["case_id"], m["block"])

    def post_pump_head_loss(self, m, query):
        """POST /api/cases/{id}/pumps/{块名}/head-loss —— 保存管路阻力。"""
        self._pump_head_loss(m["case_id"], m["block"])

    def post_pump_inherit_pv(self, m, query):
        """POST /api/cases/{id}/pumps/inherit-pv —— 从同模型更早工况沿用 p_v。"""
        self._inherit_pump_pv(m["case_id"])

    def get_export_pumps_docx(self, conn, case, m, query):
        """GET /api/cases/{id}/pumps.docx —— 泵选型 Word(?mode=initial 为初算简表)。"""
        from app.export import pump_schedule

        case_id = int(m["case_id"])
        raw_mode = query.get("mode")
        mode = raw_mode[0] if isinstance(raw_mode, (list, tuple)) else raw_mode
        try:
            if mode == "initial":
                data, filename = pump_schedule.build_pump_initial_docx(conn, case_id)
            else:
                data, filename = pump_schedule.build_pump_docx(conn, case_id)
        except LookupError as exc:
            self._error(str(exc), 404)
            return
        except ImportError:
            self._error(
                "服务器没有安装 python-docx,无法导出 Word。请先 pip install python-docx",
                500,
            )
            return

        self.send_response(200)
        self.send_header(
            "Content-Type",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # ------------------------------------------------------------ 厂商曲线库

    def get_pump_catalog(self, m, query):
        """GET /api/pump-catalog —— 当前曲线库元信息与曲线摘要。"""
        conn = db.open_db(self.db_path)
        try:
            status = db.pump_catalog_status(conn)
        finally:
            conn.close()
        self._json({"ok": True, **status})

    def post_pump_catalog(self, m, query):
        """POST /api/pump-catalog —— 导入厂商曲线 CSV 或中联官网 CSV/XLSX(解析校验后单事务替换)。

        支持两种请求体:
          * `{csv_text, source_name}`:文本 CSV(旧契约,严格单曲线规则);
          * `{file_b64, filename}`:base64 文件字节(.csv 自动识别 UTF-8/GBK 与中联 12 列格式;
            .xlsx 用 openpyxl 读首表)。
        """
        from app.design import pump_catalog as catalog_rules

        body = self._read_json_body(max_bytes=12 * 1024 * 1024)
        if not isinstance(body, dict):
            self._error("请求体必须是 JSON 对象")
            return
        try:
            if isinstance(body.get("file_b64"), str):
                parsed = catalog_rules.parse_catalog_b64(
                    str(body.get("filename") or ""), body["file_b64"]
                )
                curves = parsed["curves"]
                row_count = parsed["row_count"]
                source_kind = parsed["source_kind"]
                skipped_count = parsed["skipped_count"]
            elif isinstance(body.get("csv_text"), str):
                curves, row_count = catalog_rules.parse_catalog_csv(body["csv_text"])
                source_kind = "generic"
                skipped_count = 0
            else:
                self._error("请求体必须包含 csv_text 或 file_b64 字段")
                return
        except ValueError as exc:
            self._error(str(exc), 400)
            return
        source_name = str(
            body.get("filename") or body.get("source_name") or "pump-catalog.csv"
        ).strip()[:200]
        conn = db.open_db(self.db_path)
        try:
            db.save_pump_catalog(conn, source_name, curves, row_count, source_kind, skipped_count)
            status = db.pump_catalog_status(conn)
        finally:
            conn.close()
        self._json({"ok": True, **status})

    def delete_pump_catalog(self, m, query):
        """DELETE /api/pump-catalog —— 清空用户导入的曲线库。"""
        conn = db.open_db(self.db_path)
        try:
            db.clear_pump_catalog(conn)
        finally:
            conn.close()
        self._json({"ok": True})

    def get_pump_catalog_template(self, m, query):
        """GET /api/pump-catalog-template —— 下载曲线 CSV 模板(UTF-8 BOM)。"""
        from app.design import pump_catalog as catalog_rules

        data = ("\ufeff" + catalog_rules.TEMPLATE_CSV).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", 'attachment; filename="pump-catalog-template.csv"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def get_pump_catalog_match(self, conn, case, m, query):
        """GET /api/cases/{id}/pumps/{block}/catalog-match —— 按当前工况匹配曲线库。"""
        from app.design import pump_catalog as catalog_rules

        case_id = int(m["case_id"])
        block = m["block"]
        status = db.pump_catalog_status(conn)
        block_row = next(
            (dict(b) for b in db.read_blocks(conn, case_id) if b["name"] == block), None
        )
        if block_row is None:
            self._error(f"没有位号 {block} 的设备", 404)
            return

        def _empty(note: str) -> dict:
            return {
                "available": bool(status["available"]),
                "ok": False,
                "block": block,
                "source_name": status.get("source_name"),
                "imported_at": status.get("imported_at"),
                "candidates": [],
                "counts": {"ok": 0, "reference": 0, "fail": 0},
                "note": note,
            }

        if block_family.family_of_block(block_row) != "pump":
            self._json(_empty(f"{block} 不是泵设备,不做泵曲线匹配"))
            return
        if not status["available"]:
            self._json(_empty("尚未导入厂商曲线 CSV,可先下载模板按格式导入"))
            return

        def qfloat(name: str, lo: float, hi: float):
            raw = query.get(name)
            if isinstance(raw, (list, tuple)):
                raw = raw[0] if raw else None
            if raw in (None, ""):
                return None
            try:
                val = float(raw)
            except (TypeError, ValueError):
                raise ValueError(f"{name} 必须是数字") from None
            if not math.isfinite(val) or not (lo <= val <= hi):
                raise ValueError(f"{name} 须在 {lo:g}~{hi:g} 之间")
            return val

        try:
            flow_ov = qfloat("flow_m3h", 1e-6, 1e7)
            head_ov = qfloat("design_head_m", 1e-6, 1e5)
            hm_ov = qfloat("head_margin", 0.0, 0.5)
            limit_q = qfloat("limit", 1, 50)
        except ValueError as exc:
            self._error(str(exc), 400)
            return

        saved = db.find_pump_selection(conn, case_id, block)["row"]
        lines = pump_line_context.lines_for(conn, case_id, block_row, saved=saved)
        view = selection_rules.compute_view(block_row, None, saved, lines=lines)
        suc = lines.get("suction") or {}
        flow_val = (
            flow_ov
            if flow_ov is not None
            else (suc.get("flow_m3h") if suc.get("flow_m3h") is not None else view.get("flow_m3h"))
        )
        design_h = view.get("design_head_m")
        head_used_note = ""
        if head_ov is not None:
            head_val = head_ov
        elif design_h is not None:
            head_val = design_h
        else:
            # 管段 L/Σζ/ΔZ 未填齐时设计扬程为空,回退 Aspen 压升扬程 HEAD_CAL 供选型参考,
            # 并在结果里明示未计入外部管损与位差(不拿 None 直接拒绝选泵)。
            head_val = (lines.get("totals") or {}).get("head_m") or block_row.get("head_m")
            if head_val is not None:
                head_used_note = (
                    "管段参数未齐、设计扬程缺失,本次回退用 Aspen 压升扬程 HEAD_CAL 匹配"
                    "(未含外部管损与位差,填齐管段或手输设计扬程后可重算)"
                )
        rho_val = suc.get("rho_kgm3") or block_row.get("rho_kgm3")
        margin_m = view.get("margin_used_m") if view.get("margin_used_m") is not None else 0.5
        duty = {
            "flow_m3h": flow_val,
            "design_head_m": head_val,
            "head_margin": (hm_ov if hm_ov is not None else catalog_rules.DEFAULT_HEAD_MARGIN),
            "npsh_a_m": view.get("npsh_a_corrected_m"),
            "npsh_margin_m": margin_m,
            "rho_kgm3": rho_val,
        }
        catalog = db.read_pump_catalog(conn) or {"curves": []}
        result = catalog_rules.evaluate_catalog(catalog["curves"], duty, limit=int(limit_q or 10))
        result.update(
            {
                "block": block,
                "source_name": status.get("source_name"),
                "imported_at": status.get("imported_at"),
                "source_kind": status.get("source_kind"),
                "basis": {
                    "design_head_m": view.get("design_head_m"),
                    "selection_head_m": view.get("selection_head_m"),
                    "npsh_a_eff_m": view.get("npsh_a_corrected_m"),
                    "npsh_basis": view.get("npsh_basis"),
                    "margin_used_m": margin_m,
                    "head_used_note": head_used_note,
                },
            }
        )
        self._json(result)
