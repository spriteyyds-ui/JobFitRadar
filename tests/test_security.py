import io
import logging

from crawler.security import RedactingFilter, sanitize_text


def test_cookie_and_tokens_never_enter_logs():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(RedactingFilter())
    logger = logging.getLogger("security-test")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.INFO)
    logger.info(
        "GET https://example.test/?token=secret-token&_signature=secret-signature\n"
        "Cookie: sl_session=secret-session; csrf_token=secret-csrf"
    )
    output = stream.getvalue()
    for secret in (
        "secret-token",
        "secret-signature",
        "secret-session",
        "secret-csrf",
    ):
        assert secret not in output
    assert "[REDACTED]" in output


def test_json_style_credentials_are_redacted():
    value = '{"access_token":"topsecret","csrf_token":"csrfsecret"}'
    sanitized = sanitize_text(value)
    assert "topsecret" not in sanitized
    assert "csrfsecret" not in sanitized


def test_numeric_logging_arguments_keep_their_type():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(RedactingFilter())
    logger = logging.getLogger("security-numeric-test")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.INFO)
    logger.info("等待 %.1f 秒，页码 %s", 1.5, 2)
    assert "等待 1.5 秒，页码 2" in stream.getvalue()


def test_recommendation_and_oauth_codes_are_redacted():
    sanitized = sanitize_text(
        "https://app.mokahr.com/jobs?recommendCode=secret-referral"
        "&code=secret-oauth&external_referral_code=secret-external"
    )
    for secret in ("secret-referral", "secret-oauth", "secret-external"):
        assert secret not in sanitized
