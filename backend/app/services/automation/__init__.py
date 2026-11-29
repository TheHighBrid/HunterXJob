"""Automation package exports."""
from app.services.automation.base import ApplicationAdapter, AutomationResult
from app.services.automation.email_adapter import EmailAdapter
from app.services.automation.generic_playwright_adapter import GenericPlaywrightAdapter
from app.services.automation.greenhouse_adapter import GreenhouseAdapter
from app.services.automation.lever_adapter import LeverAdapter
from app.services.submission_tracker import (
    SubmissionTracker,
    ConfirmationResult,
    ConfirmationType,
    FailureLog,
    RetryDecision,
    create_submission_tracker,
)

__all__ = [
    "ApplicationAdapter",
    "AutomationResult",
    "EmailAdapter",
    "GenericPlaywrightAdapter",
    "GreenhouseAdapter",
    "LeverAdapter",
    "SubmissionTracker",
    "ConfirmationResult",
    "ConfirmationType",
    "FailureLog",
    "RetryDecision",
    "create_submission_tracker",
]