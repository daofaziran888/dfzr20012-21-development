"""用途审定单领域服务：登记案例的可用用途、风险类别和可外发范围。

一张审定单只覆盖一个用途。案例同时涉及多个风险类别时，每个类别都要在
「适用风险类别」中逐项写明；只有与论点实际相关的类别才能被引用，
同一裁判中提到的其他争议不能借用本单冒充已核准的理由。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

USAGES = ["内部引用", "对外解释"]
SCOPES = ["内部", "公开"]
# 明确不得外发的案例（按案例编号/案号标识）。
EXTERNAL_BLOCKED_CASE_IDS = {"C7", "CASE-C7", "案例C7"}
# 案例库可以随生成结果公开的字段；正文、案号和内部摘要不在其列。
PUBLIC_CASE_FIELDS = ["案例名称", "案由分类", "裁判结果"]


def certificate_code(certificate: dict[str, Any]) -> str:
    return str(
        certificate.get("登记编号")
        or certificate.get("案例编号")
        or "—"
    )


class UsageCertificateService(BaseModuleService):
    MODULE = "usage_certificate"
    ENTITY = "用途审定单"
    OPERATION_TERM = "核定用途"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "用途", "案例编号", "案例名称", "适用风险类别",
        "可识别范围", "外发许可", "申请编号", "关联风险记录",
        "关联修正建议", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["用途", "案例编号", "可识别范围"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    # 只有已确认的审定单可以作为凭据；待确认、已撤回都不能被引用。
    APPROVED_STATUS = "已确认"
    ACTION_RULES = {"核定用途": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ------------------------------------------------------------------
    # 审定口径
    # ------------------------------------------------------------------
    @staticmethod
    def normalize_risk_categories(value: Any) -> list[str]:
        if isinstance(value, (list, tuple)):
            parts = [str(part) for part in value]
        else:
            parts = str(value or "").replace("；", "、").replace(",", "、").split("、")
        return [part.strip() for part in parts if part.strip()]

    @staticmethod
    def normalize_scope(value: Any) -> str:
        scope = str(value or "").strip()
        if scope in ("公开", "外发", "可公开引用", "可外发"):
            return "公开"
        return "内部"

    def _case(self, case_id: Any) -> dict[str, Any] | None:
        return next(
            (
                row for row in store.rows("knowledge")
                if str(row.get("id")) == str(case_id)
                or row.get("登记编号") == str(case_id)
            ),
            None,
        )

    def is_externally_blocked(self, certificate: dict[str, Any]) -> bool:
        """案例编号、案号命中 C7 或明确列入禁外发清单时，外发一律拒绝。"""
        case_id = str(certificate.get("案例编号") or "").strip()
        if case_id in EXTERNAL_BLOCKED_CASE_IDS:
            return True
        if str(certificate.get("案号") or "").strip() in EXTERNAL_BLOCKED_CASE_IDS:
            return True
        case = self._case(case_id)
        return bool(case and str(case.get("案号") or "").strip() in EXTERNAL_BLOCKED_CASE_IDS)

    def resolve_public_case(self, case_id: Any) -> dict[str, Any] | None:
        """按案例编号或登记编号取案例，只返回可随生成结果公开的字段。"""
        case = self._case(case_id)
        if case is None:
            return None
        return {field: case.get(field, "") for field in PUBLIC_CASE_FIELDS}

    def certificate_for_case(
        self, case_id: Any, usage: str, risk_category: str = "",
        certificate_code: str = "",
    ) -> dict[str, Any] | None:
        """取该案例已确认、且覆盖指定用途的审定单；给编号时同时核对该单。"""
        if not risk_category:
            return None
        approved = [
            row for row in store.rows(self.MODULE)
            if row.get("status") == self.APPROVED_STATUS
            and str(row.get("案例编号")) == str(case_id)
            and (not certificate_code
                 or row.get("登记编号") == certificate_code)
        ]
        return next(
            (
                row for row in approved
                if row.get("用途") == usage
                and risk_category in self.normalize_risk_categories(
                    row.get("适用风险类别"))
            ),
            None,
        )

    def find_conflicting_certificate(
        self, case_id: Any, risk_category: str,
    ) -> dict[str, Any] | None:
        """找出同一案例中只核准了其他风险类别的审定单。

        用例：一个案例既涉及交付也涉及保密，审定单只核准了交付；
        同一裁判中提到的保密争议不能借用这张单子。
        """
        for row in store.rows(self.MODULE):
            if row.get("status") != self.APPROVED_STATUS:
                continue
            if str(row.get("案例编号")) != str(case_id):
                continue
            categories = self.normalize_risk_categories(row.get("适用风险类别"))
            if categories and risk_category not in categories:
                return row
        return None

    def resolve(self, certificate: dict[str, Any] | None) -> dict[str, Any] | None:
        """审定单只带编号时，按登记编号补齐核定内容；其余以登记为准。"""
        if not certificate:
            return None
        code = str(certificate.get("登记编号") or "").strip()
        if not code:
            return certificate
        registered = next(
            (row for row in store.rows(self.MODULE)
             if row.get("登记编号") == code and row.get("status") == self.APPROVED_STATUS),
            None,
        )
        return registered or certificate

    def verify_citation(
        self, certificate: dict[str, Any] | None, risk_category: str,
        *, require_public: bool,
    ) -> tuple[dict[str, Any] | None, str]:
        """按风险类别校验引文；内部类比和对外解释各自校验。

        返回 (可引用的审定单, 拒绝原因)。要求公开时必须同时具备「对外解释」
        审定和「公开」可识别范围，未授权的案例正文、案号和可识别摘要
        不得随生成结果外发。
        """
        usage = "对外解释" if require_public else "内部引用"
        if not certificate:
            return None, f"缺少用途审定单，无法核验{usage}授权"
        certificate = self.resolve(certificate)
        if require_public and self.is_externally_blocked(certificate):
            return None, (
                f"案例{certificate_code(certificate)}属于不得外发的案例，"
                "外发不得引用 C7"
            )
        if certificate.get("用途") != usage:
            return None, (
                f"用途审定单核定为「{certificate.get('用途') or '空'}」，"
                f"不能用于「{usage}」"
            )
        categories = self.normalize_risk_categories(certificate.get("适用风险类别"))
        category = self.normalize_risk_categories(risk_category)
        if not categories:
            return None, "用途审定单缺少「适用风险类别」，无法核验引文"
        if not set(category) & set(categories):
            code = certificate_code(certificate)
            return None, (
                f"案例{code}核定的风险类别为"
                f"「{'、'.join(categories)}」，只能支持其实际相关的风险类别，"
                f"不能冒充「{risk_category}」的依据"
            )
        if require_public and self.normalize_scope(certificate.get("可识别范围")) != "公开":
            code = certificate_code(certificate)
            return None, (
                f"案例{code}的可识别范围是"
                f"「{certificate.get('可识别范围')}」，未授权外发；"
                "案例正文、案号和可识别摘要不得随生成结果外发"
            )
        case_id = certificate.get("案例编号")
        code = str(certificate.get("登记编号") or "")
        registered = self.certificate_for_case(
            case_id, usage, category[0], code)
        if registered is None:
            conflicting = self.find_conflicting_certificate(case_id, category[0])
            hint = (
                f"；同一案例另有审定单只核准了「"
                f"{'、'.join(self.normalize_risk_categories(conflicting.get('适用风险类别')))}」，"
                "不能冒充本论点"
                if conflicting else ""
            )
            return None, (
                f"案例{code or case_id}没有可用于「{usage}」且覆盖风险类别"
                f"「{'、'.join(category)}」的已确认审定单{hint}"
            )
        return registered, ""

    def is_approved_for(
        self, certificate: dict[str, Any] | None, usage: str, risk_category: str,
    ) -> dict[str, Any] | None:
        """复核既有已发送说明时，仅凭当时随附的审定凭据回查。"""
        if not certificate or certificate.get("用途") != usage:
            return None
        registered = self.certificate_for_case(
            certificate.get("案例编号"), usage, risk_category
            or certificate.get("适用风险类别"), str(certificate.get("登记编号") or ""))
        if registered is None:
            return None
        return registered
