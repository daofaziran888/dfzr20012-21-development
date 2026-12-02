"""引文核验单领域服务：在解释某项自动识别风险前，核验案例能否用于该项论点。

内部类比只核内部引用授权；对外解释还要核对外解释授权和可公开范围。
两种用途分别校验，不能用一张单同时放行。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.usage_certificate import UsageCertificateService, certificate_code
from app.store import store

EXTERNAL_USAGE = "对外解释"
INTERNAL_USAGE = "内部引用"


class CitationVerificationService(BaseModuleService):
    MODULE = "citation_verification"
    ENTITY = "引文核验单"
    OPERATION_TERM = "核验引文"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "风险类别", "案例编号", "案例名称", "引文用途", "被引案号",
        "审定单编号", "核验结果", "拒绝原因", "登记编号",
        "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["风险类别", "案例编号", "引文用途"]
    EXTRA_FIELDS = ["案例正文", "可识别摘要", "风险类型", "关联风险记录"]
    STATUS_ORDER = ["草稿", "待核验", "核验通过", "核验驳回", "已撤回"]
    ACTION_RULES = {
        "提交核验": "待核验", "核验通过": "核验通过",
        "核验驳回": "核验驳回", "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["核验驳回", "撤回记录"]

    @property
    def certificates(self) -> UsageCertificateService:
        return UsageCertificateService()

    def _certificate_from(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        code = str(entry.get("审定单编号") or "").strip()
        if not code:
            return None
        return next(
            (
                row for row in store.rows("usage_certificate")
                if row.get("登记编号") == code
            ),
            None,
        )

    def verify(
        self, risk_category: str, certificate: dict[str, Any] | None,
        require_public: bool,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """校验一条引文；返回 (是否通过, 拒绝原因, 核准的审定单)。"""
        if not str(risk_category or "").strip():
            return False, "缺少风险类别，无法判定案例能否用于该项论点", None
        approved, reason = self.certificates.verify_citation(
            certificate, risk_category, require_public=require_public)
        if approved is None:
            return False, reason, None
        return True, "", approved

    def run_action(
        self, entry_id: int, action: str, certificate: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action != "核验通过":
            return super().run_action(entry_id, action, certificate)

        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            certificate = certificate or self._certificate_from(entry)
            require_public = entry.get("引文用途") == EXTERNAL_USAGE
            ok, reason, approved = self.verify(
                entry.get("风险类别", ""), certificate, require_public)
            if ok and approved is not None:
                cited = {
                    part.strip() for part in str(entry.get("案例编号") or "")
                    .replace("；", "、").replace(",", "、").split("、")
                    if part.strip()
                }
                if cited and str(approved.get("案例编号") or "") not in cited:
                    ok = False
                    reason = (
                        f"引文核验单引用的案例为「{'、'.join(sorted(cited))}」，"
                        f"与审定单{certificate_code(approved)}核准的案例"
                        f"「{approved.get('案例编号')}」不一致")
            if not ok:
                entry["核验结果"] = "驳回"
                entry["拒绝原因"] = reason
                entry["status"] = "核验驳回"
                entry["pending"] = True
                entry["abnormal"] = True
                return None, reason
            entry["核验结果"] = "通过"
            entry["拒绝原因"] = ""
            entry["审定单编号"] = approved.get("登记编号", "")
            entry["案例名称"] = approved.get("案例名称", "")
            entry["status"] = "核验通过"
            entry["pending"] = False
            entry["abnormal"] = False
            # 外发结果只带可公开字段；正文、案号和可识别摘要留在本模块。
            if require_public:
                public_case = self.certificates.resolve_public_case(
                    approved.get("案例编号"))
                entry["_外发可引用摘要"] = public_case or {}
                entry["案例正文"] = ""
                entry["可识别摘要"] = ""
            else:
                entry["_外发可引用摘要"] = None
            entry["_approved_certificate"] = {
                key: approved.get(key)
                for key in ("登记编号", "案例编号", "案例名称", "用途",
                            "适用风险类别", "可识别范围")
            }
            return entry, (
                f"引文核验通过：案例{certificate_code(approved)}"
                f"（审定单{approved.get('登记编号', '')}）可用于"
                f"「{entry.get('引文用途')}」中的「{entry.get('风险类别')}」"
            )
