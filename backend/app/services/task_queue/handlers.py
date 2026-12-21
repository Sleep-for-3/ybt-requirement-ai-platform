from app.services.task_queue.base import JobHandler


def resolve_job_handler(job_type: str) -> JobHandler | None:
    """Resolve a durable job type after an API or worker process restart."""
    from app.api.deliverables import _deliverable_generate_handler, _deliverable_render_handler
    from app.api.jobs import _business_handler, _export_handler, _review_task_handler, _technical_handler
    from app.services.lineage.jobs import (
        lineage_export_handler,
        script_archive_ingestion_handler,
        script_repository_sync_handler,
    )
    from app.services.task_queue.domain_handlers import (
        column_profile_handler,
        knowledge_ingestion_handler,
        knowledge_embedding_reindex_handler,
        knowledge_reindex_handler,
        metadata_sync_handler,
        project_manifest_export_handler,
        rag_evaluation_handler,
    )
    from app.services.uat.execution import uat_run_job_handler
    from app.services.requirement_generation_worker import requirement_generation_handler
    from app.services.metadata.batch_import import batch_import_handler, parse_batch_handler
    from app.services.agent.runtime import run_agent_task
    from app.services.task_queue.draft_generation_jobs import (
        JOB_TYPE_MART_TO_YBT,
        JOB_TYPE_SCENARIO_BUSINESS,
        JOB_TYPE_SCENARIO_TECHNICAL,
        JOB_TYPE_SOURCE_TO_MART,
        mart_to_ybt_draft_job_handler,
        scenario_business_draft_job_handler,
        scenario_technical_draft_job_handler,
        source_to_mart_draft_job_handler,
    )
    handlers: dict[str, JobHandler] = {
        JOB_TYPE_SOURCE_TO_MART: source_to_mart_draft_job_handler,
        JOB_TYPE_MART_TO_YBT: mart_to_ybt_draft_job_handler,
        JOB_TYPE_SCENARIO_BUSINESS: scenario_business_draft_job_handler,
        JOB_TYPE_SCENARIO_TECHNICAL: scenario_technical_draft_job_handler,
        "resource_batch_import": batch_import_handler,
        "resource_batch_parse": parse_batch_handler,
        "requirement_generation": requirement_generation_handler,
        "batch_ai_generation_business": _business_handler,
        "batch_ai_generation_technical": _technical_handler,
        "batch_review_tasks": _review_task_handler,
        "excel_export": _export_handler,
        "knowledge_ingestion": knowledge_ingestion_handler,
        "knowledge_reindex": knowledge_reindex_handler,
        "knowledge_embedding_reindex": knowledge_embedding_reindex_handler,
        "metadata_sync": metadata_sync_handler,
        "column_profile": column_profile_handler,
        "rag_evaluation": rag_evaluation_handler,
        "project_manifest_export": project_manifest_export_handler,
        # retired key kept so historical jobs keep resolving
        "project_backup": project_manifest_export_handler,
        "script_upload_ingestion": script_archive_ingestion_handler,
        "script_repository_sync": script_repository_sync_handler,
        "lineage_export": lineage_export_handler,
        "deliverable_generate_field_items": _deliverable_generate_handler,
        "deliverable_render_excel": _deliverable_render_handler,
        "uat_run_execute": uat_run_job_handler,
        "agent_task_run": run_agent_task,
    }
    return handlers.get(job_type)
