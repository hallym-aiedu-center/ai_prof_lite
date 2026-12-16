from __future__ import annotations

from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from core.lti.sessions import Identity

_TEMPLATE_DIR = Path(__file__).parent / "templates"
_templates = Jinja2Templates(directory=str(_TEMPLATE_DIR))


def studio_launch_response(request: Request, identity: Identity, session_token: str):
    ancestors = getattr(request.state, "lti_frame_ancestors", ())
    response = _templates.TemplateResponse(
        request=request,
        name="studio.html",
        context={
            "canvas_parent_origin": ancestors[0] if ancestors else "",
            "course_title": identity.context_title,
            "is_instructor": identity.instructor,
            "lti_mode": identity.mode,
            "context_id": identity.context_id if identity.instructor else None,
            "deployment_id": identity.deployment_id if identity.instructor else None,
            "resource_link_id": identity.resource_link_id
            if identity.instructor
            else None,
            "studio_session": session_token,
            "launch_quiz_id": identity.quiz_id,
            "module_quiz_unbound": bool(
                identity.mode == "quiz"
                and identity.resource_link_id
                and not identity.quiz_id
            ),
            "launch_video_id": identity.video_id,
            "module_video_unbound": bool(
                getattr(request.state, "module_video_unbound", False)
            ),
            "video_module": bool(
                identity.mode == "video" and identity.resource_link_id
            ),
        },
    )
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response
