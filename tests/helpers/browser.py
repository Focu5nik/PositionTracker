from django.conf import settings
from django.test import Client
from django.urls import reverse


def issue_csrf(browser):
    response = browser.get(reverse("auth-csrf"))
    assert response.status_code == 200
    assert settings.CSRF_COOKIE_NAME in response.cookies
    assert "no-store" in response.headers["Cache-Control"]
    return response.json()["csrfToken"]


def post_login(browser, credentials, **headers):
    return browser.post(
        reverse("auth-login"), credentials, content_type="application/json", **headers
    )


def signed_in(owner):
    browser = Client(enforce_csrf_checks=True)
    browser.force_login(owner)
    return browser, issue_csrf(browser)


def post_run(browser, company, csrf, payload, key="browser-1"):
    return browser.post(
        reverse("company-tracking-runs", args=[company.pk]),
        payload,
        content_type="application/json",
        headers={"X-CSRFToken": csrf, "Idempotency-Key": key},
    )
