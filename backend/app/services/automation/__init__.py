"""Automation package exports."""
from app.services.automation.base import ApplicationAdapter, AutomationResult
from app.services.automation.ashby_adapter import AshbyAdapter
from app.services.automation.breezy_adapter import BreezyAdapter
from app.services.automation.email_adapter import EmailAdapter
from app.services.automation.generic_playwright_adapter import GenericPlaywrightAdapter
from app.services.automation.government_adapters import (
    GovernmentPortalAdapter,
    create_bank_of_canada_adapter,
    create_city_ottawa_adapter,
    create_cra_adapter,
    create_gatineau_careers_adapter,
    create_gc_jobs_adapter,
    create_ops_careers_adapter,
    create_quebec_emploi_adapter,
)
from app.services.automation.greenhouse_adapter import GreenhouseAdapter
from app.services.automation.icims_adapter import ICIMSAdapter
from app.services.automation.lever_adapter import LeverAdapter
from app.services.automation.recruitee_adapter import RecruiteeAdapter
from app.services.automation.smartrecruiters_adapter import SmartRecruitersAdapter
from app.services.automation.workable_adapter import WorkableAdapter
from app.services.automation.workday_adapter import WorkdayAdapter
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
    "AshbyAdapter",
    "BreezyAdapter",
    "EmailAdapter",
    "GenericPlaywrightAdapter",
    "GovernmentPortalAdapter",
    "GreenhouseAdapter",
    "ICIMSAdapter",
    "LeverAdapter",
    "RecruiteeAdapter",
    "SmartRecruitersAdapter",
    "WorkableAdapter",
    "WorkdayAdapter",
    "SubmissionTracker",
    "ConfirmationResult",
    "ConfirmationType",
    "FailureLog",
    "RetryDecision",
    "create_submission_tracker",
    # Government adapter factories
    "create_gc_jobs_adapter",
    "create_cra_adapter",
    "create_city_ottawa_adapter",
    "create_ops_careers_adapter",
    "create_gatineau_careers_adapter",
    "create_quebec_emploi_adapter",
    "create_bank_of_canada_adapter",
]