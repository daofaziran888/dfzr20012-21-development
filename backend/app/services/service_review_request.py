"""送审请求领域服务：正式送审须关联实际允许的内审说明和签约方版本。

请求被签收时按请求自身的用途逐项复核：内部送审只核内部引用授权，
对外送审还要核公开范围并禁止 C7。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class ServiceReviewRequestService(BaseModuleService):
    MODULE = "service_review_request"
    ENTITY = "送审请求"
    OPERATION_TERM = "提交送审"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "送审事项", "送审用途", "内审说明编号", "签约方版本",
        "签约方确认版本", "申请编号", "关联风险记录",
        "关联修正建议", "审定单编号", "登记编号",
        "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["送审事项", "送审用途"]
    STATUS_ORDER = ["草稿", "待送审", "已送审", "已签收", "已撤回"]
    ACTION_RULES = {"提交送审": "待送审", "送出": "已送审", "签收": "已签收", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    @staticmethod
    def _certificates() -> Any:
        import app.services.usage_certificate as usage_certificate

        return usage_certificate.UsageCertificateService()

    def _related(self, entry: dict[str, Any], field: str) -> dict[str, Any] | None:
        code = str(entry.get(field) or "").strip()
        if not code:
            return None
        module = "internal_explanation" if field == "内审说明编号" else field
        rows = store.rows(module)
        return next((row for row in rows if row.get("登记编号") == code), None)

    def check_links(self, entry: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
        """核验正式送审所关联的内审说明和签约方版本是否实际允许。"""
        explanation = self._related(entry, "内审说明编号")
        if explanation is None:
            return False, "送审请求未关联内审说明编号", {}
        if explanation.get("status") != "已签出" or not explanation.get("可签出"):
            return False, (
                f"内审说明 {explanation.get('登记编号', '')} 未签出，"
                "不能作为正式送审所实际使用的说明"), {}

        party_version = str(entry.get("签约方版本") or "").strip()
        party_shop = str(entry.get("签约方确认版本") or "").strip()
        if not party_version:
            return False, "送审请求缺少签约方版本", {}
        if not party_shop:
            return False, "签约方尚未确认版本，不能正式送审", {}
        if party_shop != party_version:
            return False, (
                f"签约方确认版本为 {party_shop}，与拟送审版本 {party_version} 不一致"), {}

        require_public = entry.get("送审用途") == "对外解释"
        certificates = self._certificates()
        for citation in explanation.get("引用案例") or []:
            certificate = citation.get("审定单") or {}
            registered, reason = certificates.verify_citation(
                certificate, citation.get("风险类别", ""),
                require_public=require_public)
            if registered is None:
                return False, f"送审引文未取得授权：{reason}", {}
        return True, "", {
            "内审说明": explanation.get("登记编号", ""),
            "内审说明实际引文": [
                dict(citation) for citation in explanation.get("实际使用引文") or []
            ],
            "签约方版本": party_version,
            "送审用途": entry.get("送审用途", ""),
        }

    def run_action(
        self, entry_id: int, action: str, certificate: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action not in ("送出", "签收"):
            return super().run_action(entry_id, action, certificate)
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            ok, reason, snapshot = self.check_links(entry)
            if not ok:
                entry["abnormal"] = True
                entry["pending"] = True
                return None, reason
            entry["status"] = "已签收" if action == "签收" else "已送审"
            entry["pending"] = False
            entry["abnormal"] = False
            entry["_送审凭据"] = snapshot
            return entry, f"{self.ENTITY}已{action}"
