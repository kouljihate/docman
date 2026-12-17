"""Render HTML document templates with Jinja2.

Document templates store HTML in ``content`` / ``content_i18n``. Values such
as ``{{ customer.full_name }}`` or ``{{ company.company_name }}`` are filled
with Jinja2. A sandboxed environment blocks unsafe attributes and calls, and
autoescaping protects the HTML from injected markup.
"""
from jinja2 import ChainableUndefined, TemplateError
from jinja2.sandbox import SandboxedEnvironment

# ChainableUndefined lets ``{{ customer.full_name }}`` render as empty text when
# no customer was given, instead of failing on the attribute lookup.
_env = SandboxedEnvironment(autoescape=True, undefined=ChainableUndefined)


def validate_template_html(content):
    """Raise ValueError when ``content`` is not valid Jinja2 syntax."""
    if content in (None, ""):
        return
    try:
        _env.parse(str(content))
    except TemplateError as exc:
        raise ValueError(f"Invalid Jinja2 template: {exc}") from exc


def render_template_html(content, context=None):
    """Render HTML ``content`` with ``context``; raise ValueError on bad syntax."""
    validate_template_html(content)
    return _env.from_string(str(content or "")).render(**(context or {}))
