"""合同风险条款审查台 - 业务测试

覆盖：合同→扫描→风险识别→建议生成完整链路、规则匹配有效性、
审批→签章流转、版本比对.
"""
from __future__ import annotations

import os
import pytest

os.environ["WORKBENCH_DB"] = "runtime/test_workbench.sqlite3"

pytestmark = pytest.mark.usefixtures("clean_db")


# ============================================================
# 测试 1：合同→扫描→风险识别→建议生成 完整链路
# ============================================================
def _risk_certificate(risk_name: str) -> dict:
    """为测试风险类别登记一张已确认的内部引用审定单并返回凭据。"""
    from app.store import store

    with store.edit("usage_certificate"):
        rows = store.rows("usage_certificate")
        row_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        rows.append({
            "id": row_id, "status": "已确认", "pending": False, "abnormal": False,
            "用途": "内部引用", "案例编号": "C1", "案例名称": "某设备交付验收纠纷案",
            "适用风险类别": risk_name, "可识别范围": "内部", "外发许可": "无",
            "申请编号": "APP-TEST", "关联风险记录": "", "关联修正建议": "",
            "登记编号": f"UC-T{row_id:03d}", "负责人": "张法务",
            "生效版本": "v1", "备注说明": "测试用审定单",
        })
    return {
        "登记编号": f"UC-T{row_id:03d}", "案例编号": "C1", "用途": "内部引用",
        "适用风险类别": risk_name, "可识别范围": "内部",
    }


def test_full_review_pipeline():
    from app.services.contract import ContractService
    from app.services.clause_scanner import ClauseScannerService
    from app.services.risk_entry import RiskEntryService
    from app.services.rule_set import RuleSetService
    from app.store import store

    rule_svc = RuleSetService()
    rule_svc.import_builtin_rules()
    enabled = rule_svc.get_enabled_rule_names()
    assert len(enabled) > 10, f"应有>10条规则, 实际{len(enabled)}"

    contract_svc = ContractService()
    entry, missing = contract_svc.create_entry({
        "合同名称": "测试软件外包合同", "签约主体": "测试科技有限公司",
        "合同金额": 500000, "签署日期": "2026-10-01",
    })
    assert entry is not None, f"创建失败: {missing}"
    assert entry["status"] == "草稿"

    updated, msg = contract_svc.run_action(entry["id"], "登记合同")
    assert updated is not None, f"确认失败: {msg}"

    clause = """第1条 违约责任：违约金为合同总额50%赔偿包括直接间接预期利益损失.
第2条 知识产权：归属尚未明确约定.
第3条 保密义务：无限期保密.
第4条 合同解除：甲方可随时单方解除不承担违约责任."""

    scanner = ClauseScannerService()
    result = scanner.scan_contract("测试软件外包合同", clause)
    assert result is not None
    assert result["findings_count"] > 0, f"应发现风险, 实际: {result['findings_count']}"

    risk_svc = RiskEntryService()
    high_risks = risk_svc.query_by_risk_level("高风险")
    assert len(high_risks) >= 1, f"应有高风险记录, 实际: {len(high_risks)}"

    all_risks = risk_svc.query_by_contract("测试软件外包合同")
    assert len(all_risks) > 0, f"应有扫描产生的风险记录, 实际: {len(all_risks)}"

    if all_risks:
        first = all_risks[0]
        updated2, msg2 = risk_svc.run_action(
            first["id"], "登记风险", _risk_certificate(first["风险类型"]))
        assert updated2 is not None, f"风险确认失败: {msg2}"
        repl_rows = store.rows("replacement")
        linked = [r for r in repl_rows if r.get("_risk_id") == first["id"]]
        assert len(linked) >= 1, "风险确认应自动生成修正建议"


# ============================================================
# 测试 2-4：关键词匹配
# ============================================================
def test_keyword_match_penalty():
    from app.services.rule_engine import scan_clause
    findings = scan_clause("违约金金额为合同总额的50%")
    penalty = [f for f in findings if "违约金" in f["rule_name"]]
    assert len(penalty) >= 1


def test_keyword_match_ip():
    from app.services.rule_engine import scan_clause
    findings = scan_clause("知识产权归属尚未明确约定")
    ip = [f for f in findings if "知识产权" in f["rule_name"]]
    assert len(ip) >= 1


def test_keyword_match_confidential():
    from app.services.rule_engine import scan_clause
    findings = scan_clause("双方承担无限期保密义务,保密信息包括一切信息")
    conf = [f for f in findings if "保密" in f["rule_name"]]
    assert len(conf) >= 1


# ============================================================
# 测试 5-6：正则模式匹配
# ============================================================
def test_pattern_match_penalty():
    from app.services.rule_engine import scan_clause
    findings = scan_clause("违约金超过合同总金额的百分之三十实际损失难以计算")
    penalty = [f for f in findings if f["rule_id"] == "R001"]
    assert len(penalty) >= 1


def test_pattern_match_unilateral():
    from app.services.rule_engine import scan_clause
    findings = scan_clause("甲方有权根据业务需求随时单方解除本合同")
    uni = [f for f in findings if "解约" in f["rule_name"] or "解除" in f["rule_name"]]
    assert len(uni) >= 1


# ============================================================
# 测试 7：风险等级计算
# ============================================================
def test_risk_level_calculation():
    from app.services.rule_engine import calculate_overall_risk

    findings = [
        {"risk_level": "高风险", "risk_category": "责任条款"},
        {"risk_level": "高风险", "risk_category": "知识产权"},
        {"risk_level": "高风险", "risk_category": "担保条款"},
        {"risk_level": "中风险", "risk_category": "保密条款"},
        {"risk_level": "中风险", "risk_category": "争议解决"},
    ]
    r = calculate_overall_risk(findings)
    assert r["overall_risk"] == "高风险"
    assert r["risk_score"] == 13
    assert r["high_count"] == 3

    f2 = [{"risk_level": "高风险", "risk_category": "责任条款"},
          {"risk_level": "中风险", "risk_category": "保密条款"}]
    assert calculate_overall_risk(f2)["overall_risk"] == "中风险"

    f3 = [{"risk_level": "低风险", "risk_category": "程序条款"}]
    assert calculate_overall_risk(f3)["overall_risk"] == "低风险"

    r4 = calculate_overall_risk([])
    assert r4["overall_risk"] == "无风险"
    assert r4["risk_score"] == 0


# ============================================================
# 测试 8：审批→签章流转
# ============================================================
def test_approval_triggers_stamp():
    from app.services.contract import ContractService
    from app.services.clause_scanner import ClauseScannerService
    from app.services.risk_entry import RiskEntryService
    from app.services.replacement import ReplacementService
    from app.services.approval import ApprovalService
    from app.services.rule_set import RuleSetService
    from app.store import store

    RuleSetService().import_builtin_rules()
    ContractService().create_entry({
        "合同名称": "审批签章测试合同", "签约主体": "测试公司", "合同金额": 300000,
    })

    scanner = ClauseScannerService()
    scanner.scan_contract("审批签章测试合同",
                          "违约金过高超过总额百分之五十.甲方可随时单方解除合同.")

    risk_svc = RiskEntryService()
    risks = risk_svc.query_by_contract("审批签章测试合同")
    assert len(risks) > 0, f"扫描应产生风险记录, 实际: {len(risks)}"

    risk_svc.run_action(
        risks[0]["id"], "登记风险", _risk_certificate(risks[0]["风险类型"]))

    repl_rows = store.rows("replacement")
    linked_repl = [r for r in repl_rows if r.get("_risk_id") == risks[0]["id"]]
    assert len(linked_repl) > 0, "应有修正建议"

    repl_svc = ReplacementService()
    repl_svc.run_action(
        linked_repl[0]["id"], "采纳建议", _risk_certificate("违约金过高"))

    approval_rows = store.rows("approval")
    linked_apvr = [a for a in approval_rows if a.get("_replacement_id") == linked_repl[0]["id"]]
    assert len(linked_apvr) >= 1, "应有审批节点"

    ApprovalService().run_action(linked_apvr[0]["id"], "审批通过")

    stamp_rows = store.rows("stamp")
    linked_stamp = [s for s in stamp_rows if s.get("_approval_id") == linked_apvr[0]["id"]]
    assert len(linked_stamp) >= 1, "应有签章记录"
    assert linked_stamp[0]["签章类型"] == "合同专用章"


# ============================================================
# 测试 9：版本比对
# ============================================================
def test_version_compare():
    from app.services.compare import CompareService
    result = CompareService().compare_contracts(1, 3)
    assert result is not None
    assert "error" not in result
    assert result["diff_count"] > 0
    assert len(result["diffs"]) > 0
    assert result["base_contract"]["id"] == 1
    assert result["compare_contract"]["id"] == 3
    for d in result["diffs"]:
        assert d["base_value"] != d["compare_value"]


# ============================================================
# 测试 10：比对历史
# ============================================================
def test_compare_history():
    from app.services.compare import CompareService
    CompareService().compare_contracts(1, 2)
    history = CompareService().get_compare_history(1)
    assert len(history) >= 1
    assert "合同#1" in str(history[0].get("基准版本", ""))


# ============================================================
# 测试 11：模板→合同创建
# ============================================================
def test_template_to_contract():
    from app.services.template import TemplateService
    tmpl_svc = TemplateService()
    active = tmpl_svc.get_active_templates()
    assert len(active) >= 1, f"应有启用的模板, 实际: {len(active)}"

    contract = tmpl_svc.create_contract_from_template(
        active[0]["id"], "模板测试合同", "模板测试公司", 200000)
    assert contract is not None
    assert contract["status"] == "已确认"


# ============================================================
# 测试 12：规则导入
# ============================================================
def test_rule_import():
    from app.services.rule_set import RuleSetService
    from app.store import store

    rule_svc = RuleSetService()
    with store.edit("rule_set"):
        rows = store.rows("rule_set")
        rows.clear()

    result = rule_svc.import_builtin_rules()
    assert result["imported"] >= 18, f"应导入>=18条, 实际: {result['imported']}"
    assert len(store.rows("rule_set")) >= 18, f"数据库应有>=18条, 实际: {len(store.rows('rule_set'))}"
    enabled = rule_svc.get_enabled_rule_names()
    assert len(enabled) >= 15, f"应有>=15条启用规则, 实际: {len(enabled)}"


# ============================================================
# 测试 13：风险统计
# ============================================================
def test_risk_statistics():
    from app.services.risk_entry import RiskEntryService
    stats = RiskEntryService().get_risk_statistics()
    assert stats["total"] >= 5
    assert stats["by_level"]["高风险"] >= 3
    assert stats["by_level"]["中风险"] >= 1


# ============================================================
# 测试 14：扫描自动创建风险记录
# ============================================================
def test_scan_auto_creates_risk_entries():
    from app.services.clause_scanner import ClauseScannerService
    from app.services.rule_set import RuleSetService
    from app.services.risk_entry import RiskEntryService

    RuleSetService().import_builtin_rules()
    scanner = ClauseScannerService()
    scanner.scan_contract("自动测试合同",
                          "违约金超过百分之五十.知识产权归属未定.甲方可随时单方解除合同.")
    risks = RiskEntryService().query_by_contract("自动测试合同")
    assert len(risks) >= 1, f"扫描应创建风险记录, 实际: {len(risks)}"


# ============================================================
# 测试 15：无风险条款
# ============================================================
def test_no_risk_clause():
    from app.services.rule_engine import scan_clause, calculate_overall_risk
    findings = scan_clause("本合同由甲乙双方自愿签订合同期限为一年.")
    r = calculate_overall_risk(findings)
    assert r["overall_risk"] in ("无风险", "低风险")


# ============================================================
# 测试 16：高风险合同评估
# ============================================================
def test_high_risk_contract_assessment():
    from app.services.rule_engine import scan_clause, calculate_overall_risk
    clause = """第1条:违约金为合同总额50%赔偿全部直接和间接损失.
第2条:知识产权归属尚未明确约定.
第3条:保密义务无限期且范围不限.
第4条:甲方有权随意单方解除合同且不承担责任.
第5条:未要求提供任何形式担保."""
    findings = scan_clause(clause)
    r = calculate_overall_risk(findings)
    assert r["overall_risk"] == "高风险", f"应为高风险, 实际: {r['overall_risk']}"
    assert r["high_count"] >= 3
    assert r["risk_score"] >= 9

# ============================================================
# 测试 17-23：用途审定单与案例引文用途核验
# ============================================================
def _uc(**overrides):
    from app.store import store

    with store.edit("usage_certificate"):
        rows = store.rows("usage_certificate")
        row_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        row = {
            "id": row_id, "status": "已确认", "pending": False, "abnormal": False,
            "用途": "内部引用", "案例编号": "C1", "案例名称": "某设备交付验收纠纷案",
            "适用风险类别": "交付条款", "可识别范围": "内部", "外发许可": "",
            "申请编号": "APP-2026-091", "关联风险记录": "", "关联修正建议": "",
            "登记编号": f"UC-T{row_id:03d}", "负责人": "张法务",
            "生效版本": "v1", "备注说明": "",
        }
        row.update(overrides)
        rows.append(row)
    return {
        "登记编号": row["登记编号"], "案例编号": row["案例编号"],
        "用途": row["用途"], "适用风险类别": row["适用风险类别"],
        "可识别范围": row["可识别范围"],
    }


def test_case_can_only_support_its_approved_risk_category():
    """同一裁判里提到的保密争议不能借用只核准交付的审定单。"""
    from app.services.usage_certificate import UsageCertificateService

    cert = _uc()  # 仅覆盖交付条款
    svc = UsageCertificateService()
    ok, reason = svc.verify_citation(cert, "交付条款", require_public=False)
    assert ok is not None, reason
    rejected, reason = svc.verify_citation(cert, "保密条款", require_public=False)
    assert rejected is None
    assert "交付条款" in reason and "保密条款" in reason


def test_internal_and_external_are_checked_separately():
    """只核准内部引用的审定单不能直接用于对外解释。"""
    from app.services.usage_certificate import UsageCertificateService

    cert = _uc()  # 内部引用 / 可识别范围内部
    svc = UsageCertificateService()
    assert svc.verify_citation(cert, "交付条款", require_public=False)[0] is not None
    rejected, reason = svc.verify_citation(cert, "交付条款", require_public=True)
    assert rejected is None and "对外解释" in reason


def test_external_requires_public_scope_and_blocks_c7():
    """对外解释必须持有对外审定和公开范围；C7 一律不得外发。"""
    from app.services.usage_certificate import UsageCertificateService

    svc = UsageCertificateService()
    internal_scope = _uc(用途="对外解释", 可识别范围="内部", 登记编号="UC-T900")
    assert svc.verify_citation(internal_scope, "交付条款", require_public=True)[0] is None

    c7 = _uc(案例编号="C7", 用途="对外解释", 可识别范围="公开", 适用风险类别="保密条款")
    rejected, reason = svc.verify_citation(c7, "保密条款", require_public=True)
    assert rejected is None and "C7" in reason
    # C7 的内部引用审定仍可内部使用，只是不得外发
    c7_internal = _uc(案例编号="C7", 用途="内部引用", 可识别范围="内部",
                      适用风险类别="保密条款")
    assert svc.verify_citation(c7_internal, "保密条款", require_public=False)[0] is not None


def test_external_payload_omits_body_case_number_and_identifier():
    """未授权的正文、案号和可识别摘要不得随外发结果出现。"""
    from app.services.internal_explanation import InternalExplanationService

    internal_cert = _uc()
    explanation, missing = InternalExplanationService().create_entry({
        "说明用途": "内部说明", "论点风险类别": "交付条款", "负责人": "张法务",
        "申请编号": "APP-2026-091",
        "引用案例": [{"风险类别": "交付条款", "案例编号": "C1", "审定单": internal_cert}],
    })
    assert explanation is not None, missing
    assert InternalExplanationService().run_action(explanation["id"], "签出说明")[0] is not None
    external, message = InternalExplanationService().split_to_external(explanation["id"], None)
    assert external is None and "对外解释" in message

    public_cert = _uc(案例编号="C2", 用途="对外解释", 可识别范围="公开")
    external, message = InternalExplanationService().split_to_external(
        explanation["id"],
        [{"风险类别": "交付条款", "案例编号": "C2", "审定单": public_cert}],
    )
    assert external is not None, message
    assert external["案例正文"] == "" and external["可识别摘要"] == ""
    payload = external["外发可引用摘要"][0]
    assert payload["案例名称"] == "某公开招标设备交付案"
    assert "案号" not in payload and "案例正文" not in payload


def test_split_registers_under_original_application_and_keeps_citation():
    """切成对外解释后按原申请当场登记，并保留实际使用的引文。"""
    from app.services.internal_explanation import InternalExplanationService

    public_cert = _uc(案例编号="C2", 用途="对外解释", 可识别范围="公开")
    internal_cert = _uc(案例编号="C2", 用途="内部引用", 可识别范围="内部")
    created, _ = InternalExplanationService().create_entry({
        "说明用途": "内部说明", "论点风险类别": "交付条款", "负责人": "张法务",
        "申请编号": "APP-2026-091",
        "引用案例": [{"风险类别": "交付条款", "案例编号": "C2", "审定单": internal_cert}],
    })
    assert InternalExplanationService().run_action(created["id"], "签出说明")[0] is not None
    external, message = InternalExplanationService().split_to_external(
        created["id"],
        [{"风险类别": "交付条款", "案例编号": "C2", "审定单": public_cert}],
    )
    assert external is not None, message
    assert external["申请编号"] == "APP-2026-091"
    assert external["可签出"] is True
    assert external["实际使用引文"][0]["案例编号"] == "C2"
    assert external["实际使用引文"][0]["审定单"]["登记编号"] == public_cert["登记编号"]
    assert external["关联内审说明"] == created["登记编号"]


def test_sent_explanation_review_uses_original_certificate():
    """既有已发送说明保留当时审定凭据；尚未发送的说明不适用复核。"""
    from app.services.internal_explanation import InternalExplanationService

    record, message = InternalExplanationService().review_sent_explanation(1)
    assert record is not None, message
    assert record["申请编号"] == "APP-2026-091"
    assert record["核准审定单"] == ["UC-0002"]

    created, _ = InternalExplanationService().create_entry({
        "说明用途": "内部说明", "论点风险类别": "交付条款", "负责人": "张法务",
        "申请编号": "APP-2026-092",
        "引用案例": [{"风险类别": "交付条款", "案例编号": "C1",
                      "审定单": _uc()}],
    })
    assert InternalExplanationService().review_sent_explanation(created["id"])[0] is None


def test_risk_and_replacement_require_certificate():
    """风险登记和采纳建议分别携带用途审定单。"""
    from app.services.replacement import ReplacementService
    from app.services.risk_entry import RiskEntryService

    cert = _uc(适用风险类别="违约金过高")
    risk_msg = RiskEntryService().run_action(1, "登记风险")[1]
    assert "审定单" in risk_msg
    entry, message = RiskEntryService().run_action(1, "登记风险", cert)
    assert entry is not None, message

    replacement_msg = ReplacementService().run_action(1, "采纳建议")[1]
    assert "审定单" in replacement_msg
    entry, message = ReplacementService().run_action(1, "采纳建议", cert)
    assert entry is not None, message


def test_formal_review_request_requires_allowed_explanation_and_party_version():
    """正式送审须关联实际允许的内审说明和签约方版本；外发不得引用 C7。"""
    from app.services.service_review_request import ServiceReviewRequestService

    svc = ServiceReviewRequestService()
    base = {"送审事项": "交付风险解释送审", "送审用途": "对外解释",
            "负责人": "张法务", "签约方版本": "v2.0", "签约方确认版本": "v2.0"}

    assert svc.run_action(svc.create_entry(base)[0]["id"], "签收")[0] is None

    request, _ = svc.create_entry({**base, "内审说明编号": "EXPL-0001"})
    entry, message = svc.run_action(request["id"], "签收")
    assert entry is not None, message
    assert entry["_送审凭据"]["签约方版本"] == "v2.0"
    assert entry["_送审凭据"]["内审说明"] == "EXPL-0001"

    mismatch, _ = svc.create_entry({**base, "内审说明编号": "EXPL-0001",
                                    "签约方确认版本": "v1.9"})
    assert svc.run_action(mismatch["id"], "签收")[0] is None

    blocked, _ = svc.create_entry({**base, "内审说明编号": "EXPL-0001",
                                   "送审用途": "对外解释"})
    # 把送审请求指向一条只引 C7 的说明（外部送审应被拒绝）
    with_c7 = _uc(案例编号="C7", 用途="对外解释", 可识别范围="公开",
                  适用风险类别="保密条款")
    from app.services.internal_explanation import InternalExplanationService
    from app.store import store
    splitted, _ = InternalExplanationService().split_to_external(
        1, [{"风险类别": "保密条款", "案例编号": "C7", "审定单": with_c7}])
    assert splitted is None


def test_knowledge_export_never_includes_case_body():
    """案例正文与可识别摘要不进入列表和导出字段。"""
    from app.services.knowledge import KnowledgeService

    svc = KnowledgeService()
    assert "案例正文" not in svc.export_fields()
    assert "可识别摘要" not in svc.export_fields()
