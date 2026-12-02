"""内审说明领域服务：内部说明与对外解释分开生成，各有自己的用途审定单。

- 内部说明只核内部引用授权；
- 对外解释只核对外解释授权与公开范围；
- 从未外发的内部说明切成对外解释时，那次申请就是原申请，
  按原申请当场登记并保留可签出的解释与所实际使用的引文。
"""
from __future__ import annotations

import copy
import json
from typing import Any

from app.services.base import BaseModuleService
from app.services.usage_certificate import EXTERNAL_BLOCKED_CASE_IDS
from app.store import store

INTERNAL, EXTERNAL = "内部说明", "对外解释"


def _certificates() -> Any:
    import app.services.usage_certificate as usage_certificate

    return usage_certificate.UsageCertificateService()


class InternalExplanationService(BaseModuleService):
    MODULE = "internal_explanation"
    ENTITY = "内审说明"
    OPERATION_TERM = "出具说明"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "说明用途", "论点风险类别", "审定单编号", "案例编号", "案例名称",
        "申请编号", "关联内审说明", "可签出", "核验结果", "拒绝原因",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["说明用途", "论点风险类别"]
    EXTRA_FIELDS = [
        "引用案例", "实际使用引文", "外发可引用摘要",
        "案例正文", "可识别摘要",
    ]
    STATUS_ORDER = ["草稿", "待签出", "已签出", "已驳回", "已撤回"]
    ACTION_RULES = {"提交签出": "待签出", "签出说明": "已签出", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ------------------------------------------------------------------
    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        citations = values.get("引用案例")
        if isinstance(citations, str):
            try:
                values = {**values, "引用案例": json.loads(citations)}
            except json.JSONDecodeError:
                return None, ["引用案例"]
        entry, missing = super()._create_entry(values)
        if entry is not None:
            entry["登记编号"] = f"EXPL-{entry['id']:04d}"
            entry["说明用途"] = entry.get("说明用途") or INTERNAL
            # 未签出前不保留任何外发摘要；正文与可识别摘要只留作内部审定。
            entry["外发可引用摘要"] = None
        return entry, missing

    def _parse_citation(
        self, citation: Any,
    ) -> tuple[dict[str, Any], str, list[str]]:
        """把一条引文拆成 (审定单, 风险类别, 案例编号列表)。"""
        if not isinstance(citation, dict):
            return {}, "", []
        certificate = citation.get("审定单") or citation.get("certificate") or {}
        category = str(
            citation.get("风险类别") or citation.get("risk_category")
            or certificate.get("适用风险类别") or ""
        )
        cases = citation.get("案例编号") or citation.get("案例")
        if isinstance(cases, (list, tuple)):
            case_ids = [str(item) for item in cases]
        elif cases:
            case_ids = [str(cases)]
        else:
            single = certificate.get("案例编号")
            case_ids = [str(single)] if single else []
        return certificate, category, case_ids

    @staticmethod
    def _clean_public_identity(citation: dict[str, Any]) -> dict[str, Any]:
        """外发副本只保留可公开字段，去掉案号、正文和可识别摘要。"""
        allowed = {"风险类别", "案例名称", "案由分类", "裁判结果", "引文用途"}
        return {key: value for key, value in citation.items() if key in allowed}

    def check_external_citations(
        self, citations: list[dict[str, Any]],
    ) -> tuple[bool, str, list[dict[str, Any]]]:
        """逐条校验对外解释的引文；任一未授权即整份拒绝。"""
        certificates = _certificates()
        approved: list[dict[str, Any]] = []
        for citation in citations:
            certificate, category, case_ids = self._parse_citation(citation)
            if not case_ids:
                return False, "缺少案例编号，无法核验外发授权", []
            for case_id in case_ids:
                if case_id.strip() in EXTERNAL_BLOCKED_CASE_IDS:
                    return False, f"外发不得引用 {case_id}", []
            registered, reason = certificates.verify_citation(
                certificate, category, require_public=True)
            if registered is None:
                return False, reason, []
            public_case = certificates.resolve_public_case(
                registered.get("案例编号"))
            if public_case is None:
                return False, (
                    f"案例{registered.get('案例编号')}不在案例库中，无法确认外发范围"), []
            approved.append({
                "风险类别": category,
                "案例名称": public_case["案例名称"],
                "案由分类": public_case["案由分类"],
                "裁判结果": public_case["裁判结果"],
                "引文用途": EXTERNAL,
            })
        return True, "", approved

    def check_internal_citations(
        self, citations: list[dict[str, Any]],
    ) -> tuple[bool, str, list[dict[str, Any]]]:
        """内部类比只核内部引用审定，不要求公开范围。"""
        certificates = _certificates()
        verified: list[dict[str, Any]] = []
        for citation in citations:
            certificate, category, case_ids = self._parse_citation(citation)
            if not case_ids:
                return False, "缺少案例编号，无法核验内部引用授权", []
            registered, reason = certificates.verify_citation(
                certificate, category, require_public=False)
            if registered is None:
                return False, reason, []
            case = next(
                (row for row in store.rows("knowledge")
                 if str(row.get("登记编号")) == str(registered.get("案例编号"))
                 or str(row.get("id")) == str(registered.get("案例编号"))),
                {},
            )
            verified.append({
                "风险类别": category,
                "案例编号": registered.get("案例编号"),
                "审定单编号": registered.get("登记编号"),
                "案例正文": case.get("案例正文", ""),
                "可识别摘要": case.get("可识别摘要", ""),
            })
        return True, "", verified

    def split_to_external(
        self,
        internal_explanation_id: int,
        citations: list[dict[str, Any]],
        certificate: dict[str, Any] | None = None,
        applicant: str = "",
        request_id: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        """把已出具的内部说明切成对外解释，并当场以原申请登记。

        每一张引文都要有对外解释的独立审定；同一张单只核准内部引用时不能放行。
        登记结果保留可签出的解释和实际使用的引文，外发部分不含正文与案号。
        """
        source = store.find(self.MODULE, internal_explanation_id)
        if source is None:
            return None, f"{self.ENTITY} {internal_explanation_id} 不存在或已归档"
        if source.get("说明用途") != INTERNAL:
            return None, "只有内部说明可以切分为对外解释"
        if source.get("status") != "已签出":
            return None, "内部说明尚未签出，不能作为切分依据"

        effective = citations or (source.get("引用案例") or [])
        ok, reason, approved = self.check_external_citations(effective)
        if not ok:
            return None, reason
        if not source.get("申请编号"):
            return None, "内部说明缺少原申请编号，无法按原申请登记"

        effective_sorted = [str(item.get("案例编号") or "") for item in effective]
        certificate_codes = [
            str((item.get("审定单") or {}).get("登记编号") or "")
            for item in effective
        ]

        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            entry_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
            entry: dict[str, Any] = {
                "id": entry_id,
                "说明用途": EXTERNAL,
                "论点风险类别": source.get("论点风险类别", ""),
                "审定单编号": ", ".join(certificate_codes).strip(", "),
                "案例编号": "、".join(effective_sorted),
                "申请编号": request_id or source["申请编号"],
                "关联内审说明": source.get("登记编号", ""),
                "可签出": True,
                "核验结果": "对外解释",
                "拒绝原因": "",
                "登记编号": f"EXPL-{entry_id:04d}",
                "负责人": applicant or source.get("负责人", ""),
                "生效版本": "外发版",
                "备注说明": (
                    f"由内部说明 {source.get('登记编号', '')} 切分为对外解释，"
                    f"按原申请 {request_id or source['申请编号']} 当场登记"),
                "status": "已签出",
                "pending": False,
                "abnormal": False,
                "引用案例": [
                    {
                        **self._clean_public_identity(item),
                        "审定单": dict(
                            item.get("审定单") or item.get("certificate") or {}),
                        "案例编号": str(item.get("案例编号") or ""),
                    }
                    for item in effective
                ],
                "实际使用引文": [dict(item) for item in effective],
                "外发可引用摘要": approved,
                "案例正文": "",
                "可识别摘要": "",
            }
            rows.append(entry)
            return entry, (
                f"已按原申请 {entry['申请编号']} 登记对外解释"
                f"（可签出：{entry['可签出']}）"
            )

    def run_action(
        self, entry_id: int, action: str, certificate: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action in ("签出说明", "提交签出"):
            prepared, reason = self._prepare_explanation(entry_id, action)
            if prepared is None:
                return None, reason
        return super().run_action(entry_id, action, certificate)

    def _prepare_explanation(
        self, entry_id: int, action: str
    ) -> tuple[dict[str, Any] | None, str]:
        """签出前分别校验内部引用或对外解释的审定与范围。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        citations = entry.get("引用案例") or []
        if not citations:
            self._reject(entry, "说明缺少引用案例，无法核验用途归属")
            return None, "说明缺少引用案例，无法核验用途归属"
        if entry.get("说明用途") == EXTERNAL:
            ok, reason, verified = self.check_external_citations(citations)
            if not ok:
                self._reject(entry, reason)
                return None, reason
            entry["_外发可引用摘要"] = verified
            entry["案例正文"] = ""
            entry["可识别摘要"] = ""
            entry["审定单编号"] = ", ".join(
                str(item.get("审定单", {}).get("登记编号") or "")
                for item in citations).strip(", ")
            entry["案例编号"] = "、".join(
                str(item.get("案例编号") or "") for item in citations)
            entry["案例名称"] = "、".join(
                str(item.get("案例名称") or "") for item in verified)
            entry["可签出"] = True
            entry["核验结果"] = "通过"
            entry["拒绝原因"] = ""
            if action == "签出说明":
                entry["status"] = "已签出"
                entry["pending"] = False
            # 直接落盘，避免签出前的校验结果被后续动作覆盖。
            with store.edit(self.MODULE):
                stored = store.find(self.MODULE, entry_id)
                if stored is not None:
                    stored.update(entry)
        else:
            ok, reason, verified = self.check_internal_citations(citations)
            if not ok:
                self._reject(entry, reason)
                return None, reason
            entry["审定单编号"] = ", ".join(
                str(item.get("审定单编号") or "") for item in verified).strip(", ")
            entry["案例编号"] = "、".join(
                str(item.get("案例编号") or "") for item in verified)
            entry["案例正文"] = "\n".join(
                str(item.get("案例正文") or "") for item in verified).strip()
            entry["可识别摘要"] = "\n".join(
                str(item.get("可识别摘要") or "") for item in verified).strip()
            entry["外发可引用摘要"] = None
            entry["可签出"] = True
            entry["核验结果"] = "通过"
            entry["拒绝原因"] = ""
            if action == "签出说明":
                entry["status"] = "已签出"
                entry["pending"] = False
            with store.edit(self.MODULE):
                stored = store.find(self.MODULE, entry_id)
                if stored is not None:
                    stored.update(entry)
        if action == "签出说明":
            entry["可签出"] = True
        return entry, ""

    def _reject(self, entry: dict[str, Any], reason: str) -> None:
        with store.edit(self.MODULE):
            row = store.find(self.MODULE, entry["id"])
            if row is None:
                return
            row["核验结果"] = "驳回"
            row["拒绝原因"] = reason
            row["可签出"] = False
        entry["核验结果"] = "驳回"
        entry["拒绝原因"] = reason
        entry["可签出"] = False

    def review_sent_explanation(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        """有权复核者回查既有已发送说明当时随附的审定凭据。

        复核以已发送说明自己记录的凭据为准，不按当前审定单重算；
        尚未发送的说明不适用，需重新生成并按当前拟用范围核验。
        """
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") != "已签出" or entry.get("说明用途") != EXTERNAL:
            return None, "该说明尚未发送，复核应针对既有已发送说明的审定凭据"
        record = {
            "登记编号": entry.get("登记编号", ""),
            "申请编号": entry.get("申请编号", ""),
            "状态": entry.get("status", ""),
            "发送时审定凭据": copy.deepcopy(entry.get("引用案例") or []),
            "实际使用引文": copy.deepcopy(entry.get("实际使用引文") or []),
        }
        for citation in entry.get("引用案例") or []:
            certificate = citation.get("审定单") or {}
            registered = _certificates().is_approved_for(
                certificate, certificate.get("用途") or "对外解释",
                self._parse_citation(citation)[1])
            if registered is None:
                return None, (
                    f"找不到案例{citation.get('案例编号') or ''}当时随附的审定凭据，"
                    "不能确认该说明的用途归属")
            record.setdefault("核准审定单", []).append(registered.get("登记编号", ""))
        return record, "已按发送时的审定凭据回查"
