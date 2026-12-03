# F1 Workbook/KPI Refresh Applier Report

## Verdict

Pass with warnings

## Run

- Run ID: `20261203T032132Z`
- Created UTC: `2026-12-03T03:21:32.266912+00:00`
- Source status: `needs_manual_review`
- Readiness quality: `blocked_manual_review_required_source`
- Material change: `True`
- Diagnostic publish allowed: `True`
- Downstream eligible: `False`

## Warnings

- diagnostic_only_source_status=needs_manual_review
- readiness_requires_manual_review
- readiness_blocking_issues
- required_source_evidence_unverified
- required_source_status_needs_manual_review
- readiness_quality_blocked_manual_review_required_source

## Outputs

- `history/workbook_kpi_refresh_applier/20261203T032132Z/sandbox_workbook_update_plan_applied.json` (df0f3ed58df6...)
- `history/workbook_kpi_refresh_applier/20261203T032132Z/refreshed_workbook_kpi_readiness.csv` (fd14c33d26f4...)
- `history/workbook_kpi_refresh_applier/20261203T032132Z/F1_Workbook_KPI_SANDBOX_Refresh_Qatar_-_Lusail_-_Lusail_Race_20261203T032132Z.xlsx` (1076e1a32ecd...)
- `history/workbook_kpi_refresh_applier/20261203T032132Z/upstream_latest_manifest_snapshot.json` (ca50eb749b24...)
- `history/workbook_kpi_refresh_applier/20261203T032132Z/upstream_data_readiness_snapshot.json` (6e616d415374...)
- `history/workbook_kpi_refresh_applier/20261203T032132Z/upstream_combined_source_manifest_snapshot.json` (fd7a4290d43f...)

## Governance

- Canonical workbook overwrite: **blocked**
- Stable engine modification: **blocked**
- Model promotion: **blocked**
- Delete/cleanup authority: **blocked**

## Classification

This is a sandbox workbook/KPI refresh artifact. It may support readiness, forecast bundle discipline, and fantasy/race prediction state refresh, but it does not promote model logic.
