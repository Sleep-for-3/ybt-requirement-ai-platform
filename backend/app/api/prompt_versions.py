from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import AuditLog, PromptTemplateVersion
from app.services.auth.dependencies import RealPrincipal
from app.services.auth.permission_service import PermissionService
from app.services.governance.audit import record_audit
from app.services.llm.mock import MockLLMService
from app.services.llm.prompt_runtime import PROMPT_LABELS, default_system_prompt

router = APIRouter(prefix="/prompt-versions", tags=["prompt-versions"])


class Draft(BaseModel):
    expected_active_id: int | None
    prompt_key: str = Field(min_length=1, max_length=100)
    system_prompt: str = Field(min_length=1, max_length=32000)
    change_note: str = Field(min_length=1, max_length=500)


class Simulation(BaseModel):
    input_text: str = Field(min_length=1, max_length=8000)


class Activation(BaseModel):
    expected_active_id: int | None


def platform_admin(principal: RealPrincipal, db: Session = Depends(get_db)):
    if not PermissionService(db, principal).is_platform_admin():
        raise HTTPException(403, "需要平台管理员权限")
    return principal


def _version(db, version_id):
    item = db.get(PromptTemplateVersion, version_id)
    if not item or item.skill_version_id is not None or item.prompt_key.startswith("ai_skill:"):
        raise HTTPException(404, "找不到可管理的提示词版本")
    return item


def _current(db, key, expected_active_id):
    # Read the sequence first. A concurrent append then conflicts on (key, version_no).
    latest = db.scalar(select(func.max(PromptTemplateVersion.version_no)).where(
        PromptTemplateVersion.prompt_key == key)) or 0
    active = db.scalar(select(PromptTemplateVersion).where(
        PromptTemplateVersion.prompt_key == key, PromptTemplateVersion.enabled.is_(True),
    ).order_by(PromptTemplateVersion.version_no.desc()))
    if (active.id if active else None) != expected_active_id:
        raise HTTPException(409, "当前生效版本已变化，请刷新并重新比对")
    return active, latest


def _append(db, principal, key, system, note, action, active, latest, source=None):
    template = source or active
    item = PromptTemplateVersion(
        prompt_key=key, version_no=max(1, latest) + 1, system_prompt=system,
        user_prompt_template=template.user_prompt_template if template else "目标：{target}\n证据：{evidence}",
        output_schema_json=dict(template.output_schema_json or {}) if template else {},
        enabled=action != "draft", change_note=note, created_by=principal.username,
    )
    if action == "publish" and active is None:
        # The runtime uses the built-in v1 until the first publication.
        if not db.scalar(select(PromptTemplateVersion.id).where(
            PromptTemplateVersion.prompt_key == key, PromptTemplateVersion.version_no == 1,
        )):
            db.add(PromptTemplateVersion(
                prompt_key=key, version_no=1, system_prompt=default_system_prompt(key),
                user_prompt_template=source.user_prompt_template, enabled=True,
                change_note="内置默认版本", created_by=principal.username,
            ))
    db.add(item)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "版本已更新，请刷新后重试") from exc
    record_audit(db, action=f"prompt_{action}", resource_type="prompt_version", resource_id=item.id,
                 actor_user_id=principal.user_id, before={"active_id": active.id if active else None},
                 after={"prompt_key": key, "version": item.version_no, "source_id": source.id if source else None})
    db.commit()
    return {"id": item.id, "version_no": item.version_no, "enabled": item.enabled}


@router.get("/defaults", dependencies=[Depends(platform_admin)])
def defaults():
    return [{"key": key, "label": label, "system_prompt": default_system_prompt(key)}
            for key, label in PROMPT_LABELS.items()]


@router.post("/drafts", status_code=201)
def save_draft(payload: Draft, principal=Depends(platform_admin), db: Session = Depends(get_db)):
    key = payload.prompt_key
    active, latest = _current(db, key, payload.expected_active_id)
    if key.startswith("ai_skill:") or (key not in PROMPT_LABELS and not active) or (active and active.skill_version_id):
        raise HTTPException(422, "请选择已有的普通提示词")
    if not payload.system_prompt.strip() or not payload.change_note.strip():
        raise HTTPException(422, "请填写系统提示词和变更说明")
    return _append(db, principal, key, payload.system_prompt, payload.change_note.strip(), "draft", active, latest)


@router.post("/{version_id}/simulate", dependencies=[Depends(platform_admin)])
async def simulate(version_id: int, payload: Simulation, db: Session = Depends(get_db)):
    item = _version(db, version_id)
    output = await MockLLMService().chat_json(item.system_prompt, payload.input_text)
    return {"provider": "mock", "version_no": item.version_no, "output": output}


@router.post("/{version_id}/{action}")
def activate(version_id: int, action: Literal["publish", "rollback"], payload: Activation,
             principal=Depends(platform_admin), db: Session = Depends(get_db)):
    source = _version(db, version_id)
    active, latest = _current(db, source.prompt_key, payload.expected_active_id)
    if action == "publish":
        draft = db.scalar(select(AuditLog).where(
            AuditLog.resource_type == "prompt_version", AuditLog.resource_id == str(source.id),
            AuditLog.action == "prompt_draft"))
        if source.enabled or not draft or draft.before_summary_json.get("active_id") != payload.expected_active_id:
            raise HTTPException(409, "仅可发布基于当前版本保存的草稿")
        note = f"发布草稿 v{source.version_no} · {source.change_note}"
    else:
        if not source.enabled or not active or source.id == active.id:
            raise HTTPException(409, "请选择已发布的历史版本")
        note = f"回滚至 v{source.version_no}"
    return _append(db, principal, source.prompt_key, source.system_prompt, note, action, active, latest, source)
