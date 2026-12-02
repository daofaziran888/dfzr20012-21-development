"""案例库引文用途审定：通用资源路由冒烟测试。

直接调用路由函数，避免依赖未安装的 HTTP 测试客户端。
"""


def _create(module, values):
    from app.routers.resource import create_entry
    from app.schemas import EntryPayload

    return create_entry(module, EntryPayload(values=values))


def _action(module, entry_id, action, certificate=None):
    from app.routers.resource import run_action
    from app.schemas import ActionPayload

    return run_action(module, entry_id, ActionPayload(action=action, certificate=certificate))


def test_usage_certificate_and_explanation_endpoints():
    created = _create("usage_certificate", {
        "用途": "对外解释", "案例编号": "C2", "案例名称": "某公开招标设备交付案",
        "适用风险类别": "交付条款", "可识别范围": "公开",
        "外发许可": "已取得单独外发许可", "登记编号": "UC-9001",
    })
    assert created.ok, created.message

    approved = _action("usage_certificate", created.entry["id"], "核定用途")
    assert approved.ok, approved.message
    assert approved.entry["status"] == "已确认"

    internal = _create("usage_certificate", {
        "用途": "内部引用", "案例编号": "C2", "案例名称": "某公开招标设备交付案",
        "适用风险类别": "交付条款", "可识别范围": "内部", "登记编号": "UC-9002",
    })
    assert internal.ok, internal.message
    assert _action("usage_certificate", internal.entry["id"], "核定用途").ok

    explanation = _create("internal_explanation", {
        "说明用途": "内部说明", "论点风险类别": "交付条款",
        "申请编号": "APP-2026-091", "负责人": "张法务",
        "引用案例": [{
            "风险类别": "交付条款", "案例编号": "C2",
            "审定单": {"登记编号": "UC-9002"},
        }],
    })
    assert explanation.ok, explanation.message
    signed = _action("internal_explanation", explanation.entry["id"], "签出说明")
    assert signed.ok, signed.message
    assert signed.entry["可签出"] is True

    blocked = _create("internal_explanation", {
        "说明用途": "对外解释", "论点风险类别": "交付条款",
        "引用案例": [{
            "风险类别": "交付条款", "案例编号": "C1",
            "审定单": {"登记编号": "UC-0001"},
        }],
    })
    rejected = _action("internal_explanation", blocked.entry["id"], "签出说明")
    assert not rejected.ok
    assert "对外解释" in rejected.message


def test_review_request_endpoint_requires_links():
    created = _create("service_review_request", {
        "送审事项": "交付风险解释送审", "送审用途": "内部引用",
        "签约方版本": "v2.0", "签约方确认版本": "v2.0",
    })
    assert created.ok, created.message
    result = _action("service_review_request", created.entry["id"], "签收")
    assert not result.ok
    assert "内审说明" in result.message


def test_knowledge_export_omits_case_body():
    from app.services import service_for

    fields = service_for("knowledge").export_fields()
    assert "案例正文" not in fields
    assert "可识别摘要" not in fields
    assert "案号" not in fields
