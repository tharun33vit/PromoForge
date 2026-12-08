"""Rule-set workspace management, optimistic drafts, and version history endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Path, Query, status

from app.api.dependencies import (
    COMMON_ERROR_RESPONSES,
    RuleSetCodePath,
    get_rule_set_service,
)
from app.api.schemas.rule_sets import (
    RuleSetCreateRequest,
    RuleSetDetailResponse,
    RuleSetDraftUpdateRequest,
    RuleSetListResponse,
    RuleSetPublishRequest,
    RuleSetPublishResponse,
    RuleSetVersionDetailResponse,
    RuleSetVersionHistoryResponse,
    RuleSetVersionSummaryResponse,
)
from app.services import RuleSetService

router = APIRouter(prefix="/rule-sets", tags=["rule-sets"], responses=COMMON_ERROR_RESPONSES)


@router.post(
    "",
    response_model=RuleSetDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new draft rule set",
    description="Creates a currency-scoped rule-set workspace with initial validated draft rules.",
)
def create_rule_set(
    payload: RuleSetCreateRequest,
    service: RuleSetService = Depends(get_rule_set_service),
) -> RuleSetDetailResponse:
    state = service.create_rule_set(
        code=payload.code,
        name=payload.name,
        currency=payload.currency,
        draft_rules=payload.draft_rules,
    )
    return RuleSetDetailResponse.from_models(state.rule_set, state.active_version)


@router.get(
    "",
    response_model=RuleSetListResponse,
    summary="List rule sets",
    description="Returns paginated rule-set workspaces ordered by newest first, then code.",
)
def list_rule_sets(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    service: RuleSetService = Depends(get_rule_set_service),
) -> RuleSetListResponse:
    page = service.list_rule_sets(limit=limit, offset=offset)
    return RuleSetListResponse(
        total=page.total,
        limit=page.limit,
        offset=page.offset,
        rule_sets=tuple(
            RuleSetDetailResponse.from_models(item.rule_set, item.active_version)
            for item in page.items
        ),
    )


@router.get(
    "/{rule_set_code}",
    response_model=RuleSetDetailResponse,
    summary="Get rule-set details by code",
    description="Retrieves a rule-set workspace, current draft revision, and active published pointer.",
)
def get_rule_set(
    rule_set_code: RuleSetCodePath,
    service: RuleSetService = Depends(get_rule_set_service),
) -> RuleSetDetailResponse:
    state = service.get_rule_set_by_code(rule_set_code)
    return RuleSetDetailResponse.from_models(state.rule_set, state.active_version)


@router.put(
    "/{rule_set_code}/draft",
    response_model=RuleSetDetailResponse,
    summary="Update rule-set draft with optimistic locking",
    description=(
        "Updates draft rules and optional display name only when expected_revision "
        "matches the persisted draft_revision; returns 409 CONFLICT on stale revision."
    ),
)
def update_rule_set_draft(
    payload: RuleSetDraftUpdateRequest,
    rule_set_code: RuleSetCodePath,
    service: RuleSetService = Depends(get_rule_set_service),
) -> RuleSetDetailResponse:
    state = service.update_draft_by_code(
        code=rule_set_code,
        expected_revision=payload.expected_revision,
        draft_rules=payload.draft_rules,
        name=payload.name,
    )
    return RuleSetDetailResponse.from_models(state.rule_set, state.active_version)


@router.post(
    "/{rule_set_code}/publish",
    response_model=RuleSetPublishResponse,
    summary="Publish draft or activate existing immutable version",
    description=(
        "Commits the current draft as a new SHA-256-verified immutable version (or activates "
        "a specified historical version_id), updates the active pointer atomically, and "
        "refreshes the runtime snapshot cache."
    ),
)
def publish_rule_set(
    rule_set_code: RuleSetCodePath,
    payload: RuleSetPublishRequest | None = Body(default=None),
    service: RuleSetService = Depends(get_rule_set_service),
) -> RuleSetPublishResponse:
    published_by = payload.published_by if payload is not None else "system"
    if payload is not None and payload.version_id is not None:
        result = service.publish_version_by_code(
            code=rule_set_code,
            version_id=payload.version_id,
            published_by=published_by,
        )
    else:
        result = service.publish_draft_by_code(
            code=rule_set_code,
            published_by=published_by,
        )
    return RuleSetPublishResponse.from_models(
        rule_set_code=result.rule_set.code,
        version=result.version,
        activation=result.activation,
    )


@router.get(
    "/{rule_set_code}/versions",
    response_model=RuleSetVersionHistoryResponse,
    summary="List published versions for a rule set",
    description="Returns paginated immutable snapshot versions ordered newest version first.",
)
def list_rule_set_versions(
    rule_set_code: RuleSetCodePath,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    service: RuleSetService = Depends(get_rule_set_service),
) -> RuleSetVersionHistoryResponse:
    page = service.list_versions_by_code(
        code=rule_set_code, limit=limit, offset=offset
    )
    return RuleSetVersionHistoryResponse(
        rule_set_id=page.rule_set.id,
        rule_set_code=page.rule_set.code,
        total=page.total,
        limit=page.limit,
        offset=page.offset,
        versions=tuple(RuleSetVersionSummaryResponse.from_model(v) for v in page.versions),
    )


@router.get(
    "/{rule_set_code}/versions/{version_number}",
    response_model=RuleSetVersionDetailResponse,
    summary="Retrieve specific immutable historical version",
    description=(
        "Fetches an immutable published rule-set version by rule_set_code and version_number, "
        "verifying canonical SHA-256 content integrity."
    ),
)
def get_rule_set_version(
    rule_set_code: RuleSetCodePath,
    version_number: int = Path(..., ge=1),
    service: RuleSetService = Depends(get_rule_set_service),
) -> RuleSetVersionDetailResponse:
    bundle = service.get_version_by_code_and_number(
        code=rule_set_code, version_number=version_number
    )
    return RuleSetVersionDetailResponse.from_models(
        rule_set_code=bundle.rule_set.code,
        version=bundle.version,
        activation=bundle.active_version,
    )
