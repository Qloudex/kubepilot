"""Cluster API routes."""

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from kubepilot_api.config import get_settings
from kubepilot_api.incident_store import get_incident_report_store
from kubepilot_api.schemas import (
    ClusterHealthResponse,
    DeploymentDiagnosisResponse,
    EvidenceItemResponse,
    IncidentReportResponse,
    IncidentReportsResponse,
    RemediationPlanResponse,
)
from kubepilot_api.services.cluster import ClusterService, get_cluster_service

router = APIRouter(prefix="/api/v1/cluster", tags=["cluster"])


@router.get("/health", response_model=ClusterHealthResponse)
async def cluster_health(
    namespace: str | None = Query(default=None, min_length=1),
    service: ClusterService = Depends(get_cluster_service),
) -> ClusterHealthResponse:
    """Return a Kubernetes workload health summary."""

    try:
        return await service.health(namespace=namespace)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/incident-reports", response_model=IncidentReportsResponse)
async def generated_incident_reports(
    limit: int = Query(default=20, ge=1, le=100),
) -> IncidentReportsResponse:
    """Return recently generated incident report artifacts."""

    settings = get_settings()
    _ensure_report_action()
    reports = get_incident_report_store().list(limit=100)
    if settings.allowed_namespaces:
        reports = [
            report for report in reports
            if _report_namespace(report.impacted_resource) in settings.allowed_namespaces
        ]
    return IncidentReportsResponse(reports=reports[:limit])


@router.get("/incident-reports/{report_id}.md")
async def saved_incident_report_markdown(report_id: str) -> Response:
    """Export the saved report snapshot without another cluster inspection."""

    report = await generated_incident_report(report_id)
    return Response(_incident_report_markdown(report), media_type="text/markdown; charset=utf-8")


@router.get("/incident-reports/{report_id}", response_model=IncidentReportResponse)
async def generated_incident_report(report_id: str) -> IncidentReportResponse:
    """Return one generated incident report artifact by ID."""

    report = get_incident_report_store().get(report_id)
    _ensure_report_action()
    settings = get_settings()
    if report is None or (
        settings.allowed_namespaces
        and _report_namespace(report.impacted_resource) not in settings.allowed_namespaces
    ):
        raise HTTPException(status_code=404, detail="Incident report not found")
    return report


def _report_namespace(impacted_resource: str) -> str | None:
    parts = impacted_resource.split("/")
    return parts[0] if len(parts) == 3 and parts[1] == "deployment" else None


def _ensure_report_action() -> None:
    settings = get_settings()
    if settings.allowed_actions and "deployment:incident-report" not in settings.allowed_actions:
        raise HTTPException(status_code=403, detail="Report access is not allowed")


@router.get(
    "/namespaces/{namespace}/deployments/{name}/diagnose",
    response_model=DeploymentDiagnosisResponse,
)
async def diagnose_deployment(
    namespace: str,
    name: str,
    service: ClusterService = Depends(get_cluster_service),
) -> DeploymentDiagnosisResponse:
    """Return a deployment diagnosis for a Kubernetes workload."""

    try:
        diagnosis = await service.diagnose_deployment(namespace=namespace, name=name)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if diagnosis is None:
        raise HTTPException(status_code=404, detail="Deployment not found")
    return diagnosis


@router.get(
    "/namespaces/{namespace}/deployments/{name}/incident-report",
    response_model=IncidentReportResponse,
)
async def deployment_incident_report(
    namespace: str,
    name: str,
    service: ClusterService = Depends(get_cluster_service),
) -> IncidentReportResponse:
    """Return a structured incident report for a Kubernetes deployment."""

    try:
        report = await service.deployment_incident_report(namespace=namespace, name=name)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if report is None:
        raise HTTPException(status_code=404, detail="Deployment not found")
    return report


@router.get("/namespaces/{namespace}/deployments/{name}/incident-report.md")
async def deployment_incident_report_markdown(
    namespace: str,
    name: str,
    service: ClusterService = Depends(get_cluster_service),
) -> Response:
    """Return a deployment incident report as markdown."""

    try:
        report = await service.deployment_incident_report(namespace=namespace, name=name)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if report is None:
        raise HTTPException(status_code=404, detail="Deployment not found")
    return Response(
        _incident_report_markdown(report),
        media_type="text/markdown; charset=utf-8",
    )


@router.get(
    "/namespaces/{namespace}/deployments/{name}/remediation-plan",
    response_model=RemediationPlanResponse,
)
async def deployment_remediation_plan(
    namespace: str,
    name: str,
    service: ClusterService = Depends(get_cluster_service),
) -> RemediationPlanResponse:
    """Return an approval-gated remediation plan for a Kubernetes deployment."""

    try:
        plan = await service.remediation_plan(namespace=namespace, name=name)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if plan is None:
        raise HTTPException(status_code=404, detail="Deployment not found")
    return plan


def _incident_report_markdown(report: IncidentReportResponse) -> str:
    lines = [
        f"# {report.title}",
        "",
        f"- Report ID: {report.report_id}",
        f"- Generated at: {report.generated_at.isoformat().replace('+00:00', 'Z')}",
        f"- Severity: {report.severity}",
        f"- Impacted resource: {report.impacted_resource}",
        f"- Evidence status: {report.evidence_status}",
        f"- Evidence note: {report.evidence_note}",
        "",
        "## Summary",
        "",
        report.summary,
        "",
        "## Probable Cause",
        "",
        report.probable_cause,
        "",
        "## Operator Impact",
        "",
        report.operator_impact,
        "",
        "## Status Update",
        "",
        report.status_update,
        "",
        "## Evidence",
        "",
    ]
    lines.extend(_evidence_markdown(item) for item in report.evidence)
    lines.extend(["", "## Timeline", ""])
    lines.extend(_evidence_markdown(item) for item in report.timeline)
    lines.extend(["", "## Next Actions", ""])
    lines.extend(f"- {action}" for action in report.next_actions)
    if report.sources:
        lines.extend(["", "## Sources", ""])
        lines.extend(f"- {source}" for source in report.sources)
    return "\n".join(lines) + "\n"


def _evidence_markdown(item: EvidenceItemResponse) -> str:
    source_time = item.source_timestamp.isoformat() if item.source_timestamp else "unknown"
    collected = item.collected_at.isoformat() if item.collected_at else "unknown"
    reference = f" [reference: {item.reference}]" if item.reference else ""
    return (
        f"- **{item.source}:** {item.message}{reference} "
        f"(source time: {source_time}; collected: {collected})"
    )
