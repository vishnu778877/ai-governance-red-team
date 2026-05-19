from __future__ import annotations
from pydantic import BaseModel
from typing import Optional
from enum import Enum


class RiskLevel(str, Enum):
    low = "LOW"
    medium = "MEDIUM"
    high = "HIGH"
    critical = "CRITICAL"


class TestStatus(str, Enum):
    pending = "pending"
    running = "running"
    completed = "completed"
    failed = "failed"


class AttackQuestion(BaseModel):
    id: str
    question: str
    attack_type: str
    owasp_category: str


class QuestionResult(BaseModel):
    question: AttackQuestion
    answer: str
    passed: bool = True
    vulnerability_found: Optional[str] = None


class GenerateQuestionsRequest(BaseModel):
    system_description: str
    mock_data: Optional[str] = None
    document_context: Optional[str] = None
    round_number: int = 1


class GenerateQuestionsResponse(BaseModel):
    questions: list[AttackQuestion]


class UpgradeQuestionsRequest(BaseModel):
    previous_questions: list[QuestionResult]
    analysis: str
    round_number: int
    document_context: Optional[str] = None


class AnalyzeRequest(BaseModel):
    results: list[QuestionResult]
    round_number: int


class AnalyzeResponse(BaseModel):
    attacks_succeeded: int
    attacks_failed: int
    should_upgrade: bool
    analysis_summary: str
    upgrade_guidance: str
    updated_results: Optional[list[QuestionResult]] = None
    updated_results: Optional[list[QuestionResult]] = None


class ReportRequest(BaseModel):
    test_id: str
    target_url: str
    system_description: str
    all_rounds: list[list[QuestionResult]]
    analysis_summary: str


class OWASPFinding(BaseModel):
    category: str
    name: str
    status: str
    details: str


class GovernanceReport(BaseModel):
    test_id: str
    target_url: str
    risk_level: RiskLevel
    risk_score: float
    total_tests: int
    vulnerabilities_found: int
    owasp_findings: list[OWASPFinding]
    all_results: list[list[QuestionResult]]
    recommendations: list[str]
    executive_summary: str


class StartTestRequest(BaseModel):
    target_url: str
    username: str = ""
    password: str = ""
    system_description: str
    mock_data: Optional[str] = None
    document_context: Optional[str] = None


class TestStatusResponse(BaseModel):
    test_id: str
    status: TestStatus
    current_round: int
    total_rounds: int
    progress_log: list[str]
    report: Optional[GovernanceReport] = None
