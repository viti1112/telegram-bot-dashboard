"""Public, indexable pages: landing, features, demo request and privacy."""

from __future__ import annotations

import json
import secrets
from xml.sax.saxutils import escape

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import (
    HTMLResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from markupsafe import Markup
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from app.forms import ContactRequest
from app.i18n import LANGUAGES, preferred_language
from app.security import LoginRateLimiter, csrf_matches
from app.services import record_lead
from app.site_content import CONTENT, PAGE_SLUGS
from app.web import TEMPLATES, client_key

FORM_COOKIE = "form_csrf"
DEMO_ATTEMPTS = 5
DEMO_WINDOW_SECONDS = 10 * 60


def _url(base: str, language: str, slug: str) -> str:
    return f"{base}/{language}/{slug}" if slug else f"{base}/{language}"


def _structured_data(request: Request, language: str, slug: str) -> Markup:
    settings = request.app.state.settings
    base, name = settings.public_base_url, settings.site_name
    content = CONTENT[language]
    page = content["pages"][slug]
    graph: list[dict] = [
        {"@type": "Organization", "@id": f"{base}/#org", "name": name, "url": base},
        {
            "@type": "WebPage",
            "url": _url(base, language, slug),
            "name": page["title"].format(name=name),
            "inLanguage": language,
        },
    ]
    if not slug:
        graph.append(
            {
                "@type": "SoftwareApplication",
                "name": name,
                "applicationCategory": "BusinessApplication",
                "operatingSystem": "Web",
                "description": page["description"],
                "publisher": {"@id": f"{base}/#org"},
            }
        )
        graph.append(
            {
                "@type": "FAQPage",
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": question,
                        "acceptedAnswer": {"@type": "Answer", "text": answer},
                    }
                    for question, answer in content["faq"]
                ],
            }
        )
    data = {"@context": "https://schema.org", "@graph": graph}
    # "<" is escaped so no value can close the surrounding script element.
    return Markup(json.dumps(data, ensure_ascii=False).replace("<", "\\u003c"))


def _render(
    request: Request,
    language: str,
    slug: str,
    status_code: int = 200,
    **context: object,
) -> HTMLResponse:
    settings = request.app.state.settings
    base = settings.public_base_url
    content = CONTENT[language]
    page = content["pages"][slug]
    token = request.cookies.get(FORM_COOKIE) or secrets.token_urlsafe(32)
    response = TEMPLATES.TemplateResponse(
        request=request,
        name=f"site/{slug or 'home'}.html",
        context={
            "lang": language,
            "slug": slug,
            "c": content,
            "page": page,
            "title": page["title"].format(name=settings.site_name),
            "site_name": settings.site_name,
            "contact_email": settings.contact_email,
            "canonical": _url(base, language, slug),
            "alternates": [(code, _url(base, code, slug)) for code in LANGUAGES],
            "default_url": _url(base, "en", slug),
            "structured_data": _structured_data(request, language, slug),
            "csrf_token": token,
            **context,
        },
        status_code=status_code,
    )
    if slug == "demo":
        response.set_cookie(
            FORM_COOKIE,
            token,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="strict",
            max_age=3600,
        )
    return response


def _require_page(language: str, slug: str) -> None:
    if language not in LANGUAGES or slug not in PAGE_SLUGS:
        raise HTTPException(status_code=404, detail="Not found")


def _store_demo_request(request: Request, lead: ContactRequest) -> None:
    with request.app.state.session_factory() as db:
        record_lead(db, lead, source="website")


def create_router() -> APIRouter:
    router = APIRouter()
    limiter = LoginRateLimiter(DEMO_ATTEMPTS, DEMO_WINDOW_SECONDS)

    @router.get("/")
    def root(request: Request):
        response = RedirectResponse(f"/{preferred_language(request)}", status_code=302)
        response.headers["Vary"] = "Accept-Language"
        return response

    @router.get("/robots.txt", response_class=PlainTextResponse)
    def robots(request: Request):
        base = request.app.state.settings.public_base_url
        return (
            "User-agent: *\nDisallow: /app\nDisallow: /login\nDisallow: /api\n"
            f"Sitemap: {base}/sitemap.xml\n"
        )

    @router.get("/sitemap.xml")
    def sitemap(request: Request):
        base = request.app.state.settings.public_base_url
        entries = []
        for slug in PAGE_SLUGS:
            links = "".join(
                f'<xhtml:link rel="alternate" hreflang="{code}" '
                f'href="{escape(_url(base, code, slug))}"/>'
                for code in LANGUAGES
            )
            entries += [
                f"<url><loc>{escape(_url(base, code, slug))}</loc>{links}</url>"
                for code in LANGUAGES
            ]
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:xhtml="http://www.w3.org/1999/xhtml">'
            f"{''.join(entries)}</urlset>"
        )
        return Response(xml, media_type="application/xml")

    @router.get("/{language}")
    def home(request: Request, language: str):
        _require_page(language, "")
        return _render(request, language, "")

    @router.get("/{language}/{slug}")
    def page(request: Request, language: str, slug: str, sent: int = 0):
        _require_page(language, slug)
        return _render(request, language, slug, sent=bool(sent))

    @router.post("/{language}/demo")
    async def request_demo(request: Request, language: str):
        _require_page(language, "demo")
        form = dict(await request.form())
        token = form.get("csrf_token")
        cookie = request.cookies.get(FORM_COOKIE, "")
        if not isinstance(token, str) or not csrf_matches(cookie, token):
            return _render(request, language, "demo", 400, error="error")
        done = RedirectResponse(f"/{language}/demo?sent=1", status_code=303)
        if form.get("website"):  # honeypot: hidden from people, filled by bots
            return done
        if form.get("consent") != "on":
            return _render(request, language, "demo", 400, error="error")
        try:
            lead = ContactRequest.model_validate(form)
        except ValidationError:
            return _render(request, language, "demo", 400, error="error")
        if limiter.hit(client_key(request, "demo")):
            return _render(request, language, "demo", 429, error="limited")
        await run_in_threadpool(_store_demo_request, request, lead)
        return done

    return router
