"""Pydantic v2 request and response schemas for the LogPulse FastAPI backend."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class DatasetInfo(BaseModel):
    dataset_name: str
    total_logs: int
    parse_success_rate: float
    error_count: int
    warn_count: int
    template_count: int
    flagged_anomalies_total: int
    evidence_records_total: int
    time_range: dict[str, Any]


class DatasetsResponse(BaseModel):
    datasets: list[DatasetInfo]
    calibration_note: str


class AnomalyRecord(BaseModel):
    anomaly_id: str
    dataset_name: str
    unit_id: str
    entity_id: str | None = None
    service_or_component: str | None = None
    timestamp: str | None = None
    anomaly_score: float
    risk_level: str
    anomaly_category: str
    s_statistical: float | None = None
    s_ml: float | None = None
    s_pattern: float | None = None
    s_rule: float | None = None
    rule_override: bool
    explanation: str
    evidence_ids: list[str]
    split: str


class AnomaliesListResponse(BaseModel):
    count: int
    calibration_note: str
    items: list[AnomalyRecord]


class EvidenceRecord(BaseModel):
    evidence_id: str
    anomaly_id: str
    log_id: str
    timestamp: str | None = None
    template_id: int
    detector_name: str
    observed_value: float | None = None
    baseline_value: float | None = None
    deviation: float | None = None
    reason: str
    message: str


class EvidenceListResponse(BaseModel):
    anomaly_id: str
    dataset_name: str
    count: int
    records: list[EvidenceRecord]


class ModelsResponse(BaseModel):
    dataset_name: str
    fusion_mode: str | None = None
    operating_threshold: float | None = None
    kept_ml_detectors: list[str] = Field(default_factory=list)
    dropped_ml_detectors: list[str] = Field(default_factory=list)
    selection_table: list[dict[str, Any]] = Field(default_factory=list)
    ml_detector_metadata: dict[str, Any] = Field(default_factory=dict)
    v1_vs_v2_comparison: dict[str, Any] | None = None
    supervised_reference: dict[str, Any] | None = None
    semi_supervised_detectors: list[dict[str, Any]] | None = None


class ScoreTextRequest(BaseModel):
    text: str = Field(..., min_length=1, description="Raw log text (single or multi-line).")
    dataset: str = Field(default="auto", description="'auto' or manual override: hdfs|openstack|apache|linux")


class ScoreResponse(BaseModel):
    mode: str
    calibration_note: str
    datasets_detected: list[str]
    routing: dict[str, Any]
    by_dataset: dict[str, Any]
    unified_results: list[dict[str, Any]]
    unknown_lines: list[dict[str, Any]]


class AdvisorChatRequest(BaseModel):
    question: str = Field(..., min_length=1)
    dataset: str | None = None
    anomaly_id: str | None = None


class AdvisorChatResponse(BaseModel):
    answer: str
    mode: str
    tool_calls: list[dict[str, Any]]
    evidence_ids: list[str]
    refused: bool
