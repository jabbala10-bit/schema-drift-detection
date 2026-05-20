from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentos_nano.core.context import WorkflowContext
from agentos_nano.observability.metrics import get_metrics_recorder

Schema = dict[str, Any]
FieldMap = dict[str, dict[str, Any]]

RISK_RANK = {"low": 1, "medium": 2, "high": 3}
COMPATIBILITY_RANK = {
    "compatible": 1,
    "conditionally_compatible": 2,
    "breaking": 3,
}
COMPATIBILITY_ACTIONS = {
    "compatible": "allow",
    "conditionally_compatible": "pause_for_approval",
    "breaking": "block",
}


def load_approved_schema_baseline(
    ctx: WorkflowContext,
    *,
    source: str,
    dataset: str,
    environment: str,
) -> dict[str, Any]:
    _ = ctx
    schema = {
        "schema_id": f"{dataset}.v12",
        "dataset": dataset,
        "environment": environment,
        "version": 12,
        "owner": "data-platform",
        "fields": [
            _field("order_id", "string", required=True),
            _field("customer_id", "string", required=True),
            _field("customer_email", "string", required=True, pii=True),
            _field("order_total", "number", required=True),
            _field(
                "status",
                "string",
                required=True,
                enum=("created", "paid", "shipped", "cancelled"),
            ),
        ],
        "source": source,
        "sources": [source],
        "freshness_seconds": 18,
        "source_confidence": 0.995,
        "deterministic": True,
    }
    get_metrics_recorder().increment("demo.schema_drift.baseline_loaded")
    return schema


def retrieve_current_source_schema(
    ctx: WorkflowContext,
    *,
    source: str,
    dataset: str,
    environment: str,
) -> dict[str, Any]:
    _ = ctx
    schema = {
        "schema_id": f"{dataset}.candidate",
        "dataset": dataset,
        "environment": environment,
        "version": 13,
        "fields": [
            _field("order_id", "string", required=True),
            _field("customer_id", "string", required=True),
            _field("customer_email", "string", required=False, pii=True),
            _field("order_total", "string", required=True),
            _field(
                "status",
                "string",
                required=True,
                enum=("created", "paid", "shipped", "cancelled", "refunded"),
            ),
            _field("fulfillment_region", "string", required=True),
            _field("marketing_consent", "boolean", required=False),
            _field("raw_customer_phone", "string", required=False, pii=True),
        ],
        "source": source,
        "sources": [source],
        "freshness_seconds": 22,
        "source_confidence": 0.99,
        "deterministic": True,
    }
    get_metrics_recorder().increment("demo.schema_drift.current_schema_retrieved")
    return schema


def compare_schema_versions(ctx: WorkflowContext) -> dict[str, Any]:
    baseline = _mapping_result(ctx, "load_approved_schema_baseline")
    current = _mapping_result(ctx, "retrieve_current_source_schema")
    baseline_fields = _fields_by_name(baseline)
    current_fields = _fields_by_name(current)
    removed_fields = tuple(sorted(name for name in baseline_fields if name not in current_fields))
    added_fields = tuple(sorted(name for name in current_fields if name not in baseline_fields))
    type_changes = tuple(
        {
            "field": name,
            "from": baseline_fields[name].get("type"),
            "to": current_fields[name].get("type"),
        }
        for name in sorted(baseline_fields.keys() & current_fields.keys())
        if baseline_fields[name].get("type") != current_fields[name].get("type")
    )
    required_changes = tuple(
        {
            "field": name,
            "from_required": bool(baseline_fields[name].get("required")),
            "to_required": bool(current_fields[name].get("required")),
        }
        for name in sorted(baseline_fields.keys() & current_fields.keys())
        if bool(baseline_fields[name].get("required")) != bool(current_fields[name].get("required"))
    )
    enum_expansions = tuple(
        {
            "field": name,
            "added_values": sorted(
                set(current_fields[name].get("enum", ()))
                - set(baseline_fields[name].get("enum", ()))
            ),
        }
        for name in sorted(baseline_fields.keys() & current_fields.keys())
        if set(current_fields[name].get("enum", ())) - set(baseline_fields[name].get("enum", ()))
    )
    enum_contractions = tuple(
        {
            "field": name,
            "removed_values": sorted(
                set(baseline_fields[name].get("enum", ()))
                - set(current_fields[name].get("enum", ()))
            ),
        }
        for name in sorted(baseline_fields.keys() & current_fields.keys())
        if set(baseline_fields[name].get("enum", ())) - set(current_fields[name].get("enum", ()))
    )
    added_pii_fields = tuple(
        name for name in added_fields if bool(current_fields[name].get("pii"))
    )
    compatibility_findings = _compatibility_findings(
        baseline_fields=baseline_fields,
        current_fields=current_fields,
        removed_fields=removed_fields,
        added_fields=added_fields,
        type_changes=type_changes,
        required_changes=required_changes,
        enum_expansions=enum_expansions,
        enum_contractions=enum_contractions,
    )
    breaking_change_count = sum(
        1
        for finding in compatibility_findings
        if finding["compatibility"] == "breaking"
    )
    conditional_change_count = sum(
        1
        for finding in compatibility_findings
        if finding["compatibility"] == "conditionally_compatible"
    )
    pii_field_count = len(added_pii_fields)
    max_compatibility = _max_by_rank(
        compatibility_findings,
        field="compatibility",
        ranks=COMPATIBILITY_RANK,
        default="compatible",
    )
    max_risk = _max_by_rank(
        compatibility_findings,
        field="risk",
        ranks=RISK_RANK,
        default="low",
    )
    recommended_matrix_action = COMPATIBILITY_ACTIONS[max_compatibility]
    get_metrics_recorder().increment("demo.schema_drift.breaking_changes", breaking_change_count)
    get_metrics_recorder().increment(
        "demo.schema_drift.conditional_changes",
        conditional_change_count,
    )
    get_metrics_recorder().increment("demo.schema_drift.pii_fields_added", pii_field_count)
    return {
        "dataset": str(current["dataset"]),
        "baseline_version": int(baseline["version"]),
        "current_version": int(current["version"]),
        "removed_fields": list(removed_fields),
        "added_fields": list(added_fields),
        "type_changes": list(type_changes),
        "required_changes": list(required_changes),
        "enum_expansions": list(enum_expansions),
        "enum_contractions": list(enum_contractions),
        "added_pii_fields": list(added_pii_fields),
        "compatibility_findings": compatibility_findings,
        "max_compatibility": max_compatibility,
        "max_risk": max_risk,
        "recommended_matrix_action": recommended_matrix_action,
        "breaking_change_count": breaking_change_count,
        "conditional_change_count": conditional_change_count,
        "pii_field_count": pii_field_count,
        "source": current.get("source"),
        "sources": current.get("sources"),
        "freshness_seconds": current.get("freshness_seconds"),
        "source_confidence": current.get("source_confidence"),
        "deterministic": current.get("deterministic"),
    }


def classify_schema_drift(ctx: WorkflowContext) -> dict[str, Any]:
    diff = _mapping_result(ctx, "compare_schema_versions")
    breaking_count = int(diff["breaking_change_count"])
    conditional_count = int(diff["conditional_change_count"])
    pii_count = int(diff["pii_field_count"])
    max_compatibility = str(diff["max_compatibility"])
    max_risk = str(diff["max_risk"])
    if max_compatibility == "breaking":
        severity = "breaking"
        action = "block_downstream_pipeline"
        risk_score = 0.94
    elif max_compatibility == "conditionally_compatible" or pii_count:
        severity = "conditional"
        action = "pause_for_data_owner_approval"
        risk_score = 0.82
    elif diff["compatibility_findings"]:
        severity = "compatible"
        action = "allow_with_monitoring"
        risk_score = 0.44
    else:
        severity = "compatible"
        action = "allow"
        risk_score = 0.08
    requires_approval = severity in {"breaking", "conditional"}
    get_metrics_recorder().increment(
        "demo.schema_drift.approvals_required",
        1 if requires_approval else 0,
    )
    return {
        "dataset": diff["dataset"],
        "severity": severity,
        "risk_score": risk_score,
        "requires_approval": requires_approval,
        "recommended_action": action,
        "max_compatibility": max_compatibility,
        "max_risk": max_risk,
        "matrix_action": diff["recommended_matrix_action"],
        "breaking_change_count": breaking_count,
        "conditional_change_count": conditional_count,
        "pii_field_count": pii_count,
        "decision_reason": _decision_reason(diff),
    }


def prepare_schema_drift_approval(ctx: WorkflowContext) -> dict[str, Any]:
    drift = _mapping_result(ctx, "classify_schema_drift")
    diff = _mapping_result(ctx, "compare_schema_versions")
    return {
        "approval_status": "ready-for-data-owner-review",
        "approval_queue": "data-governance",
        "dataset": drift["dataset"],
        "severity": drift["severity"],
        "max_compatibility": drift["max_compatibility"],
        "max_risk": drift["max_risk"],
        "blocked_fields": [change["field"] for change in diff["type_changes"]],
        "added_pii_fields": diff["added_pii_fields"],
        "required_evidence": [
            "schema-owner-signoff",
            "downstream-contract-impact-review",
            "pii-classification-review",
        ],
    }


def generate_schema_contract_report(ctx: WorkflowContext) -> dict[str, Any]:
    baseline = _mapping_result(ctx, "load_approved_schema_baseline")
    current = _mapping_result(ctx, "retrieve_current_source_schema")
    diff = _mapping_result(ctx, "compare_schema_versions")
    drift = _mapping_result(ctx, "classify_schema_drift")
    approval = _mapping_result(ctx, "prepare_schema_drift_approval")
    report = {
        "audit_status": "ready",
        "dataset": drift["dataset"],
        "baseline_version": baseline["version"],
        "current_version": current["version"],
        "severity": drift["severity"],
        "max_compatibility": drift["max_compatibility"],
        "max_risk": drift["max_risk"],
        "recommended_action": drift["recommended_action"],
        "matrix_action": drift["matrix_action"],
        "approval_status": approval["approval_status"],
        "breaking_change_count": diff["breaking_change_count"],
        "conditional_change_count": diff["conditional_change_count"],
        "pii_field_count": diff["pii_field_count"],
        "compatibility_findings": diff["compatibility_findings"],
        "type_changes": diff["type_changes"],
        "added_pii_fields": diff["added_pii_fields"],
        "enum_expansions": diff["enum_expansions"],
        "source_verification": {
            "sources": current["sources"],
            "freshness_seconds": current["freshness_seconds"],
            "source_confidence": current["source_confidence"],
            "deterministic": current["deterministic"],
        },
        "demo_verification": {
            "uses_agentos_constraints": True,
            "use_case_code_is_examples_scoped": True,
            "requires_data_owner_approval": drift["requires_approval"],
            "blocks_breaking_drift": drift["severity"] == "breaking",
        },
    }
    get_metrics_recorder().increment("demo.schema_drift.report_generated")
    return report


def _field(
    name: str,
    field_type: str,
    *,
    required: bool,
    pii: bool = False,
    enum: tuple[str, ...] = (),
) -> dict[str, Any]:
    field: dict[str, Any] = {"name": name, "type": field_type, "required": required}
    if pii:
        field["pii"] = True
    if enum:
        field["enum"] = list(enum)
    return field


def _fields_by_name(schema: Mapping[str, Any]) -> FieldMap:
    raw_fields = schema.get("fields", ())
    if not isinstance(raw_fields, list):
        return {}
    return {
        str(field["name"]): dict(field)
        for field in raw_fields
        if isinstance(field, Mapping) and "name" in field
    }


def _mapping_result(ctx: WorkflowContext, step_name: str) -> dict[str, Any]:
    result = ctx.get_step_result(step_name) or {}
    if isinstance(result, Mapping):
        return dict(result)
    return {}


def _compatibility_findings(
    *,
    baseline_fields: FieldMap,
    current_fields: FieldMap,
    removed_fields: tuple[str, ...],
    added_fields: tuple[str, ...],
    type_changes: tuple[dict[str, Any], ...],
    required_changes: tuple[dict[str, Any], ...],
    enum_expansions: tuple[dict[str, Any], ...],
    enum_contractions: tuple[dict[str, Any], ...],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for field in removed_fields:
        findings.append(
            _finding(
                change="remove_column",
                field=field,
                compatibility="breaking",
                risk="high",
                action="block",
                evidence_required=("consumer-impact-review",),
            )
        )
    for field in added_fields:
        current = current_fields[field]
        if current.get("required"):
            findings.append(
                _finding(
                    change="add_required_column",
                    field=field,
                    compatibility="conditionally_compatible",
                    risk="medium",
                    action="pause_for_approval",
                    evidence_required=("default-value-or-backfill-plan",),
                )
            )
        else:
            findings.append(
                _finding(
                    change="add_nullable_column",
                    field=field,
                    compatibility="compatible",
                    risk="low",
                    action="allow",
                )
            )
    for change in type_changes:
        from_type = str(change["from"])
        to_type = str(change["to"])
        findings.append(_type_change_finding(str(change["field"]), from_type, to_type))
    for change in required_changes:
        field = str(change["field"])
        if change["to_required"]:
            findings.append(
                _finding(
                    change="make_column_required",
                    field=field,
                    compatibility="conditionally_compatible",
                    risk="medium",
                    action="pause_for_approval",
                    evidence_required=("null-safety-scan", "backfill-plan"),
                )
            )
        else:
            findings.append(
                _finding(
                    change="make_column_nullable",
                    field=field,
                    compatibility="compatible",
                    risk="low",
                    action="allow",
                )
            )
    for change in enum_expansions:
        findings.append(
            _finding(
                change="enum_expansion",
                field=str(change["field"]),
                compatibility="compatible",
                risk="low",
                action="allow",
                metadata={"added_values": change["added_values"]},
            )
        )
    for change in enum_contractions:
        findings.append(
            _finding(
                change="enum_contraction",
                field=str(change["field"]),
                compatibility="breaking",
                risk="high",
                action="block",
                evidence_required=("consumer-impact-review",),
                metadata={"removed_values": change["removed_values"]},
            )
        )
    return findings


def _type_change_finding(field: str, from_type: str, to_type: str) -> dict[str, Any]:
    if (from_type, to_type) == ("integer", "bigint"):
        return _finding(
            change="widen_type",
            field=field,
            from_type=from_type,
            to_type=to_type,
            compatibility="compatible",
            risk="low",
            action="allow",
        )
    if (from_type, to_type) == ("bigint", "integer"):
        return _finding(
            change="narrow_type",
            field=field,
            from_type=from_type,
            to_type=to_type,
            compatibility="breaking",
            risk="high",
            action="block",
            evidence_required=("range-safety-proof",),
        )
    if (from_type, to_type) == ("text", "json") or (from_type, to_type) == (
        "string",
        "json",
    ):
        return _finding(
            change="text_to_json",
            field=field,
            from_type=from_type,
            to_type=to_type,
            compatibility="conditionally_compatible",
            risk="medium",
            action="pause_for_approval",
            evidence_required=("parser-validation", "backfill-plan"),
        )
    return _finding(
        change="incompatible_type_change",
        field=field,
        from_type=from_type,
        to_type=to_type,
        compatibility="breaking",
        risk="high",
        action="block",
        evidence_required=("schema-owner-signoff", "consumer-impact-review"),
    )


def _finding(
    *,
    change: str,
    field: str,
    compatibility: str,
    risk: str,
    action: str,
    from_type: str | None = None,
    to_type: str | None = None,
    evidence_required: tuple[str, ...] = (),
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    finding: dict[str, Any] = {
        "change": change,
        "field": field,
        "compatibility": compatibility,
        "risk": risk,
        "action": action,
    }
    if from_type is not None:
        finding["from"] = from_type
    if to_type is not None:
        finding["to"] = to_type
    if evidence_required:
        finding["evidence_required"] = list(evidence_required)
    if metadata:
        finding.update(dict(metadata))
    return finding


def _max_by_rank(
    findings: list[dict[str, Any]],
    *,
    field: str,
    ranks: Mapping[str, int],
    default: str,
) -> str:
    if not findings:
        return default
    return max((str(finding[field]) for finding in findings), key=lambda value: ranks[value])


def _decision_reason(diff: Mapping[str, Any]) -> str:
    reasons: list[str] = []
    if diff["type_changes"]:
        changed_fields = ", ".join(str(change["field"]) for change in diff["type_changes"])
        reasons.append(f"type changed for {changed_fields}")
    if diff["removed_fields"]:
        removed_fields = ", ".join(str(field) for field in diff["removed_fields"])
        reasons.append(f"fields removed: {removed_fields}")
    if diff["added_pii_fields"]:
        added_pii_fields = ", ".join(str(field) for field in diff["added_pii_fields"])
        reasons.append(
            f"new PII fields detected: {added_pii_fields}"
        )
    if not reasons:
        return "schema drift is compatible with the approved baseline"
    return "; ".join(reasons)
