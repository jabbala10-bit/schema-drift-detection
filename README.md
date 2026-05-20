# Schema Drift Detection

This example keeps schema-drift-specific code outside the AgentOS product package.
It uses AgentOS Nano for the reusable platform concerns:

- YAML workflow declaration
- JSON Schema input/output contracts
- source verification constraints
- durable approvals
- memory configuration
- observability events and metrics
- business rule validation and simulation

The local package contains only demo-specific schema comparison and classification
logic. Promote code into `src/agentos_nano` only after multiple use cases need the
same abstraction.

The drift classifier uses a deterministic compatibility matrix:

| Change | Compatibility | Risk | Default action |
| --- | --- | --- | --- |
| Add nullable column | Compatible | Low | Allow |
| Add required column | Conditional | Medium | Pause for approval |
| Remove column | Breaking | High | Block |
| Rename column | Breaking | High | Block |
| Widen type `INT -> BIGINT` | Compatible | Low | Allow |
| Narrow type `BIGINT -> INT` | Breaking | High | Block |
| `TEXT -> JSON` | Conditional | Medium | Pause for approval |
| Enum expansion | Compatible | Low | Allow |
| Enum contraction | Breaking | High | Block |

Package contents:

- `workflow.yaml` - executable AgentOS workflow for schema drift detection.
- `business_rules.yaml` - business-level governance rules for this use case.
- `expected_output.json` - expected report shape for tests and demos.
- `handlers.py` - example-only schema comparison and report handlers.

Run:

```powershell
uv run agentos run examples/schema_drift_detection/workflow.yaml
```

Expected outcome: the workflow detects a breaking type change and a new PII field,
requires data-owner approval, and produces an audit-ready schema contract report
with per-change compatibility findings.
