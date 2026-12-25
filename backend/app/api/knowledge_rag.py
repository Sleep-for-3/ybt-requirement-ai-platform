from datetime import datetime
from typing import Literal
from fastapi.responses import JSONResponse
from fastapi import APIRouter,Depends,File,Form,HTTPException,Response,UploadFile
from pydantic import BaseModel,Field
from sqlalchemy import func,select
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from app.core.database import get_db
from app.models import (AIUserFeedback,BackgroundJob,EmbeddingIndexVersion,EmbeddingRecord,KnowledgeDocument,KnowledgeDocumentVersion,KnowledgeUnit,ModelCallLog,Project,PromptTemplateVersion,RagEvaluationCase,RagEvaluationResult,RagEvaluationRun)
from app.core.settings import get_settings
from app.services.auth.dependencies import CurrentPrincipal, RealPrincipal
from app.services.retrieval.planned_search import PlannedSearchRequest, planned_search
from app.services.auth.permission_service import PermissionService
from app.services.rag import grounded_answer
from app.services.rag.citation_validator import CitationEvidenceChangedError
from app.services.requirement_pins import pinned_versions_for_revision
from app.services.knowledge_evidence import mode_knowledge_types
from app.services.rag.data_field_answer_service import data_field_answer, project_entity
from app.services.rag.document_preview_service import authorized_version, preview_document, original_content
from app.models import TargetField, ProductScenario, RetrievalLog
from app.services.retrieval import HybridRetriever
from app.services.storage import get_storage_service
from app.services.task_queue.domain_handlers import knowledge_embedding_reindex_handler,knowledge_ingestion_handler,knowledge_reindex_handler,rag_evaluation_handler
from app.services.task_queue.submission import submit_project_job
from app.services.task_queue.idempotency import semantic_idempotency_key
from app.services.task_queue.presentation import job_submission_response
from app.services.governance.audit import record_audit
from app.services.vector import get_vector_store
from app.services.vector.knowledge_record import build_knowledge_vector_record
from app.services.llm.providers import normalize_provider_type
from app.services.semantic_index.reindex import (
    CHUNK_STRATEGY_VERSION,
    FRAGMENT_STRATEGY_VERSION,
    INDEX_CONFIG_VERSION,
    build_corpus_snapshot,
    resolve_chunk_strategy,
    resolve_fragment_budget,
)
from app.services.semantic_index.versioning import (
    build_model_fingerprint,
    get_active_index_version,
)
from app.services.knowledge_ingestion.ingestion_service import (
    activate_knowledge_version,
    review_knowledge_version,
    submit_knowledge_version_for_review,
)

router=APIRouter(tags=["knowledge rag"])
KNOWLEDGE_TYPES={"regulatory_qa","regulatory_policy","field_explanation","historical_mapping","historical_traceability","east_mapping","business_research","technical_research","data_dictionary","code_mapping","manual_note","sql_evidence"}
KNOWLEDGE_SCOPES={"global","project","institution"}
CONFIDENTIALITY_LEVELS={"public","internal","confidential","restricted"}
SOURCE_CATEGORIES={"regulatory_formal","regulatory_qa","internal_policy","internal_interpretation","business_material","technical_evidence"}
def pending_ingestion_job_ids(db: Session, project_id: int) -> list[int]:
    """导入任务未完成时提交索引必定失败：语料在提交后变化，任务以语料哈希不符告终。

    真实事故：上传 3 条知识单元后立刻提交重新索引，任务直接失败并只留下
    "Knowledge corpus changed after submission; submit a fresh reindex task"。
    """
    return list(db.scalars(select(BackgroundJob.id).where(
        BackgroundJob.project_id == project_id,
        BackgroundJob.job_type == "knowledge_ingestion",
        BackgroundJob.status.in_(("queued", "running")),
    ).order_by(BackgroundJob.id.desc())).all())


def ingestion_in_progress_message(job_ids: list[int]) -> str:
    listed = "、".join(f"#{item}" for item in job_ids[:5])
    return (
        f"知识资料仍在导入中（任务 {listed}）：导入会改变语料，此时提交索引必定因语料变化失败。"
        "请等待导入完成后再提交重新索引。"
    )


class SearchRequest(BaseModel):query:str;target_field_id:int|None=None;scenario_id:int|None=None;knowledge_types:list[str]=Field(default_factory=list);top_k:int=Field(20,ge=1,le=50);retrieval_mode:str="hybrid";include_history:bool=False;historical_as_of:datetime|None=None
from app.services.rag.query_understanding import HistoryMessage, validate_history
from pydantic import field_validator


class AskRequest(SearchRequest):
    history: list[HistoryMessage] = Field(default_factory=list, max_length=12)

    @field_validator("history")
    @classmethod
    def valid_history(cls, value):
        return validate_history(value)
    answer_mode: Literal["regulatory", "data_field"] | None = None
    # C10: 可选地以“冻结需求版本”为判定基准，引用裁判据此钉扎制度版本。
    requirement_id: int | None = None
    requirement_content_version: int | None = None

class BindFeedback(BaseModel):
    feedback_type: str
    target_type: str
    target_id: int
    rating: str
    correct_source_system: str | None = None
    correct_table_name: str | None = None
    correct_field_name: str | None = None
    comment: str | None = None
    retrieval_log_id: int | None = Field(default=None, gt=0)
    model_call_log_id: int | None = None
    output_hash: str | None = None
    execution_kind: Literal["real_model","mock_model","deterministic","degraded"] | None = None
    execution_metadata_json: dict | None = None


class EvaluationCaseCreate(BaseModel):case_name:str;case_type:str="retrieval";query_text:str;target_field_id:int|None=None;scenario_id:int|None=None;expected_knowledge_unit_ids_json:list[int]=Field(default_factory=list);expected_source_system:str|None=None;expected_table_name:str|None=None;expected_field_name:str|None=None;expected_answer_keywords_json:list[str]=Field(default_factory=list);enabled:bool=True
class EvaluationRunCreate(BaseModel):run_name:str;model_profile_id:int|None=None;retrieval_config_json:dict=Field(default_factory=dict)
class FormalReindexRequest(BaseModel):
    force: bool = False
    # 分片策略必须显式选择；默认保持"一个知识单元一个向量"的历史行为。
    chunk_strategy: str = CHUNK_STRATEGY_VERSION
    fragment_max_tokens: int | None = None

@router.post("/projects/{project_id}/knowledge/documents/upload")
async def upload(project_id:int,response:Response,principal:CurrentPrincipal,file:UploadFile=File(...),knowledge_type:str=Form(...),knowledge_scope:str=Form("project"),institution_name:str|None=Form(None),confidentiality_level:str=Form("internal"),change_note:str|None=Form(None),document_id:int|None=Form(None),logical_code:str|None=Form(None),source_category:str|None=Form(None),regulatory_document_no:str|None=Form(None),regulatory_version:str|None=Form(None),internal_revision:str|None=Form(None),publisher:str|None=Form(None),published_at:str|None=Form(None),effective_at:str|None=Form(None),expires_at:str|None=Form(None),applicable_institutions:str|None=Form(None),applicable_fields:str|None=Form(None),applicable_scenarios:str|None=Form(None),db:Session=Depends(get_db)):
    if knowledge_type not in KNOWLEDGE_TYPES:raise HTTPException(400,"知识类型不合法")
    if knowledge_scope not in KNOWLEDGE_SCOPES:raise HTTPException(400,"知识范围取值不合法")
    if confidentiality_level not in CONFIDENTIALITY_LEVELS:raise HTTPException(400,"密级取值不合法")
    if source_category is not None and source_category not in SOURCE_CATEGORIES:raise HTTPException(400,"来源分类取值不合法")
    if knowledge_scope=="institution" and not institution_name:raise HTTPException(400,"机构范围必须填写 institution_name")
    project=PermissionService(db,principal).require_project_permission(project_id,"knowledge.manage")
    content=await file.read();file_name=file.filename or "knowledge.txt"
    saved=get_storage_service().save(content,file_name=file_name,project_id=project_id)
    governed=source_category is not None or document_id is not None or logical_code is not None
    job=submit_project_job(db,project,principal,job_type="knowledge_ingestion",payload={"storage_key":saved.storage_key,"file_name":file_name,"knowledge_type":knowledge_type,"knowledge_scope":knowledge_scope,"institution_name":institution_name,"confidentiality_level":confidentiality_level,"change_note":change_note,"document_id":document_id,"logical_code":logical_code,"source_category":source_category,"regulatory_document_no":regulatory_document_no,"regulatory_version":regulatory_version,"internal_revision":internal_revision,"publisher":publisher,"published_at":published_at,"effective_at":effective_at,"expires_at":expires_at,"applicable_project_ids":[project_id] if governed else [],"applicable_institution_names":_csv(applicable_institutions),"applicable_field_codes":_csv(applicable_fields),"applicable_scenario_ids":[int(item) for item in _csv(applicable_scenarios) if item.isdigit()]},handler=knowledge_ingestion_handler)
    document_id=(job.result_summary_json or {}).get("document_id")
    if not document_id:
        response.status_code=202
    return _document(db.get(KnowledgeDocument,int(document_id))) if document_id else _job(job)
@router.get("/projects/{project_id}/knowledge/documents")
def documents(project_id:int,db:Session=Depends(get_db)):return [_document(item) for item in db.scalars(select(KnowledgeDocument).where(KnowledgeDocument.project_id==project_id).order_by(KnowledgeDocument.id.desc())).all()]
@router.get("/knowledge/documents/{document_id}")
def document(document_id:int,project_id:int,db:Session=Depends(get_db)):
    item=_visible_document_or_404(db,document_id,project_id)
    return _document(item)
@router.get("/knowledge/documents/{document_id}/versions")
def versions(document_id:int,project_id:int,db:Session=Depends(get_db)):_visible_document_or_404(db,document_id,project_id);return [_safe_version(item) for item in db.scalars(select(KnowledgeDocumentVersion).where(KnowledgeDocumentVersion.document_id==document_id).order_by(KnowledgeDocumentVersion.version_no.desc())).all()]
@router.get("/knowledge/documents/{document_id}/versions/compare")
def compare_document_versions(document_id:int,project_id:int,base_version_id:int,target_version_id:int,
                              principal:CurrentPrincipal,db:Session=Depends(get_db)):
    """固定两个版本做制度对比：逐条给出差异与双侧出处（只读）。"""
    from app.services.knowledge_versions import compare_versions
    try:
        return compare_versions(db,principal,project_id,document_id,base_version_id,target_version_id)
    except ValueError as exc:
        code=str(exc)
        raise HTTPException(404,"文档或版本不存在" if code in {"document_not_found","version_not_found"} else code) from exc
@router.post("/knowledge/document-versions/{version_id}/review")
def review_document_version(version_id:int,project_id:int,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    PermissionService(db,principal).require_project_permission(project_id,"knowledge.manage")
    version=db.get(KnowledgeDocumentVersion,version_id)
    if not version or version.project_id!=project_id:raise HTTPException(404,"资源不存在")
    try:return _safe_version(review_knowledge_version(db,version_id,principal.username))
    except ValueError as exc:raise HTTPException(409,str(exc)) from exc

@router.post("/knowledge/document-versions/{version_id}/submit-review")
def submit_document_version_for_review(version_id:int,project_id:int,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    PermissionService(db,principal).require_project_permission(project_id,"knowledge.manage")
    version=db.get(KnowledgeDocumentVersion,version_id)
    if not version or version.project_id!=project_id:raise HTTPException(404,"资源不存在")
    try:return _safe_version(submit_knowledge_version_for_review(db,version_id))
    except ValueError as exc:raise HTTPException(409,str(exc)) from exc

@router.post("/knowledge/document-versions/{version_id}/activate")
def activate_document_version(version_id:int,project_id:int,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    PermissionService(db,principal).require_project_permission(project_id,"knowledge.manage")
    version=db.get(KnowledgeDocumentVersion,version_id)
    if not version or version.project_id!=project_id:raise HTTPException(404,"资源不存在")
    try:return _safe_version(activate_knowledge_version(db,version_id))
    except ValueError as exc:raise HTTPException(409,str(exc)) from exc
@router.post("/knowledge/documents/{document_id}/reindex")
def reindex(document_id:int,project_id:int,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    document=_visible_document_or_404(db,document_id,project_id,require_owner=True)
    project=PermissionService(db,principal).require_project_permission(project_id,"knowledge.manage")
    if get_settings().vector_store_provider=="milvus":raise HTTPException(409,"正式 Milvus 模式请在知识文档页执行项目级语义索引重建，以保证版本原子切换")
    job=submit_project_job(db,project,principal,job_type="knowledge_reindex",payload={"document_id":document.id},handler=lambda session,item:knowledge_reindex_handler(session,item,vector_store=get_vector_store()))
    return _document(db.get(KnowledgeDocument,document.id)) if job.status=="completed" else _job(job)


@router.get("/projects/{project_id}/semantic-index/status")
def semantic_index_status(project_id:int,db:Session=Depends(get_db)):
    project=db.get(Project,project_id)
    if project is None:raise HTTPException(404,"项目不存在")
    settings=get_settings();snapshot=build_corpus_snapshot(db,project_id);active=get_active_index_version(db,project_id)
    latest=db.scalar(select(EmbeddingIndexVersion).where(EmbeddingIndexVersion.project_id==project_id).order_by(EmbeddingIndexVersion.id.desc()))
    latest_evaluation=db.scalar(select(RagEvaluationRun).where(RagEvaluationRun.project_id==project_id,RagEvaluationRun.status=="completed").order_by(RagEvaluationRun.finished_at.desc(),RagEvaluationRun.id.desc()))
    milvus_health={"healthy":False,"status":"not_configured"}
    if settings.vector_store_provider=="milvus":
        try:
            store=get_vector_store(active.collection_name if active else "ybt_semantic_health",active.vector_dimension if active else settings.embedding_dimension or None)
            milvus_health=store.health_check()
        except Exception as exc:
            milvus_health={"healthy":False,"status":"unavailable","error_type":type(exc).__name__}
    return {
        "mode":"formal" if settings.vector_store_provider=="milvus" and normalize_provider_type(settings.embedding_provider)!="mock" else "mock",
        "formal_ready":settings.vector_store_provider=="milvus" and normalize_provider_type(settings.embedding_provider)!="mock" and settings.embedding_dimension>0,
        "embedding_provider":normalize_provider_type(settings.embedding_provider),
        "embedding_model":settings.embedding_model or None,
        "vector_dimension":active.vector_dimension if active else settings.embedding_dimension or None,
        "vector_store":settings.vector_store_provider,
        "milvus_health":milvus_health,
        "active_index":_row(active) if active else None,
        "active_index_current":bool(active and active.corpus_hash==snapshot.corpus_hash),
        "latest_index":_row(latest) if latest else None,
        "document_count":snapshot.document_count,
        "chunk_count":snapshot.chunk_count,
        "corpus_hash":snapshot.corpus_hash,
        "last_indexed_at":active.activated_at if active else None,
        "last_evaluated_at":latest_evaluation.finished_at if latest_evaluation else None,
    }


@router.get("/projects/{project_id}/semantic-index/versions")
def semantic_index_versions(project_id:int,db:Session=Depends(get_db)):
    if db.get(Project,project_id) is None:raise HTTPException(404,"项目不存在")
    return [_row(item) for item in db.scalars(select(EmbeddingIndexVersion).where(EmbeddingIndexVersion.project_id==project_id).order_by(EmbeddingIndexVersion.id.desc())).all()]


@router.post("/projects/{project_id}/semantic-index/reindex")
def formal_reindex(project_id:int,payload:FormalReindexRequest,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    project=PermissionService(db,principal).require_project_permission(project_id,"knowledge.manage")
    settings=get_settings();provider=normalize_provider_type(settings.embedding_provider)
    if provider=="mock":raise HTTPException(409,"正式重新索引需要配置独立的真实 Embedding Provider，不能使用 Mock")
    if settings.vector_store_provider!="milvus":raise HTTPException(409,"正式重新索引需要 VECTOR_STORE_PROVIDER=milvus")
    if not settings.embedding_model.strip() or not settings.embedding_base_url.strip() or settings.embedding_dimension<=0:
        raise HTTPException(409,"Embedding 配置不完整，请设置独立模型、服务地址和 EMBEDDING_DIMENSION")
    snapshot=build_corpus_snapshot(db,project_id)
    pending_ingestions=pending_ingestion_job_ids(db,project_id)
    if pending_ingestions:
        raise HTTPException(409,ingestion_in_progress_message(pending_ingestions))
    try:
        strategy=resolve_chunk_strategy(payload.chunk_strategy)
        fragment_budget=resolve_fragment_budget(payload.fragment_max_tokens)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
    fingerprint=build_model_fingerprint(provider=provider,base_url=settings.embedding_base_url,model_name=settings.embedding_model,dimension=settings.embedding_dimension)
    active=get_active_index_version(db,project_id)
    active_strategy=(active.config_json or {}).get("chunk_strategy_version",CHUNK_STRATEGY_VERSION) if active else None
    if not payload.force and active and active_strategy==strategy and active.model_fingerprint==fingerprint and active.corpus_hash==snapshot.corpus_hash:
        return {
            "already_active":True,
            "deduplicated":True,
            "message":"当前知识库已经使用相同模型和相同语料完成索引。",
            "index_version":_row(active),
            "evaluation_url":f"/projects/{project_id}/evaluations",
        }
    latest_id=db.scalar(select(func.max(EmbeddingIndexVersion.id)).where(EmbeddingIndexVersion.project_id==project_id)) or 0
    job_payload={
        "provider":provider,
        "model_name":settings.embedding_model,
        "model_fingerprint":fingerprint,
        "vector_dimension":settings.embedding_dimension,
        "corpus_hash":snapshot.corpus_hash,
        "document_count":snapshot.document_count,
        "chunk_count":snapshot.chunk_count,
        "batch_size":settings.embedding_batch_size,
        "chunk_strategy_version":strategy,
        "index_config_version":INDEX_CONFIG_VERSION,
        "force":payload.force,
        "generation":latest_id,
    }
    if strategy==FRAGMENT_STRATEGY_VERSION and payload.fragment_max_tokens is not None:
        job_payload["fragment_max_tokens"]=fragment_budget
    idempotency_key=semantic_idempotency_key(job_type="knowledge_embedding_reindex",payload={
        "institution_id":project.institution_id,
        "project_id":project.id,
        "operation_type":"knowledge_embedding_reindex",
        "embedding_model_fingerprint":fingerprint,
        "corpus_hash":snapshot.corpus_hash,
        "chunk_strategy_version":strategy,
        "fragment_max_tokens":payload.fragment_max_tokens if strategy==FRAGMENT_STRATEGY_VERSION else None,
        "index_config_version":INDEX_CONFIG_VERSION,
        "generation":latest_id if payload.force else 0,
    })
    job=submit_project_job(db,project,principal,job_type="knowledge_embedding_reindex",payload=job_payload,handler=knowledge_embedding_reindex_handler,idempotency_key=idempotency_key)
    return {"already_active":False,**job_submission_response(job)}
@router.delete("/knowledge/documents/{document_id}")
def delete_document(document_id:int,project_id:int,db:Session=Depends(get_db)):
    document=_visible_document_or_404(db,document_id,project_id,require_owner=True)
    units=list(db.scalars(select(KnowledgeUnit).where(KnowledgeUnit.document_id==document_id,KnowledgeUnit.enabled.is_(True))).all());document.document_status="archived"
    for unit in units:unit.enabled=False
    if get_settings().vector_store_provider!="milvus":get_vector_store().delete(ids=[f"knowledge-unit-{unit.id}" for unit in units])
    db.commit();return {"status":"archived","semantic_index_status":"pending_reindex" if get_settings().vector_store_provider=="milvus" else "updated"}
@router.get("/projects/{project_id}/knowledge/units")
def units(project_id:int,document_id:int|None=None,include_disabled:bool=False,db:Session=Depends(get_db)):
    q=select(KnowledgeUnit).where(KnowledgeUnit.project_id==project_id)
    if document_id:q=q.where(KnowledgeUnit.document_id==document_id)
    if not include_disabled:q=q.where(KnowledgeUnit.enabled.is_(True))
    return [_unit(item) for item in db.scalars(q.order_by(KnowledgeUnit.id.desc()).limit(500)).all()]
@router.get("/knowledge/units/{unit_id}")
def unit(unit_id:int,project_id:int,db:Session=Depends(get_db)):
    item=db.get(KnowledgeUnit,unit_id)
    if not item or not _scope_visible(db,item.knowledge_scope,item.project_id,item.institution_name,project_id):raise HTTPException(404,"知识单元不存在")
    return _unit(item)
@router.post("/projects/{project_id}/knowledge/planned-search")
def search_with_plan(project_id: int, payload: PlannedSearchRequest, principal: RealPrincipal, db: Session = Depends(get_db)):
    result = planned_search(db, principal, project_id, payload)
    record_audit(db, action="knowledge_planned_search", resource_type="retrieval_log",
        resource_id=result["retrieval_log_id"], actor_user_id=principal.user_id, project_id=project_id,
        after={"round_count": len(result["rounds"]), "result_count": len(result["items"]), "execution_kind": "deterministic"})
    db.commit()
    return result

@router.post("/projects/{project_id}/knowledge/hybrid-search")
def hybrid_search(project_id:int,payload:SearchRequest,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    try:
        log,items=HybridRetriever(db).search(project_id,payload.query,payload.target_field_id,payload.scenario_id,payload.knowledge_types,payload.top_k,created_by=principal.username,retrieval_mode=payload.retrieval_mode,include_history=payload.include_history,historical_as_of=payload.historical_as_of)
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc
    project=db.get(Project,project_id);record_audit(db,action="knowledge_search",resource_type="retrieval_log",resource_id=log.id,actor_user_id=principal.user_id,institution_id=project.institution_id if project else None,project_id=project_id,after={"result_count":len(items),"retrieval_mode":payload.retrieval_mode});db.commit();return {"retrieval_log_id":log.id,"retrieval_mode":payload.retrieval_mode,"items":items}
@router.post("/projects/{project_id}/knowledge/ask")
async def ask(project_id:int,payload:AskRequest,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    project=PermissionService(db,principal).require_project_permission(project_id,"knowledge.search")
    project_entity(db,TargetField,payload.target_field_id,project_id)
    project_entity(db,ProductScenario,payload.scenario_id,project_id)
    if not payload.query.strip():raise HTTPException(400,"问题内容不能为空")
    if payload.retrieval_mode not in {"keyword_only","vector_only","hybrid"}:
        raise HTTPException(400,"检索模式取值不合法")
    if (payload.requirement_id is None) != (payload.requirement_content_version is None):
        raise HTTPException(400,"按冻结需求判定时需要同时提供 requirement_id 与 requirement_content_version")
    pinned_versions={}
    if payload.requirement_id is not None:
        # C10: 只接受本项目、且哈希校验通过的冻结版本；版本钉扎为空时保守拒绝，
        # 不允许把“按当前最新制度判定”冒充“按历史冻结版本判定”。
        pinned_versions=pinned_versions_for_revision(db,project_id,payload.requirement_id,payload.requirement_content_version)
        if not pinned_versions:
            raise HTTPException(422,"该需求版本未固定任何制度版本，无法按冻结版本判定引用；请先固定知识资料版本或取消版本钉扎")
    filters=dict(target_field_id=payload.target_field_id,scenario_id=payload.scenario_id,
                 knowledge_types=mode_knowledge_types(payload.answer_mode,payload.knowledge_types) if payload.answer_mode else payload.knowledge_types,
                 top_k=payload.top_k,retrieval_mode=payload.retrieval_mode,
                 include_history=payload.include_history,historical_as_of=payload.historical_as_of)
    if payload.answer_mode != "data_field":
        filters["principal"] = principal
    if pinned_versions:
        filters["pinned_versions"]=pinned_versions
    if payload.history:
        if payload.answer_mode == "data_field":
            raise HTTPException(400, "数据字段模式暂不支持历史对话")
        filters["history"] = payload.history
    try:
        service=data_field_answer if payload.answer_mode=="data_field" else grounded_answer
        result=await service(db,project_id,payload.query,**filters)
    except CitationEvidenceChangedError as exc:
        raise HTTPException(409,"回答期间引用资料状态发生变化，本次回答未返回。请重新提问。") from exc
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc
    result["answer_mode"]=payload.answer_mode
    result.setdefault("sections",None)
    if payload.requirement_id is not None:
        # 回显钉扎明细（制度标题 → 版本），使“按哪个版本判定”可追溯；这些标题本来就取自
        # 该需求快照的证据条目，不引入新的数据外发面。
        result["version_pin"]={"requirement_id":payload.requirement_id,
                               "content_version":payload.requirement_content_version,
                               "source":"frozen_revision","pinned_count":len(pinned_versions),
                               "pinned_versions":dict(sorted(pinned_versions.items()))}
    citations=result.get("citations") or []
    needs_confirmation=not citations and "待确认" in str(result.get("answer") or "") and bool(result.get("open_questions"))
    result.setdefault("answer_status","needs_confirmation" if needs_confirmation else "grounded")
    result.setdefault("decision","answer" if result["answer_status"]=="grounded" else "review")
    result.setdefault("reason_codes",[])
    result.setdefault("missing_facts",[])
    # B1: Q&A endpoints are strictly read-only advisory and never authorize execution.
    result["action_executable"]=False
    result.setdefault("evidence_verified",False)
    common={"actor_user_id":principal.user_id,"institution_id":project.institution_id,"project_id":project_id,
            "after":{"citation_count":len(citations),"retrieval_mode":payload.retrieval_mode,
                     "answer_status":result["answer_status"],"decision":result["decision"],
                     "action_executable":False,"answer_mode":payload.answer_mode,
                     "version_pinned_count":len(pinned_versions)}}
    record_audit(db,action="knowledge_ask",resource_type="rag_answer",resource_id=result.get("retrieval_log_id"),**common)
    record_audit(db,action="model_call",resource_type="rag_answer",resource_id=result.get("retrieval_log_id"),**common)
    db.commit()
    return result

@router.get("/knowledge/documents/{document_id}/preview")
def preview(document_id:int,project_id:int,principal:CurrentPrincipal,version_id:int|None=None,db:Session=Depends(get_db)):
    doc,version=authorized_version(db,principal,project_id,document_id,version_id)
    return JSONResponse(preview_document(db,doc,version),
                        headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})

@router.get("/knowledge/documents/{document_id}/content")
def content(document_id:int,project_id:int,principal:CurrentPrincipal,version_id:int|None=None,db:Session=Depends(get_db)):
    _,version=authorized_version(db,principal,project_id,document_id,version_id)
    return original_content(version)

@router.post("/projects/{project_id}/evaluations/cases")
def create_case(project_id:int,payload:EvaluationCaseCreate,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    project=PermissionService(db,principal).require_project_permission(project_id,"knowledge.manage")
    item=RagEvaluationCase(project_id=project_id,institution_id=project.institution_id,created_by=principal.username,**payload.model_dump());db.add(item);db.commit();db.refresh(item);return _row(item)
@router.get("/projects/{project_id}/evaluations/cases")
def cases(project_id:int,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    PermissionService(db,principal).require_project_permission(project_id,"project.view")
    return [_row(item) for item in db.scalars(select(RagEvaluationCase).where(RagEvaluationCase.project_id==project_id)).all()]

@router.get("/projects/{project_id}/evaluations/runs")
def evaluation_history(project_id: int, principal: CurrentPrincipal, db: Session = Depends(get_db)):
    PermissionService(db, principal).require_project_permission(project_id, "project.view")
    runs = select(
        RagEvaluationRun.id, RagEvaluationRun.run_name, RagEvaluationRun.status,
        RagEvaluationRun.created_at, RagEvaluationRun.created_by,
    ).where(RagEvaluationRun.project_id == project_id).order_by(RagEvaluationRun.id.desc()).limit(50)
    return db.execute(runs).mappings().all()


@router.post("/projects/{project_id}/evaluations/runs")
async def create_run(project_id:int,payload:EvaluationRunCreate,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    project=PermissionService(db,principal).require_project_permission(project_id,"knowledge.manage")
    run=RagEvaluationRun(project_id=project_id,institution_id=project.institution_id,status="pending",created_by=principal.username,**payload.model_dump());db.add(run);db.commit();db.refresh(run)
    submit_project_job(db,project,principal,job_type="rag_evaluation",payload={"evaluation_run_id":run.id},handler=rag_evaluation_handler)
    db.refresh(run);return _row(run)
@router.get("/evaluation-runs/{run_id}")
def evaluation_run(run_id:int,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    item=db.get(RagEvaluationRun,run_id)
    if not item:raise HTTPException(404,"评测任务不存在")
    PermissionService(db,principal).require_project_permission(item.project_id,"project.view")
    return _row(item)
@router.get("/evaluation-runs/{run_id}/results")
def evaluation_results(run_id:int,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    run=db.get(RagEvaluationRun,run_id)
    if not run:raise HTTPException(404,"评测任务不存在")
    PermissionService(db,principal).require_project_permission(run.project_id,"project.view")
    return [_row(item) for item in db.scalars(select(RagEvaluationResult).where(RagEvaluationResult.evaluation_run_id==run_id)).all()]
@router.get("/projects/{project_id}/feedback")
def feedback_list(project_id:int,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    PermissionService(db,principal).require_project_permission(project_id,"project.view")
    items=db.scalars(select(AIUserFeedback).where(AIUserFeedback.project_id==project_id).order_by(AIUserFeedback.id.desc()).limit(500)).all()
    return [_row(item) for item in items]
def _feedback_search(db: Session, project_id: int, log_id: int, unit_id: int, username: str) -> RetrievalLog:
    log = db.get(RetrievalLog, log_id)
    if not log or log.project_id != project_id or log.created_by != username:
        raise HTTPException(404, "检索记录不存在")
    if unit_id not in log.result_ids_json:
        raise HTTPException(400, "该知识条目不在本次检索结果中")
    return log


@router.post("/projects/{project_id}/feedback")
def feedback(project_id:int,payload:BindFeedback,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    project=PermissionService(db,principal).require_project_permission(project_id,"knowledge.manage")
    values=payload.model_dump()
    model_call_log_id=values.pop("model_call_log_id")
    retrieval_log_id = values.pop("retrieval_log_id")
    requested_execution_kind=values.pop("execution_kind",None)
    values.pop("output_hash",None)
    values.pop("execution_metadata_json",None)
    if retrieval_log_id is not None:
        if (model_call_log_id is not None or payload.feedback_type != "retrieval"
                or payload.target_type != "knowledge_unit"
                or payload.rating not in {"correct", "partially_correct", "incorrect"}):
            raise HTTPException(400, "检索反馈的对象或评价不合法")
        log = _feedback_search(db, project_id, retrieval_log_id, payload.target_id, principal.username)
        values["execution_metadata_json"] = {"feedback_retrieval_log_id": log.id}
    elif model_call_log_id is not None:
        run=db.get(ModelCallLog,model_call_log_id)
        if not run or run.project_id!=project_id:raise HTTPException(404,"模型调用记录不存在")
        values["output_hash"]=run.output_hash
        values["execution_kind"]=run.execution_kind
        values["execution_metadata_json"]=run.execution_metadata_json or {}
    elif requested_execution_kind=="deterministic":
        values["output_hash"]=None
        values["execution_kind"]="deterministic"
        values["execution_metadata_json"]={"execution_kind":"deterministic","provider":"none"}
    else:
        values["output_hash"]=None
        values["execution_kind"]=None
        values["execution_metadata_json"]=None
    item=AIUserFeedback(project_id=project_id,institution_id=project.institution_id,created_by=principal.username,model_call_log_id=model_call_log_id,**values);db.add(item);db.commit();db.refresh(item);return _row(item)
@router.post("/projects/{project_id}/feedback/{feedback_id}/evaluation-case")
def feedback_to_evaluation_case(project_id:int,feedback_id:int,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    project=PermissionService(db,principal).require_project_permission(project_id,"knowledge.manage")
    feedback_item=db.get(AIUserFeedback,feedback_id)
    if not feedback_item or feedback_item.project_id!=project_id:
        raise HTTPException(404,"反馈不存在")
    lookup = select(RagEvaluationCase).where(
        RagEvaluationCase.project_id == project_id, RagEvaluationCase.source_feedback_id == feedback_id,
    )
    existing = db.scalar(lookup)
    if existing:
        return _row(existing)
    correct_values=[
        value for value in (
            feedback_item.correct_source_system,
            feedback_item.correct_table_name,
            feedback_item.correct_field_name,
        )
        if value
    ]
    assertions=[]
    if feedback_item.execution_kind:
        assertions.append({"assertion_type":"execution_kind_matches","expected":feedback_item.execution_kind})
    if feedback_item.output_hash:
        assertions.append({"assertion_type":"output_hash_matches","expected":feedback_item.output_hash})
    model_log=db.get(ModelCallLog,feedback_item.model_call_log_id) if feedback_item.model_call_log_id else None
    if model_log:
        assertions.append({"assertion_type":"skill_key_matches","expected":model_log.skill_key or model_log.prompt_key})
        assertions.append({"assertion_type":"prompt_version_matches","expected":model_log.prompt_version})
        if model_log.context_hash:
            assertions.append({"assertion_type":"context_hash_matches","expected":model_log.context_hash})
        if model_log.context_complete is not None:
            assertions.append({"assertion_type":"context_complete_is","expected":bool(model_log.context_complete)})
    if correct_values:
        assertions.append({"assertion_type":"required_terms","expected":correct_values})
    execution_metadata=feedback_item.execution_metadata_json or {}
    log_id = execution_metadata.get("feedback_retrieval_log_id")
    search = None
    retrieval_context = {}
    if log_id and not model_log:
        search = _feedback_search(db, project_id, log_id, feedback_item.target_id, feedback_item.created_by)
        retrieval_context["knowledge_types"] = search.filters_json.get("knowledge_types") or []
        if feedback_item.rating == "incorrect":
            retrieval_context["rejected_unit_id"] = feedback_item.target_id
    item=RagEvaluationCase(
        project_id=project_id,
        institution_id=project.institution_id,
        case_name=f"反馈回归 #{feedback_item.id} {feedback_item.target_type}",
        case_type="feedback_regression",
        query_text=search.query_text if search else (
            feedback_item.comment or f"回归 {feedback_item.target_type}:{feedback_item.target_id}").strip(),
        target_field_id=search.target_field_id if search else None,
        scenario_id=search.scenario_id if search else None,
        expected_knowledge_unit_ids_json=(
            [feedback_item.target_id] if search and feedback_item.rating == "correct" else []),
        expected_source_system=feedback_item.correct_source_system,
        expected_table_name=feedback_item.correct_table_name,
        expected_field_name=feedback_item.correct_field_name,
        expected_answer_keywords_json=correct_values,
        source_feedback_id=feedback_item.id,
        model_call_log_id=feedback_item.model_call_log_id,
        target_type=feedback_item.target_type,
        target_id=feedback_item.target_id,
        execution_kind=feedback_item.execution_kind,
        output_hash=feedback_item.output_hash,
        input_context_json={
            **retrieval_context,
            "context_hash":execution_metadata.get("context_hash"),
            "context_budget":execution_metadata.get("context_budget"),
            "context_complete":execution_metadata.get("context_complete"),
            "citations":execution_metadata.get("citations") or [],
        },
        expected_output_json={
            "rating":feedback_item.rating,
            "correct_source_system":feedback_item.correct_source_system,
            "correct_table_name":feedback_item.correct_table_name,
            "correct_field_name":feedback_item.correct_field_name,
            "comment":feedback_item.comment,
        },
        assertions_json=assertions,
        enabled=True,
        created_by=principal.username,
    )
    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(lookup)
        if existing is None:
            raise
        return _row(existing)
    db.refresh(item)
    return _row(item)


@router.get("/prompt-versions")
def prompt_versions(principal:CurrentPrincipal,db:Session=Depends(get_db)):
    if not PermissionService(db,principal).is_platform_admin():raise HTTPException(403,"需要平台管理员操作")
    return [_prompt_version(item) for item in db.scalars(select(PromptTemplateVersion).order_by(PromptTemplateVersion.prompt_key,PromptTemplateVersion.version_no.desc())).all()]

def _csv(value):return [item.strip() for item in (value or "").replace("，",",").split(",") if item.strip()]
def _row(item):return {key:value for key,value in item.__dict__.items() if not key.startswith("_")}
def _prompt_version(item):
    if item.skill_version_id is not None:
        return {**_row(item), "runtime_binding": {"editable": False, "activation": "explicit_skill_scope_binding",
            "system_prompt": "skill_configuration_snapshot", "user_prompt_template": "rendered_by_skill_runtime",
            "note": "已发布 Skill 的不可变兼容快照；实际生效范围由 Skill 绑定决定。"}}
    return {
        **_row(item),
        "runtime_binding": {
            "editable": False,
            "activation": "latest_enabled_by_prompt_key",
            "system_prompt": "effective",
            "user_prompt_template": "read_only_not_rendered",
            "note": "版本记录只读。保存新草稿后可模拟试跑，发布和回滚均生成新版本。",
        },
    }
def _document(item):return {key:value for key,value in _row(item).items() if key not in {"storage_path","error_message"}}
def _safe_version(item):return {key:value for key,value in _row(item).items() if key not in {"storage_path","error_message"}}
def _unit(item):return _row(item)
def _job(job):return job_submission_response(job)

def _visible_document_or_404(db,document_id,project_id,require_owner=False):
    item=db.get(KnowledgeDocument,document_id)
    if not item or (require_owner and item.project_id!=project_id) or not _scope_visible(db,item.knowledge_scope,item.project_id,item.institution_name,project_id):raise HTTPException(404,"知识文档不存在")
    return item

def _scope_visible(db,scope,owner_project_id,institution_name,request_project_id):
    project=db.get(Project,request_project_id)
    if project is None:return False
    return scope=="global" or (scope in {"project","institution"} and owner_project_id==request_project_id)


@router.get("/projects/{project_id}/knowledge/evidence/{source_type}/{entity_id}")
def evidence_detail(project_id:int,source_type:str,entity_id:int,principal:CurrentPrincipal,db:Session=Depends(get_db)):
    """Read a citation's real entity with an explicit safe display-field allowlist."""
    from app.models import CatalogColumn, SourceField, LineageEdge, ScenarioTechnicalLineage, SourceToMartMapping, MartToYbtMapping
    definitions={
        "catalog_column":(CatalogColumn,"catalog.search","id project_id catalog_table_id schema_name table_name column_name column_comment data_type"),
        "source_field":(SourceField,"project.view","id project_id source_table_id field_code field_name field_comment physical_column_name"),
        "lineage_edge":(LineageEdge,"lineage.view","id project_id source_node_id target_node_id edge_type transformation_expression join_condition filter_condition code_mapping_rule enabled"),
        "scenario_technical":(ScenarioTechnicalLineage,"project.view","id project_id target_field_id scenario_id source_system_name source_database_name source_schema_name source_table_english_name source_field_english_name processing_logic tech_confirm_status"),
        "source_to_mart":(SourceToMartMapping,"project.view","id project_id mart_field_id mapping_status source_system_summary source_tables_summary source_fields_summary business_rule join_condition filter_condition code_mapping_rule"),
        "mart_to_ybt":(MartToYbtMapping,"project.view","id project_id target_field_id mart_field_id mapping_status mart_table_summary mart_field_summary business_rule join_condition filter_condition code_mapping_rule"),
    }
    if source_type not in definitions:raise HTTPException(404,"资源不存在")
    model,permission,names=definitions[source_type]
    try:
        PermissionService(db,principal).require_project_permission(project_id,permission)
        item=project_entity(db,model,entity_id,project_id)
    except HTTPException:
        raise HTTPException(404,"资源不存在") from None
    if hasattr(item,"enabled") and not item.enabled:raise HTTPException(404,"资源不存在")
    return {"source_type":source_type,"fields":{name:getattr(item,name) for name in names.split()}}
