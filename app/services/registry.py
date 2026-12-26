"""来源适配器默认注册表(组合根)。

`bkp_source` / `template_source` 都依赖 `sources` 的 `SnapshotBundle` 等契约;
若把默认注册工厂放回 `sources.py`,服务层内部会形成 import 环
(`sources → bkp_source → sources`,被 `tests/test_architecture.py` 拦下)。
因此把「把哪些适配器装进注册表」这段组装逻辑单独放这里:它只依赖 `sources`
与适配器,适配器不再反向依赖它。

惰性 import:只有第一次构造默认注册表时才加载 `openpyxl` 等可选依赖。
"""

from __future__ import annotations

from app.services.sources import SourceRegistry


def default_source_registry() -> SourceRegistry:
    """注册全部离线来源适配器:已运行 `.bkp`、CSV/ZIP 模板、Excel 模板。"""
    from app.services.bkp_source import AspenBkpSourceAdapter
    from app.services.template_source import CsvTemplateSourceAdapter, XlsxTemplateSourceAdapter

    registry = SourceRegistry()
    registry.register(AspenBkpSourceAdapter())
    registry.register(CsvTemplateSourceAdapter())
    registry.register(XlsxTemplateSourceAdapter())
    return registry
