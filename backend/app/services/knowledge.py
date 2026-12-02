"""案例库领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class KnowledgeService(BaseModuleService):
    MODULE = "knowledge"
    ENTITY = "案例"
    OPERATION_TERM = "收录案例"
    ACTION_HOLD = None
    LIST_FIELDS = ["案例名称", "案由分类", "裁判结果", "收录日期", "登记编号", "负责人", "生效版本", "备注说明"]
    # 案例正文和可识别摘要只用于内部审定，不进入列表和导出。
    EXTRA_FIELDS = ["案例正文", "可识别摘要", "案号", "风险类别", "引用用途", "外发状态"]
    REQUIRED_FIELDS = ["案例名称", "案由分类", "裁判结果"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"收录案例": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
