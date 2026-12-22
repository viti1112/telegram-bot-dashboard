from __future__ import annotations

import json
import re

import pytest
from conftest import csrf_from, sign_in
from fastapi.testclient import TestClient

PAGES = ("", "/features", "/demo", "/privacy")


def test_root_redirects_by_browser_language(client: TestClient):
    russian = client.get(
        "/", headers={"Accept-Language": "ru-RU,ru;q=0.9"}, follow_redirects=False
    )
    assert russian.headers["location"] == "/ru"
    assert russian.headers["vary"] == "Accept-Language"
    assert client.get("/", follow_redirects=False).headers["location"] == "/en"


@pytest.mark.parametrize("language", ["ru", "en"])
@pytest.mark.parametrize("page", PAGES)
def test_public_pages_have_seo_metadata(client: TestClient, language, page):
    response = client.get(f"/{language}{page}")
    html = response.text
    url = f"https://crm.example.test/{language}{page}"

    assert response.status_code == 200
    assert f'<html lang="{language}">' in html
    assert f'<link rel="canonical" href="{url}">' in html
    for alternate in ("ru", "en", "x-default"):
        assert f'hreflang="{alternate}"' in html
    assert html.count("<h1") == 1
    assert re.search(r'<meta name="description" content="[^"]{50,170}">', html)
    assert re.search(r"<title>[^<]{10,65}</title>", html)
    assert "x-robots-tag" not in response.headers


def test_home_page_has_valid_structured_data(client: TestClient):
    html = client.get("/ru").text
    raw = re.search(
        r'<script type="application/ld\+json">(.*?)</script>', html, re.DOTALL
    ).group(1)
    types = {item["@type"] for item in json.loads(raw)["@graph"]}
    assert {"Organization", "SoftwareApplication", "FAQPage"} <= types


def test_unknown_language_and_page_return_404(client: TestClient):
    assert client.get("/de").status_code == 404
    assert client.get("/en/nothing").status_code == 404


def test_robots_and_sitemap(client: TestClient):
    robots = client.get("/robots.txt").text
    assert "Disallow: /app" in robots
    assert "Sitemap: https://crm.example.test/sitemap.xml" in robots

    sitemap = client.get("/sitemap.xml")
    assert sitemap.headers["content-type"].startswith("application/xml")
    assert sitemap.text.count("<loc>") == len(PAGES) * 2
    assert "/app" not in sitemap.text


def test_demo_request_becomes_a_contact(client: TestClient):
    token = csrf_from(client.get("/en/demo").text)
    response = client.post(
        "/en/demo",
        data={
            "csrf_token": token,
            "name": "Website Visitor",
            "email": "visitor@example.com",
            "message": "Show me a demo",
            "consent": "on",
        },
        follow_redirects=False,
    )
    assert response.headers["location"] == "/en/demo?sent=1"

    sign_in(client)
    assert "Website Visitor" in client.get("/app/contacts").text


def test_demo_form_validates_consent_csrf_and_honeypot(client: TestClient):
    token = csrf_from(client.get("/en/demo").text)
    valid = {"csrf_token": token, "name": "Bot", "email": "b@example.com"}

    assert client.post("/en/demo", data=valid).status_code == 400
    forged = {**valid, "consent": "on", "csrf_token": "forged"}
    assert client.post("/en/demo", data=forged).status_code == 400
    trapped = {**valid, "consent": "on", "website": "http://spam.example"}
    client.post("/en/demo", data=trapped)

    sign_in(client)
    assert "b@example.com" not in client.get("/app/contacts").text


def test_demo_form_is_rate_limited(client: TestClient):
    token = csrf_from(client.get("/en/demo").text)
    data = {
        "csrf_token": token,
        "name": "Repeat",
        "email": "r@example.com",
        "consent": "on",
    }
    codes = [
        client.post("/en/demo", data=data, follow_redirects=False).status_code
        for _ in range(7)
    ]
    assert codes[-1] == 429
