"""风险记录领域服务：接收扫描结果、触发修正建议生成、支持按合同和风险等级查询。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class RiskEntryService(BaseModuleService):
    MODULE = "risk_entry"
    ENTITY = "风险条目"
    OPERATION_TERM = "登记风险"
    LIST_FIELDS = ["风险类型", "涉及条款", "严重程度", "处置状态", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["风险类型", "涉及条款", "严重程度"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记风险": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def query_by_contract(self, contract_name: str) -> list[dict[str, Any]]:
        """按合同名称查询关联的所有风险记录。"""
        rows = store.rows(self.MODULE)
        return [
            row for row in rows
            if contract_name in str(row.get("涉及条款", ""))
        ]

    def query_by_risk_level(self, risk_level: str) -> list[dict[str, Any]]:
        """按风险等级查询风险记录。"""
        rows = store.rows(self.MODULE)
        return [
            row for row in rows
            if row.get("严重程度") == risk_level
        ]

    def get_risk_statistics(self) -> dict[str, Any]:
        """返回风险统计汇总：按等级和处置状态分组。"""
        rows = store.rows(self.MODULE)
        by_level = {"高风险": 0, "中风险": 0, "低风险": 0}
        by_disposal: dict[str, int] = {}
        for row in rows:
            level = row.get("严重程度", "")
            if level in by_level:
                by_level[level] += 1
            disposal = row.get("处置状态", "未处置")
            by_disposal[disposal] = by_disposal.get(disposal, 0) + 1

        return {
            "total": len(rows),
            "by_level": by_level,
            "by_disposal": by_disposal,
            "pending": sum(1 for row in rows if row.get("pending")),
            "abnormal": sum(1 for row in rows if row.get("abnormal")),
        }

    def run_action(
        self, entry_id: int, action: str, certificate: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        """登记风险和采纳建议分别携带用途审定单；在 edit 上下文外执行跨模块操作。"""
        if action == "登记风险":
            verified, reason = self._require_certificate(entry_id, certificate)
            if verified is None:
                return None, reason
        with store.edit(self.MODULE):
            entry, msg = self._run_action(entry_id, action, certificate)
        # 在 edit 上下文外创建跨模块记录
        if entry and action == "登记风险":
            self._create_replacement_suggestion(entry)
            self._record_citation(entry, verified)
        return entry, msg

    def _require_certificate(
        self, entry_id: int, certificate: dict[str, Any] | None
    ) -> tuple[dict[str, Any] | None, str]:
        import app.services.usage_certificate as usage_certificate
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        category = str(entry.get("风险类别") or entry.get("风险类型") or "")
        verified, reason = usage_certificate.UsageCertificateService().verify_citation(
            certificate, category, require_public=False)
        if verified is None:
            return None, f"登记风险须携带可用的用途审定单：{reason}"
        return verified, ""

    def _record_citation(
        self, risk_entry: dict[str, Any], certificate: dict[str, Any]
    ) -> None:
        """把登记时实际使用的审定单留作风险记录的引文核验凭据。"""
        with store.edit("citation_verification"):
            rows = store.rows("citation_verification")
            entry_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
            rows.append({
                "id": entry_id,
                "风险类别": str(risk_entry.get("风险类别") or risk_entry.get("风险类型") or ""),
                "案例编号": certificate.get("案例编号", ""),
                "案例名称": certificate.get("案例名称", ""),
                "引文用途": "内部引用",
                "被引案号": certificate.get("案例文本名") or "",
                "审定单编号": certificate.get("登记编号", ""),
                "核验结果": "通过",
                "拒绝原因": "",
                "登记编号": f"CITE-{entry_id:04d}",
                "负责人": risk_entry.get("负责人", ""),
                "生效版本": risk_entry.get("生效版本", ""),
                "备注说明": f"风险记录 {risk_entry.get('登记编号', '')} 登记时引用",
                "status": "核验通过",
                "pending": False,
                "abnormal": False,
                "关联风险记录": risk_entry.get("登记编号", ""),
                "_risk_id": risk_entry.get("id"),
                "_usage_certificate": certificate,
            })

    def _run_action(
        self, entry_id: int, action: str, certificate: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        return super()._run_action(entry_id, action, certificate)

    def _create_replacement_suggestion(self, risk_entry: dict[str, Any]) -> None:
        """根据风险记录生成修正建议。"""
        resolution = risk_entry.get("_resolution", "")
        note = risk_entry.get("备注说明", "")

        with store.edit("replacement"):
            repl_rows = store.rows("replacement")
            max_id = max((int(row.get("id", 0)) for row in repl_rows), default=0) + 1

            repl_record = {
                "id": max_id,
                "原文摘录": str(risk_entry.get("涉及条款", "")),
                "风险说明": f"风险类型：{risk_entry.get('风险类型', '')}，严重程度：{risk_entry.get('严重程度', '')}",
                "修正方案": resolution or "请根据风险提示调整相关条款",
                "增补条款": "",
                "登记编号": f"REPL-{max_id:04d}",
                "负责人": risk_entry.get("负责人", "系统自动"),
                "生效版本": risk_entry.get("生效版本", ""),
                "备注说明": f"基于风险记录 {risk_entry.get('登记编号', '')} 自动生成\n{note}",
                "status": "草稿",
                "pending": True,
                "abnormal": risk_entry.get("严重程度") == "高风险",
                "_risk_id": risk_entry.get("id"),
                "_linked_risk": risk_entry.get("登记编号", ""),
            }
            repl_rows.append(repl_record)
