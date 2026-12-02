"""Tests for submission tracker: confirmation detection, failure tracking, retry logic."""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app.models import (
    AdapterSelectorCache,
    Application,
    FailureLog,
    JobPosting,
    SubmissionConfirmation,
)
from app.services.submission_tracker import (
    SubmissionTracker,
    ConfirmationType,
    ErrorType,
    RetryDecision,
    TRANSIENT_ERRORS,
    BLOCKER_ERRORS,
)


class FakePage:
    def __init__(self, content: str = "", url: str = "https://example.com/apply"):
        self._content = content
        self._url = url

    def content(self) -> str:
        return self._content

    @property
    def url(self) -> str:
        return self._url

    def locator(self, selector: str):
        mock = MagicMock()
        mock.count.return_value = 0
        mock.first.inner_text.return_value = ""
        return mock


class FakeApplication:
    def __init__(self, id: str = "app-1"):
        self.id = id
        self.status = "queued"
        self.submitted_at = None


class FakeJobPosting:
    def __init__(
        self,
        id: str = "job-1",
        company: str = "TestCorp",
        external_id: str = "req-123",
        url: str = "https://testcorp.com/jobs/req-123",
    ):
        self.id = id
        self.company = company
        self.external_id = external_id
        self.url = url


def test_confirmation_by_message(db_session):
    """Confirmation detected via thank-you message on page."""
    tracker = SubmissionTracker(db_session)
    app = FakeApplication()
    page = FakePage(content="Thank you for applying! Your application has been received.")

    result = tracker.check_confirmation(page, app.id)

    assert result.confirmed is True
    assert result.confirmation_type == ConfirmationType.MESSAGE


def test_confirmation_by_redirect(db_session):
    """Confirmation detected via redirect to thank-you page."""
    tracker = SubmissionTracker(db_session)
    app = FakeApplication()
    page = FakePage(url="https://testcorp.com/thank-you?ref=123")

    result = tracker.check_confirmation(page, app.id)

    assert result.confirmed is True
    assert result.confirmation_type == ConfirmationType.REDIRECT
    assert "thank-you" in result.redirect_url


def test_confirmation_by_reference_id(db_session):
    """Confirmation detected via reference ID element (when no message)."""
    tracker = SubmissionTracker(db_session)
    app = FakeApplication()
    # Page without confirmation message keywords but with reference ID
    page = FakePage(content="Your ref is REF-12345.")

    # Mock the reference ID finder
    original_find = tracker._find_reference_id_element
    tracker._find_reference_id_element = lambda p: "REF-12345"

    result = tracker.check_confirmation(page, app.id)

    assert result.confirmed is True
    # Note: message detection happens first, so this will be MESSAGE type
    # The reference_id is still extracted
    assert result.reference_id == "REF-12345"

    tracker._find_reference_id_element = original_find


def test_confirmation_by_dom_transition(db_session):
    """Confirmation detected via DOM transition (form hidden, success shown)."""
    tracker = SubmissionTracker(db_session)
    app = FakeApplication()
    page = FakePage(content="Your application was submitted successfully.")

    # Mock DOM transition check
    original_check = tracker._check_dom_transition
    tracker._check_dom_transition = lambda p: True

    result = tracker.check_confirmation(page, app.id)

    assert result.confirmed is True
    assert result.confirmation_type == ConfirmationType.DOM_TRANSITION

    tracker._check_dom_transition = original_check


def test_no_confirmation_returns_false(db_session):
    """No confirmation signals returns unconfirmed."""
    tracker = SubmissionTracker(db_session)
    app = FakeApplication()
    page = FakePage(content="Please fill out the form below.")

    result = tracker.check_confirmation(page, app.id)

    assert result.confirmed is False


def test_blocked_detection_captcha(db_session):
    """CAPTCHA detection returns blocked status."""
    tracker = SubmissionTracker(db_session)
    app = FakeApplication()
    page = FakePage(content="Please verify you are human. CAPTCHA challenge.")

    result = tracker.check_confirmation(page, app.id)

    assert result.confirmed is False
    assert result.evidence.get("blocked") is True


def test_closed_posting_detection(db_session):
    """Closed/expired posting detection."""
    tracker = SubmissionTracker(db_session)
    app = FakeApplication()
    page = FakePage(content="This position has been filled and is no longer accepting applications.")

    result = tracker.check_confirmation(page, app.id)

    assert result.confirmed is False
    assert result.evidence.get("closed") is True


def test_record_confirmation_creates_db_entry(db_session):
    """Recording confirmation creates SubmissionConfirmation entry."""
    from app.services.submission_tracker import ConfirmationResult
    from app.models import Application as ORMApplication

    tracker = SubmissionTracker(db_session)
    # Create a real ORM Application object
    app = ORMApplication(id="app-1", job_posting_id="job-1", status="queued")
    db_session.add(app)
    db_session.commit()

    job = FakeJobPosting(id="job-1", company="TestCorp", external_id="req-123")

    result = ConfirmationResult(
        confirmed=True,
        confirmation_type=ConfirmationType.MESSAGE,
        confirmation_text="Thank you for applying",
        reference_id="REF-123",
    )

    confirmation = tracker.record_confirmation(app, job, result)

    assert confirmation.id is not None
    assert confirmation.application_id == "app-1"
    assert confirmation.job_posting_id == "job-1"
    assert confirmation.employer == "TestCorp"
    assert confirmation.requisition_id == "req-123"
    assert confirmation.confirmation_type == "message"
    assert confirmation.reference_id == "REF-123"

    # Application status should be updated in DB
    db_session.refresh(app)
    assert app.status == "applied"
    assert app.submitted_at is not None


def test_duplicate_detection_by_requisition(db_session):
    """Duplicate detection by employer + requisition ID."""
    tracker = SubmissionTracker(db_session)
    app = FakeApplication(id="app-1")
    job = FakeJobPosting(id="job-1", company="TestCorp", external_id="req-123")

    # Record first confirmation
    from app.services.submission_tracker import ConfirmationResult
    result = ConfirmationResult(confirmed=True, confirmation_type=ConfirmationType.MESSAGE)
    tracker.record_confirmation(app, job, result)

    # Check duplicate
    is_dup = tracker.is_duplicate("TestCorp", "req-123", "https://testcorp.com/jobs/req-123")
    assert is_dup is True

    # Different requisition should not be duplicate
    is_dup = tracker.is_duplicate("TestCorp", "req-456", "https://testcorp.com/jobs/req-456")
    assert is_dup is False


def test_duplicate_detection_by_url(db_session):
    """Duplicate detection by employer + normalized URL when no requisition ID."""
    tracker = SubmissionTracker(db_session)
    app = FakeApplication(id="app-1")
    job = FakeJobPosting(id="job-1", company="TestCorp", external_id=None, url="https://testcorp.com/jobs/abc")

    from app.services.submission_tracker import ConfirmationResult
    result = ConfirmationResult(confirmed=True, confirmation_type=ConfirmationType.MESSAGE)
    tracker.record_confirmation(app, job, result)

    is_dup = tracker.is_duplicate("TestCorp", None, "https://testcorp.com/jobs/abc")
    assert is_dup is True


def test_classify_error_timeout(db_session):
    """Timeout error classification."""
    tracker = SubmissionTracker(db_session)
    error_type = tracker.classify_error(Exception("Navigation timeout"), None)
    assert error_type == ErrorType.TIMEOUT


def test_classify_error_network(db_session):
    """Network error classification."""
    tracker = SubmissionTracker(db_session)
    error_type = tracker.classify_error(Exception("Connection refused"), None)
    assert error_type == ErrorType.NETWORK


def test_classify_error_rate_limit(db_session):
    """Rate limit (429) error classification."""
    tracker = SubmissionTracker(db_session)
    error_type = tracker.classify_error(Exception("HTTP 429 Too Many Requests"), None)
    assert error_type == ErrorType.RATE_LIMIT


def test_classify_error_captcha(db_session):
    """CAPTCHA error classification."""
    tracker = SubmissionTracker(db_session)
    page = FakePage(content="CAPTCHA challenge: verify you are human")
    error_type = tracker.classify_error(Exception("Blocked"), page)
    assert error_type == ErrorType.CAPTCHA


def test_classify_error_selector(db_session):
    """Selector not found error classification."""
    tracker = SubmissionTracker(db_session)
    error_type = tracker.classify_error(Exception("Element not found: selector failed"), None)
    assert error_type == ErrorType.SELECTOR


def test_failure_log_creation_and_retry(db_session):
    """Failure log created and retry decision made for transient errors."""
    tracker = SubmissionTracker(db_session)

    failure, decision = tracker.record_failure(
        platform="greenhouse",
        error=Exception("Connection timeout"),
        selector_or_field="email",
        page=None,
    )

    assert failure.platform == "greenhouse"
    assert failure.error_type == ErrorType.TIMEOUT.value
    assert failure.selector_or_field == "email"
    assert failure.is_transient is True
    assert failure.max_retries == 5  # MAX_RETRIES_TRANSIENT
    assert failure.retry_count == 1
    assert decision.should_retry is True
    assert decision.delay_seconds > 0


def test_failure_log_blocker_limited_retries(db_session):
    """Blocker errors get limited retries."""
    tracker = SubmissionTracker(db_session)

    failure, decision = tracker.record_failure(
        platform="greenhouse",
        error=Exception("CAPTCHA required"),
        page=FakePage(content="CAPTCHA"),
    )

    assert failure.error_type == ErrorType.CAPTCHA.value
    assert failure.is_transient is False
    assert failure.max_retries == 1  # MAX_RETRIES_BLOCKER
    assert decision.should_retry is True  # First attempt
    assert decision.is_transient is False


def test_failure_log_selector_few_retries(db_session):
    """Selector errors get few retries."""
    tracker = SubmissionTracker(db_session)

    failure, decision = tracker.record_failure(
        platform="greenhouse",
        error=Exception("Selector not found"),
        selector_or_field="submit_button",
    )

    assert failure.error_type == ErrorType.SELECTOR.value
    assert failure.max_retries == 3  # MAX_RETRIES_SELECTOR


def test_retry_backoff_increases(db_session):
    """Retry delay increases with exponential backoff."""
    tracker = SubmissionTracker(db_session)
    # Use very short base delay for testing
    tracker.BASE_DELAY_SECONDS = 0.01
    tracker.MAX_DELAY_SECONDS = 1.0

    # First failure
    failure1, decision1 = tracker.record_failure("greenhouse", Exception("timeout"), "email")
    delay1 = decision1.delay_seconds
    assert decision1.should_retry is True
    assert delay1 > 0

    # Wait for cooldown to expire
    import time
    time.sleep(delay1 + 0.01)

    # Second failure (same error) - should have larger delay
    failure2, decision2 = tracker.record_failure("greenhouse", Exception("timeout"), "email")
    delay2 = decision2.delay_seconds
    assert failure2.retry_count == 2
    assert decision2.should_retry is True
    assert delay2 > delay1  # Exponential backoff


def test_cooldown_prevents_retry(db_session):
    """Cooldown prevents immediate retry."""
    tracker = SubmissionTracker(db_session)

    failure, decision = tracker.record_failure("greenhouse", Exception("timeout"), "email")
    assert decision.should_retry is True

    # Immediately check again - should be in cooldown
    decision2 = tracker.should_retry(failure)
    assert decision2.should_retry is False
    assert "cooldown" in decision2.reason.lower()


def test_mark_failure_resolved(db_session):
    """Marking failure as resolved prevents future retries."""
    tracker = SubmissionTracker(db_session)

    failure, _ = tracker.record_failure("greenhouse", Exception("timeout"), "email")
    tracker.mark_failure_resolved(failure)

    decision = tracker.should_retry(failure)
    assert decision.should_retry is False
    assert "resolved" in decision.reason.lower()


def test_selector_cache_success(db_session):
    """Caching successful selector and retrieving it."""
    tracker = SubmissionTracker(db_session)

    # Cache a selector
    tracker.cache_selector("greenhouse", "email", "input[name='email']", success=True)

    # Retrieve it
    cached = tracker.get_cached_selector("greenhouse", "email")
    assert cached == "input[name='email']"


def test_selector_cache_updates_confidence(db_session):
    """Selector confidence updates with success/failure."""
    tracker = SubmissionTracker(db_session)

    # First success
    tracker.cache_selector("greenhouse", "email", "input[name='email']", success=True)
    # Second success
    tracker.cache_selector("greenhouse", "email", "input[name='email']", success=True)
    # One failure
    tracker.cache_selector("greenhouse", "email", "input[name='email']", success=False)

    cached = tracker.get_cached_selector("greenhouse", "email")
    assert cached == "input[name='email']"

    # Check confidence in DB
    from sqlalchemy import select
    cache_entry = db_session.execute(
        select(AdapterSelectorCache).where(
            AdapterSelectorCache.platform == "greenhouse",
            AdapterSelectorCache.selector_key == "email",
        )
    ).scalars().first()
    assert cache_entry is not None
    assert cache_entry.success_count == 2
    assert cache_entry.failure_count == 1
    assert cache_entry.confidence == 2/3  # 2 successes, 1 failure


def test_low_confidence_selector_not_returned(db_session):
    """Selectors with low confidence (< 0.7) are not returned."""
    tracker = SubmissionTracker(db_session)

    tracker.cache_selector("greenhouse", "email", "bad_selector", success=False)
    tracker.cache_selector("greenhouse", "email", "bad_selector", success=False)

    cached = tracker.get_cached_selector("greenhouse", "email")
    assert cached is None  # Confidence too low


def test_common_selectors_seeded(db_session):
    """Common selectors are seeded correctly."""
    tracker = SubmissionTracker(db_session)
    tracker.seed_common_selectors()

    email_selectors = tracker.get_common_selectors("email")
    assert len(email_selectors) > 0
    assert "input[type='email']" in email_selectors

    submit_selectors = tracker.get_common_selectors("submit")
    assert len(submit_selectors) > 0
    assert any("submit" in s.lower() for s in submit_selectors)


def test_transient_error_constants():
    """Verify transient error types are correctly defined."""
    assert ErrorType.TIMEOUT in TRANSIENT_ERRORS
    assert ErrorType.NETWORK in TRANSIENT_ERRORS
    assert ErrorType.RATE_LIMIT in TRANSIENT_ERRORS
    assert ErrorType.CAPTCHA not in TRANSIENT_ERRORS
    assert ErrorType.CLOSED not in TRANSIENT_ERRORS
    assert ErrorType.MFA not in TRANSIENT_ERRORS


def test_blocker_error_constants():
    """Verify blocker error types are correctly defined."""
    assert ErrorType.CLOSED in BLOCKER_ERRORS
    assert ErrorType.EXPIRED_SESSION in BLOCKER_ERRORS
    assert ErrorType.MFA in BLOCKER_ERRORS
    assert ErrorType.CAPTCHA in BLOCKER_ERRORS
    assert ErrorType.TIMEOUT not in BLOCKER_ERRORS


def test_deduplication_key_property(db_session):
    """SubmissionConfirmation.deduplication_key property works correctly."""
    # With requisition ID
    conf1 = SubmissionConfirmation(
        employer="TestCorp",
        requisition_id="req-123",
        normalized_url="https://testcorp.com/jobs/req-123",
    )
    assert conf1.deduplication_key == "testcorp|req-123"

    # Without requisition ID (uses URL)
    conf2 = SubmissionConfirmation(
        employer="TestCorp",
        requisition_id=None,
        normalized_url="https://testcorp.com/jobs/abc",
    )
    assert conf2.deduplication_key == "testcorp|https://testcorp.com/jobs/abc"


def test_failure_log_is_in_cooldown_property(db_session):
    """FailureLog.is_in_cooldown property works correctly."""
    from datetime import timezone
    failure = FailureLog(
        platform="greenhouse",
        error_type=ErrorType.TIMEOUT.value,
        cooldown_until=datetime.now(timezone.utc) + timedelta(seconds=60),
    )
    assert failure.is_in_cooldown is True

    failure.cooldown_until = datetime.now(timezone.utc) - timedelta(seconds=60)
    assert failure.is_in_cooldown is False

    failure.cooldown_until = None
    assert failure.is_in_cooldown is False


def test_max_retries_exceeded_no_retry(db_session):
    """Exceeding max retries prevents further retries."""
    tracker = SubmissionTracker(db_session)

    # Manually create a failure at max retries (exceeded)
    failure = FailureLog(
        platform="greenhouse",
        error_type=ErrorType.TIMEOUT.value,
        selector_or_field="email",
        error_message="timeout",
        retry_count=6,  # Exceeds max_retries=5
        max_retries=5,
        is_transient=True,
    )
    db_session.add(failure)
    db_session.commit()

    decision = tracker.should_retry(failure)
    assert decision.should_retry is False
    assert "max retries" in decision.reason.lower()