from datetime import date, datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class ZoneFocus(BaseModel):
    zone_id: str = Field(description="An exact zone_id from the supplied risk data")
    observation: str = Field(description="A brief observation grounded only in supplied facts")
    officer_check: str = Field(description="A practical check for the officer; do not create an action order")


class PredictZoneAssessment(BaseModel):
    zone_id: str = Field(description="An exact zone_id from the supplied risk data")
    level: Literal["insufficient_data", "low", "moderate", "high", "severe"]
    evidence: str = Field(description="Briefly cite only supplied forecast/history evidence")
    officer_check: str = Field(description="A verification step for the officer; do not issue an order")


class PredictAgentOutput(BaseModel):
    # Numeric model output is not a field here. Groq must not be asked to produce it.
    # run_predict_agent attaches the service snapshot as model_forecasts on the API response.
    summary: str = Field(description="Cite trained_model_forecasts exactly: target date, predicted mm or probability, alert threshold and whether it is crossed, confidence, test metrics, and the limitation. If available is false, say that model output is unavailable and quote unavailable_reason. Do not invent or replace any number.")
    zone_assessments: List[PredictZoneAssessment] = Field(description="Qualitative evidence-based assessment for the supplied zones; use insufficient_data where source evidence is missing. Do not invent a probability for a zone.")
    focus_zones: List[ZoneFocus] = Field(description="Zero to three zones needing the closest review")
    data_gaps: List[str] = Field(description="Only missing or explicitly failed inputs in the supplied data")


class HistoryQueryIntent(BaseModel):
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    zone_id: Optional[str] = Field(default=None, description="One exact ID from the supplied allowed hotspot list; null means all mapped hotspots")
    hazard: Literal["rain", "flood", "storm", "weather", "other"] = "other"
    clarification_needed: bool = False
    clarification_question: str = ""
    interpreted_request: str = ""


class ZonePreparationNote(BaseModel):
    zone_id: str = Field(description="An exact zone_id from the supplied risk and preparation data")
    note: str = Field(description="Short readiness interpretation grounded only in supplied recommendations")
    officer_check: str = Field(description="A verification step for the officer, never a dispatch instruction")


class ReadinessAction(BaseModel):
    action: str = Field(description="A concise preparedness task supported by supplied forecast, historical impacts, or resource status")
    reason: str = Field(description="Which supplied evidence makes this task relevant")
    zone_id: str = Field(description="An exact supplied zone ID, or the empty string for city-wide actions")
    officer_check: str = Field(description="How an officer can verify completion; never issue dispatch orders")


class OperationsCalendarEvent(BaseModel):
    id: str
    start: datetime
    end: datetime
    category: Literal["traffic", "evacuation", "resources", "advisory"]
    title: str
    location: str
    details: str
    assigned_unit: Optional[str] = None
    status: Literal["planned", "approved", "rejected"] = "planned"


class OperationsCalendar(BaseModel):
    valid_from: datetime
    valid_until: datetime
    events: List[OperationsCalendarEvent] = Field(default_factory=list)


class PrepareAgentOutput(BaseModel):
    summary: str = Field(description="Short synthesis of the preparedness recommendations")
    zone_notes: List[ZonePreparationNote]
    readiness_actions: List[ReadinessAction] = Field(default_factory=list)
    readiness_gaps: List[str]
    operations_calendar: OperationsCalendar = Field(description="A structured calendar for the next 72 hours, grounded in supplied facts")


class SmsDraft(BaseModel):
    # No hard max_length: a slightly long Telugu/Hindi draft used to fail validation and kill the whole Respond run.
    # The workflow trims each draft to 320 characters afterwards.
    en: str = Field(description="Aim for under 160 characters")
    hi: str = Field(description="Aim for under 160 characters")
    te: str = Field(description="Aim for under 160 characters")


class ResponsePriority(BaseModel):
    zone_id: str = Field(description="An exact supplied zone ID, or the empty string for city-wide priorities")
    situation: str = Field(description="A concise summary of reported active incidents and relevant risk facts")
    recommended_steps: List[str] = Field(description="Suggested response coordination steps for an officer to review; never issue dispatch orders")
    officer_check: str = Field(description="What the officer should verify before taking action")


class RespondAgentOutput(BaseModel):
    summary: str = Field(description="Situation summary grounded in supplied live risk and operational records")
    priorities: List[ResponsePriority] = Field(description="Ordered response areas that have supplied incident or elevated risk evidence")
    immediate_checks: List[str] = Field(description="Officer verification checks; not automated actions")
    data_gaps: List[str] = Field(description="Missing or stale sources and operational information")
    sms_draft: SmsDraft = Field(description="Officer-reviewable public safety alert in English, Hindi and Telugu; use a helpline placeholder")
