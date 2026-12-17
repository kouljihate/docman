from datetime import datetime, timezone

from bson import ObjectId
from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required

from app.database import get_db
from app.models.template import (
    PAIR_LANGS,
    TemplateCreate,
    TemplateResponse,
    TemplateUpdate,
    normalize_i18n,
)
from app.services.audit_service import AuditService
from app.tenancy import (
    MAIN_ADMIN,
    LOCAL_ADMIN,
    LOCAL_EMPLOYEE,
    company_scope,
    current_company_id,
    current_user_id,
    is_main_admin,
    local_admin_required,
    local_staff_required,
    role_required,
    to_object_id,
)
from app.utils.localize import (
    LANGUAGES,
    current_lang,
    localize_service,
    localize_template,
)
from app.utils.template_render import render_template_html, validate_template_html

templates_bp = Blueprint("templates", __name__, url_prefix="/api/templates")

I18N_FIELDS = ("name_i18n", "description_i18n", "content_i18n")
BASE_FOR_I18N = {
    "name_i18n": "name",
    "description_i18n": "description",
    "content_i18n": "content",
}


def _service_id_for(db, raw, company_id):
    """Return ``(service_oid, error)`` for an optional template service link.

    The service must belong to the caller's company, so a template can never
    point at another company's service.
    """
    if raw in (None, ""):
        return None, None
    service_oid = to_object_id(raw)
    if service_oid is None:
        return None, "Service not found"
    service = db.services.find_one(company_scope({"_id": service_oid}))
    if not service:
        return None, "Service not found"
    return service_oid, None


def _payload(template):
    return TemplateResponse(**localize_template(template)).model_dump(by_alias=True)


@templates_bp.route("/", methods=["POST"])
@jwt_required()
@local_admin_required
def create_template():
    db = get_db()
    data = request.get_json(silent=True) or {}
    try:
        template_data = TemplateCreate(**data)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400

    service_oid, error = _service_id_for(db, template_data.service_id, current_company_id())
    if error:
        return jsonify({"error": error}), 404

    now = datetime.now(timezone.utc)
    template_dict = template_data.model_dump(exclude={"service_id"})
    template_dict["company_id"] = current_company_id()
    template_dict["service_id"] = service_oid
    template_dict["created_by"] = to_object_id(current_user_id())
    template_dict["created_at"] = now
    template_dict["updated_at"] = now

    result = db.templates.insert_one(template_dict)
    template_dict["_id"] = str(result.inserted_id)

    AuditService.log(
        action="create",
        entity_type="template",
        entity_id=str(result.inserted_id),
        performed_by=current_user_id(),
        description=f"Document template '{template_data.name}' created",
    )

    return jsonify(_payload(template_dict)), 201


@templates_bp.route("/", methods=["GET"])
@jwt_required()
@role_required(MAIN_ADMIN, LOCAL_ADMIN, LOCAL_EMPLOYEE)
def list_templates():
    db = get_db()
    query = company_scope()
    if is_main_admin():
        # The platform admin reads one company's templates at a time.
        company_id = to_object_id(request.args.get("company_id"))
        if company_id is None:
            return jsonify({"error": "company_id is required"}), 400
        query["company_id"] = company_id

    service_id = request.args.get("service_id")
    if service_id:
        query["service_id"] = to_object_id(service_id)
    language_pair = request.args.get("language_pair")
    if language_pair:
        query["language_pair"] = language_pair

    templates = list(db.templates.find(query).sort("name", 1))
    return jsonify([_payload(t) for t in templates]), 200


@templates_bp.route("/<template_id>", methods=["GET"])
@jwt_required()
@local_staff_required
def get_template(template_id):
    db = get_db()
    template = db.templates.find_one(company_scope({"_id": to_object_id(template_id)}))
    if not template:
        return jsonify({"error": "Template not found"}), 404
    return jsonify(_payload(template)), 200


@templates_bp.route("/<template_id>", methods=["PUT"])
@jwt_required()
@local_admin_required
def update_template(template_id):
    db = get_db()
    old = db.templates.find_one(company_scope({"_id": to_object_id(template_id)}))
    if not old:
        return jsonify({"error": "Template not found"}), 404

    data = request.get_json(silent=True) or {}
    try:
        update_data = TemplateUpdate(**data)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400

    update_dict = {
        k: v for k, v in update_data.model_dump(exclude_unset=True).items() if v is not None
    }
    if "service_id" in data:
        service_oid, error = _service_id_for(db, data.get("service_id"), old.get("company_id"))
        if error:
            return jsonify({"error": error}), 404
        update_dict["service_id"] = service_oid if data.get("service_id") else None

    pair = update_dict.get("language_pair") or old.get("language_pair", "ar-fr")
    # Validate the resulting dual-language maps against the (possibly new)
    # language pair. A pair change needs the matching translations.
    if pair not in PAIR_LANGS:
        return jsonify({"error": "language_pair must be ar-fr or ar-en"}), 400
    for i18n_field in I18N_FIELDS:
        raw = update_dict.get(i18n_field)
        if raw is None and "language_pair" in update_dict:
            raw = old.get(i18n_field)
        if raw is not None:
            try:
                update_dict[i18n_field] = normalize_i18n(raw, pair, i18n_field)
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
            # Arabic stays in the base field so fallbacks always work.
            update_dict[BASE_FOR_I18N[i18n_field]] = update_dict[i18n_field]["ar"]

    # Content is HTML rendered with Jinja2: reject broken template syntax.
    for content_field in ("content", "content_i18n"):
        value = update_dict.get(content_field)
        try:
            if isinstance(value, dict):
                for lang, text in value.items():
                    validate_template_html(text)
            elif value:
                validate_template_html(value)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    if not update_dict:
        return jsonify({"error": "No fields to update"}), 400

    update_dict["updated_at"] = datetime.now(timezone.utc)
    db.templates.update_one({"_id": old["_id"]}, {"$set": update_dict})

    AuditService.log(
        action="update",
        entity_type="template",
        entity_id=str(old["_id"]),
        performed_by=current_user_id(),
        description=f"Document template '{old.get('name')}' updated",
    )

    updated = db.templates.find_one({"_id": old["_id"]})
    return jsonify(_payload(updated)), 200


def _renderable(value):
    """Plain, JSON-like copy for the Jinja2 context; never expose passwords."""
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {
            key: _renderable(item)
            for key, item in value.items()
            if key != "password"
        }
    if isinstance(value, (list, tuple)):
        return [_renderable(item) for item in value]
    return value


@templates_bp.route("/<template_id>/render", methods=["POST"])
@jwt_required()
@local_staff_required
def render_template(template_id):
    """Render a template's HTML content with Jinja2.

    Body (all optional): ``lang`` (en/fr/ar), ``customer_id``, ``service_id``
    and ``values`` (extra variables for the Jinja2 context). The company,
    template, linked service and customer of the template's company are added
    to the context; ``today`` and ``now`` are always available.
    """
    db = get_db()
    template = db.templates.find_one(company_scope({"_id": to_object_id(template_id)}))
    if not template:
        return jsonify({"error": "Template not found"}), 404

    body = request.get_json(silent=True) or {}
    lang = str(body.get("lang") or current_lang()).strip().lower()
    if lang not in LANGUAGES:
        return jsonify({"error": "lang must be one of: en, fr, ar"}), 400

    company_id = template.get("company_id")
    localized = localize_template(template, lang)
    now = datetime.now(timezone.utc)
    context = {
        "company": _renderable(db.companies.find_one({"_id": company_id}) or {}),
        "template": _renderable(localized),
        "today": now.date().isoformat(),
        "now": now.isoformat(),
    }

    raw_service = body.get("service_id") or template.get("service_id")
    if raw_service:
        service = db.services.find_one(
            {"_id": to_object_id(raw_service), "company_id": company_id}
        )
        if not service:
            return jsonify({"error": "Service not found"}), 404
        context["service"] = _renderable(localize_service(service, lang))

    raw_customer = body.get("customer_id")
    if raw_customer:
        customer = db.users.find_one(
            {
                "_id": to_object_id(raw_customer),
                "company_id": company_id,
                "role": "customer",
            }
        )
        if not customer:
            return jsonify({"error": "Customer not found"}), 404
        context["customer"] = _renderable(customer)

    values = body.get("values")
    if values is not None:
        if not isinstance(values, dict):
            return jsonify({"error": "values must be an object"}), 400
        context.update(_renderable(values))

    try:
        html = render_template_html(localized.get("content"), context)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(
        {"template_id": str(template["_id"]), "language": lang, "html": html}
    ), 200


@templates_bp.route("/<template_id>", methods=["DELETE"])
@jwt_required()
@local_admin_required
def delete_template(template_id):
    db = get_db()
    template = db.templates.find_one(company_scope({"_id": to_object_id(template_id)}))
    if not template:
        return jsonify({"error": "Template not found"}), 404

    db.templates.delete_one({"_id": template["_id"]})

    AuditService.log(
        action="delete",
        entity_type="template",
        entity_id=str(template["_id"]),
        performed_by=current_user_id(),
        description=f"Document template '{template.get('name')}' deleted",
    )

    return jsonify({"message": "Template deleted"}), 200
