from types import SimpleNamespace

from sqlalchemy import event

from app.models import KnowledgeDocument, KnowledgeDocumentVersion, KnowledgeUnit, Project
from app.services.embeddings.mock import MockEmbeddingService
from app.services.retrieval.hybrid_retriever import HybridRetriever
from app.services.retrieval.keyword_index import index_knowledge_unit
from app.services.vector.knowledge_record import build_knowledge_vector_record
from app.services.vector.mock import MockVectorStore


def _seed(db):
    project = Project(name="混合检索", bank_name="模拟机构")
    db.add(project)
    db.flush()
    document = KnowledgeDocument(
        project_id=project.id,
        file_name="synthetic.md",
        file_type="md",
        source_type="upload",
        storage_path="synthetic",
        document_status="indexed",
    )
    db.add(document)
    db.flush()
    version = KnowledgeDocumentVersion(
        project_id=project.id,
        document_id=document.id,
        version_no=1,
        file_name=document.file_name,
        storage_path="synthetic",
        file_hash="f" * 64,
    )
    db.add(version)
    db.flush()
    units = []
    for index, text in enumerate(["贷款余额计算规则", "客户风险评级定义"]):
        unit = KnowledgeUnit(
            project_id=project.id,
            document_id=document.id,
            document_version_id=version.id,
            knowledge_type="manual_note",
            knowledge_scope="project",
            unit_type="paragraph",
            content=text,
            normalized_content=text,
            source_file_name=document.file_name,
            confidentiality_level="internal",
            enabled=True,
            content_hash=str(index + 1) * 64,
        )
        db.add(unit)
        db.flush()
        index_knowledge_unit(db, unit)
        units.append(unit)
    db.commit()
    return project, units


def _settings():
    return SimpleNamespace(
        keyword_top_k=500,
        vector_top_k=30,
        hybrid_keyword_weight=0.55,
        hybrid_vector_weight=0.45,
        vector_store_provider="mock",
    )


def test_explicit_field_survives_keyword_cutoff_with_similar_rules(db_session, monkeypatch):
    project, units = _seed(db_session)
    settings = _settings()
    settings.keyword_top_k = 20
    monkeypatch.setattr("app.services.retrieval.hybrid_retriever.get_settings", lambda: settings)
    expected = units[1]
    expected.target_field_code = "F090029"
    index_knowledge_unit(db_session, expected, replace=True)
    for index in range(21):
        content = f"F{120000 + index} 贷款余额加工逻辑 处理逻辑类型 脚本规则 数据项 字段口径"
        unit = KnowledgeUnit(
            project_id=project.id, document_id=expected.document_id,
            document_version_id=expected.document_version_id, knowledge_type="technical_research",
            knowledge_scope="project", unit_type="paragraph", content=content,
            normalized_content=content, source_file_name="synthetic.md",
            confidentiality_level="internal", enabled=True, content_hash=f"{index + 3:064d}",
        )
        db_session.add(unit)
        db_session.flush()
        index_knowledge_unit(db_session, unit)
    db_session.commit()
    retriever = HybridRetriever(db_session)
    query = "F090029贷款余额加工逻辑"
    _, hits = retriever.search(project.id, query, top_k=1, retrieval_mode="keyword_only")
    assert hits[0]["knowledge_unit_id"] == expected.id
    assert "字段代码精确命中" in hits[0]["match_reasons"]
    assert not any("正文精确命中" in reason for reason in hits[0]["match_reasons"])
    _, others = retriever.search(project.id, query, top_k=2, retrieval_mode="keyword_only",
                                 knowledge_types=["technical_research"])
    assert len(others) == 2
    assert all("意图匹配（processing）" not in hit["match_reasons"] for hit in others)


def test_business_concept_recovers_missing_vector_hit_but_respects_explicit_scope(db_session, monkeypatch):
    project, units = _seed(db_session)
    for unit, text in zip(units, ["贷款报送规则", "借据编码按放款流水登记"]):
        unit.content = unit.normalized_content = text
        index_knowledge_unit(db_session, unit, replace=True)
    db_session.commit()
    query = "贷款借据号的报送规则是什么"
    embedding = MockEmbeddingService()
    store = MockVectorStore()
    store.upsert([build_knowledge_vector_record(units[0], embedding.embed_query(query))])
    monkeypatch.setattr("app.services.retrieval.hybrid_retriever.get_settings", _settings)
    monkeypatch.setattr("app.services.retrieval.hybrid_retriever.get_embedding_service", lambda: embedding)
    monkeypatch.setattr("app.services.retrieval.hybrid_retriever.get_vector_store", lambda *args: store)
    retriever = HybridRetriever(db_session)
    _, hits = retriever.search(project.id, query, top_k=1)
    assert hits[0]["knowledge_unit_id"] == units[1].id
    assert hits[0]["rank_sources"] == ["keyword"]
    assert "业务概念匹配（借据编码）" in hits[0]["match_reasons"]
    for scoped in ("F090029", "EAST", "8.13表"):
        _, hits = retriever.search(project.id, scoped + query, top_k=2)
        assert hits
        assert not any("业务概念" in reason for hit in hits for reason in hit["match_reasons"])


def test_keyword_only_never_calls_embedding(db_session, monkeypatch):
    project, units = _seed(db_session)
    monkeypatch.setattr("app.services.retrieval.hybrid_retriever.get_settings", _settings)
    monkeypatch.setattr(
        "app.services.retrieval.hybrid_retriever.get_embedding_service",
        lambda: (_ for _ in ()).throw(AssertionError("keyword mode must not embed")),
    )

    log, items = HybridRetriever(db_session).search(
        project.id,
        "贷款余额",
        top_k=5,
        retrieval_mode="keyword_only",
    )

    assert log.retrieval_strategy == "keyword_only"
    assert items[0]["knowledge_unit_id"] == units[0].id
    assert items[0]["rank_sources"] == ["keyword"]
    assert items[0]["vector_score"] == 0


def test_vector_only_and_hybrid_merge_each_chunk_once(db_session, monkeypatch):
    project, units = _seed(db_session)
    embedding = MockEmbeddingService()
    store = MockVectorStore()
    store.upsert([
        build_knowledge_vector_record(unit, embedding.embed_query(unit.content))
        for unit in units
    ])
    monkeypatch.setattr("app.services.retrieval.hybrid_retriever.get_settings", _settings)
    monkeypatch.setattr(
        "app.services.retrieval.hybrid_retriever.get_embedding_service",
        lambda: embedding,
    )
    monkeypatch.setattr(
        "app.services.retrieval.hybrid_retriever.get_vector_store",
        lambda *args: store,
    )

    _, vector_items = HybridRetriever(db_session).search(
        project.id,
        "贷款余额计算",
        top_k=5,
        retrieval_mode="vector_only",
    )
    _, hybrid_items = HybridRetriever(db_session).search(
        project.id,
        "贷款余额计算",
        top_k=5,
        retrieval_mode="hybrid",
    )

    assert vector_items
    assert all(item["rank_sources"] == ["vector"] for item in vector_items)
    assert len({item["knowledge_unit_id"] for item in hybrid_items}) == len(hybrid_items)
    assert hybrid_items[0]["final_score"] == hybrid_items[0]["rerank_score"]
    assert {"keyword", "vector"} <= set(hybrid_items[0]["rank_sources"])


def test_vector_results_read_units_once_and_exclude_disabled_hits(db_session, monkeypatch):
    project, units = _seed(db_session)
    embedding = MockEmbeddingService()
    store = MockVectorStore()
    store.upsert([build_knowledge_vector_record(unit, embedding.embed_query(unit.content)) for unit in units])
    units[1].enabled = False
    db_session.commit()
    project_id, visible_id = project.id, units[0].id
    db_session.expunge_all()
    monkeypatch.setattr("app.services.retrieval.hybrid_retriever.get_settings", _settings)
    monkeypatch.setattr("app.services.retrieval.hybrid_retriever.get_embedding_service", lambda: embedding)
    monkeypatch.setattr("app.services.retrieval.hybrid_retriever.get_vector_store", lambda *args: store)
    reads = []

    def count_reads(conn, cursor, statement, parameters, context, executemany):
        if "FROM knowledge_units " in " ".join(statement.split()):
            reads.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", count_reads)
    try:
        _, hits = HybridRetriever(db_session).search(project_id, "贷款余额计算", retrieval_mode="vector_only")
    finally:
        event.remove(engine, "before_cursor_execute", count_reads)
    assert [hit["knowledge_unit_id"] for hit in hits] == [visible_id]
    assert len(reads) == 1


def test_hybrid_falls_back_to_keywords_before_first_formal_index(db_session, monkeypatch):
    project, units = _seed(db_session)
    settings = _settings()
    settings.vector_store_provider = "milvus"
    monkeypatch.setattr("app.services.retrieval.hybrid_retriever.get_settings", lambda: settings)
    monkeypatch.setattr(
        "app.services.retrieval.hybrid_retriever.get_active_index_version",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "app.services.retrieval.hybrid_retriever.get_embedding_service",
        lambda: (_ for _ in ()).throw(AssertionError("keyword fallback must not embed")),
    )
    monkeypatch.setattr(
        "app.services.retrieval.hybrid_retriever.get_vector_store",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("keyword fallback must not search vectors")),
    )

    log, items = HybridRetriever(db_session).search(
        project.id,
        "贷款余额",
        top_k=5,
        retrieval_mode="hybrid",
    )

    assert log.retrieval_strategy == "keyword_only"
    assert items and items[0]["knowledge_unit_id"] == units[0].id
    assert items[0]["rank_sources"] == ["keyword"]
    assert items[0]["vector_score"] == 0


def test_snake_case_governed_field_code_ranks_first_and_blocks_unrelated_intent_boost(
    db_session, monkeypatch
):
    project, units = _seed(db_session)
    settings = _settings()
    settings.retrieval_sql_identifier_boost_enabled = False
    monkeypatch.setattr("app.services.retrieval.hybrid_retriever.get_settings", lambda: settings)

    policy_unit = KnowledgeUnit(
        project_id=project.id,
        document_id=units[0].document_id,
        document_version_id=units[0].document_version_id,
        knowledge_type="regulatory_policy",
        knowledge_scope="project",
        unit_type="clause",
        target_field_code="LOAN_BAL",
        target_field_name="贷款余额",
        content="字段代码：LOAN_BAL；字段名称：贷款余额；口径说明：按借据分户账逐笔汇总，包含本金余额与应收利息。",
        normalized_content="字段代码：LOAN_BAL；字段名称：贷款余额；口径说明：按借据分户账逐笔汇总，包含本金余额与应收利息。",
        source_file_name="synthetic.md",
        confidentiality_level="internal",
        enabled=True,
        content_hash="a" * 64,
    )
    distractor_unit = KnowledgeUnit(
        project_id=project.id,
        document_id=units[0].document_id,
        document_version_id=units[0].document_version_id,
        knowledge_type="field_explanation",
        knowledge_scope="project",
        unit_type="clause",
        target_field_code="E010001",
        target_field_name="产品ID",
        content="数据项编码：E010001；口径类型：监管原始口径；监管口径正文：贷款余额监管统计口径参考说明，非 LOAN 字段。",
        normalized_content="数据项编码：E010001；口径类型：监管原始口径；监管口径正文：贷款余额监管统计口径参考说明，非 LOAN 字段。",
        source_file_name="synthetic.md",
        confidentiality_level="internal",
        enabled=True,
        content_hash="b" * 64,
    )
    db_session.add_all([policy_unit, distractor_unit])
    db_session.flush()
    index_knowledge_unit(db_session, policy_unit)
    index_knowledge_unit(db_session, distractor_unit)
    db_session.commit()

    log, items = HybridRetriever(db_session).search(
        project.id,
        "LOAN_BAL（贷款余额）的监管统计口径是什么？",
        top_k=5,
        retrieval_mode="keyword_only",
    )

    assert items and items[0]["knowledge_unit_id"] == policy_unit.id
    assert "LOAN_BAL" in log.filters_json["field_codes"]
    assert "字段代码精确命中" in items[0]["match_reasons"]
    assert "意图匹配（regulatory）" in items[0]["match_reasons"]
    distractor = next(item for item in items if item["knowledge_unit_id"] == distractor_unit.id)
    assert "意图匹配（regulatory）" not in distractor["match_reasons"]


def test_business_meaning_query_prefers_regulatory_definition_over_field_profile(
    db_session, monkeypatch
):
    project, units = _seed(db_session)
    settings = _settings()
    monkeypatch.setattr("app.services.retrieval.hybrid_retriever.get_settings", lambda: settings)

    definition_unit = KnowledgeUnit(
        project_id=project.id,
        document_id=units[0].document_id,
        document_version_id=units[0].document_version_id,
        knowledge_type="field_explanation",
        knowledge_scope="project",
        unit_type="clause",
        target_field_code="E010016",
        target_field_name="备注",
        content="数据项编码：E010016；数据项名称：备注；口径类型：监管原始口径；监管口径正文：描述其他字段未能详尽说明的情况，不同备注事项用英文半角分号隔开。",
        normalized_content="数据项编码：E010016；数据项名称：备注；口径类型：监管原始口径；监管口径正文：描述其他字段未能详尽说明的情况，不同备注事项用英文半角分号隔开。",
        source_file_name="synthetic.md",
        confidentiality_level="internal",
        enabled=True,
        content_hash="c" * 64,
    )
    profile_unit = KnowledgeUnit(
        project_id=project.id,
        document_id=units[0].document_id,
        document_version_id=units[0].document_version_id,
        knowledge_type="field_explanation",
        knowledge_scope="project",
        unit_type="clause",
        target_field_code="E010016",
        target_field_name="备注",
        content="数据项编码：E010016；数据项名称：备注；数据类别：文本类；数据格式：anc。",
        normalized_content="数据项编码：E010016；数据项名称：备注；数据类别：文本类；数据格式：anc。",
        source_file_name="synthetic.md",
        confidentiality_level="internal",
        enabled=True,
        content_hash="d" * 64,
    )
    db_session.add_all([definition_unit, profile_unit])
    db_session.flush()
    index_knowledge_unit(db_session, definition_unit)
    index_knowledge_unit(db_session, profile_unit)
    db_session.commit()

    _, meaning_items = HybridRetriever(db_session).search(
        project.id,
        "T_5_1 表中 E010016（备注）的业务含义及多条备注事项的分隔规范是什么？",
        top_k=5,
        retrieval_mode="keyword_only",
    )
    _, profile_items = HybridRetriever(db_session).search(
        project.id,
        "T_5_1 表中 E010016（备注）的字段画像中数据类别和数据格式定义是什么？",
        top_k=5,
        retrieval_mode="keyword_only",
    )

    assert meaning_items and meaning_items[0]["knowledge_unit_id"] == definition_unit.id
    assert profile_items and profile_items[0]["knowledge_unit_id"] == profile_unit.id
