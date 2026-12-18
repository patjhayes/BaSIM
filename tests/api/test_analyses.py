from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from src.api.routes import analyses


class SubmissionStore:
    def __init__(self) -> None:
        self.created = None
        self.state = None
        self.events = []

    def create_job(
        self,
        job_id,
        analysis_type,
        payload,
        *,
        user_id,
        project_code,
        cost,
    ):
        self.created = {
            "job_id": job_id,
            "analysis_type": analysis_type,
            "payload": payload,
            "user_id": user_id,
            "project_code": project_code,
            "cost": cost,
        }

    def update_job(self, job_id, **fields):
        self.state = fields
        return fields if self.created is not None else None

    def append_event(self, job_id, event):
        self.events.append(event)


def set_current_time(monkeypatch, now: datetime) -> None:
    clock = Mock(wraps=datetime)
    clock.now.return_value = now
    monkeypatch.setattr(analyses, "datetime", clock)


@pytest.mark.parametrize(
    ("now", "email", "expected"),
    [
        (analyses.FREE_ACCESS_START - timedelta(microseconds=1), "user@example.com", False),
        (analyses.FREE_ACCESS_START, "user@example.com", True),
        (datetime(2026, 12, 18, 2, 54, tzinfo=timezone.utc), "user@example.com", True),
        (datetime(2026, 12, 31, 15, 59, 59, tzinfo=timezone.utc), "user@example.com", True),
        (datetime(2026, 12, 31, 16, 0, tzinfo=timezone.utc), "user@example.com", False),
        (analyses.FREE_ACCESS_END - timedelta(microseconds=1), "user@example.com", True),
        (analyses.FREE_ACCESS_END, "user@example.com", False),
        (analyses.FREE_ACCESS_END, "engineer@agency.gov.au", False),
        (analyses.FREE_ACCESS_END, "engineer@innealta.com.au", True),
    ],
)
def test_temporary_free_access_boundaries(monkeypatch, now, email, expected) -> None:
    set_current_time(monkeypatch, now)
    assert analyses._is_free_tier(email) is expected


def test_temporary_free_access_bypasses_billing_for_commercial_user(monkeypatch) -> None:
    set_current_time(monkeypatch, analyses.FREE_ACCESS_START)
    store = SubmissionStore()
    debit = Mock()
    monkeypatch.setattr(analyses, "debit_analysis_credit", debit)
    monkeypatch.setattr(analyses.celery_app, "send_task", Mock())

    response = analyses.submit_analysis_job(
        analysis_type="clogging",
        payload={},
        project_code=None,
        user={"id": "user-2", "email": "engineer@example.com"},
        store=store,
    )

    assert response.cost == 0
    assert store.created["cost"] == 0
    debit.assert_not_called()


def test_free_tier_job_bypasses_billing(monkeypatch) -> None:
    set_current_time(monkeypatch, analyses.FREE_ACCESS_END)
    store = SubmissionStore()
    debit = Mock()
    send_task = Mock()
    monkeypatch.setattr(analyses, "debit_analysis_credit", debit)
    monkeypatch.setattr(analyses, "verified_corporate_domain", Mock(return_value="agency.gov.au"))
    monkeypatch.setattr(analyses.celery_app, "send_task", send_task)

    response = analyses.submit_analysis_job(
        analysis_type="design",
        payload={"latitude": -31.95},
        project_code=None,
        user={"id": "user-1", "email": "engineer@agency.gov.au"},
        store=store,
    )

    assert response.status == "queued"
    assert response.cost == 0
    debit.assert_not_called()
    assert store.created["cost"] == 0
    send_task.assert_called_once_with(
        "basim.analysis.design",
        args=[response.job_id, {"latitude": -31.95}],
    )


def test_commercial_job_debits_one_credit(monkeypatch) -> None:
    set_current_time(monkeypatch, analyses.FREE_ACCESS_END)
    store = SubmissionStore()
    debit = Mock(return_value=9)
    monkeypatch.setattr(analyses, "debit_analysis_credit", debit)
    monkeypatch.setattr(analyses, "has_organisation_access", Mock(return_value=False))
    monkeypatch.setattr(analyses.celery_app, "send_task", Mock())

    response = analyses.submit_analysis_job(
        analysis_type="clogging",
        payload={"clogging_years": 10},
        project_code="PROJECT",
        user={
            "id": "user-2",
            "email": "engineer@example.com",
            "company_id": "example.com",
        },
        store=store,
    )

    assert response.cost == 1
    debit.assert_called_once_with(
        "PROJECT",
        "example.com",
        "user-2",
        response.job_id,
    )
    assert store.created["cost"] == 1


def test_enqueue_failure_marks_failed_and_refunds(monkeypatch) -> None:
    set_current_time(monkeypatch, analyses.FREE_ACCESS_END)
    store = SubmissionStore()
    refund = Mock(return_value=10)
    monkeypatch.setattr(analyses, "debit_analysis_credit", Mock(return_value=9))
    monkeypatch.setattr(analyses, "has_organisation_access", Mock(return_value=False))
    monkeypatch.setattr(analyses, "refund_analysis_credit", refund)
    monkeypatch.setattr(
        analyses.celery_app,
        "send_task",
        Mock(side_effect=RuntimeError("broker unavailable")),
    )

    with pytest.raises(HTTPException) as error:
        analyses.submit_analysis_job(
            analysis_type="design",
            payload={},
            project_code="PROJECT",
            user={
                "id": "user-3",
                "email": "engineer@example.com",
                "company_id": "example.com",
            },
            store=store,
        )

    assert error.value.status_code == 503
    assert store.state["status"] == "failed"
    assert store.events[-1]["type"] == "error"
    refund.assert_called_once_with(
        "PROJECT",
        "user-3",
        store.created["job_id"],
    )


def test_organisation_subscription_bypasses_credit_debit(monkeypatch):
    set_current_time(monkeypatch, analyses.FREE_ACCESS_END)
    store = SubmissionStore()
    debit = Mock()
    monkeypatch.setattr(analyses, "debit_analysis_credit", debit)
    monkeypatch.setattr(analyses, "has_organisation_access", Mock(return_value=True))
    monkeypatch.setattr(analyses.celery_app, "send_task", Mock())
    response = analyses.submit_analysis_job(
        analysis_type="design", payload={}, project_code=None,
        user={"id": "colleague", "email": "colleague@company.com.au"}, store=store,
    )
    assert response.cost == 0
    debit.assert_not_called()


def test_government_email_must_be_verified_after_beta(monkeypatch):
    set_current_time(monkeypatch, analyses.FREE_ACCESS_END)
    monkeypatch.setattr(
        analyses, "verified_corporate_domain",
        Mock(side_effect=HTTPException(status_code=403, detail="Email not verified")),
    )
    debit = Mock()
    monkeypatch.setattr(analyses, "debit_analysis_credit", debit)
    with pytest.raises(HTTPException) as error:
        analyses.submit_analysis_job(
            analysis_type="design", payload={}, project_code=None,
            user={"id": "user-1", "email": "user@agency.gov.au"}, store=SubmissionStore(),
        )
    assert error.value.status_code == 403
    debit.assert_not_called()


def test_stage_storage_submission_validates_before_dispatch(monkeypatch):
    app = FastAPI()
    app.include_router(analyses.router)
    store = SubmissionStore()
    app.dependency_overrides[analyses.require_current_eula] = lambda: {
        "id": "test-user", "email": "engineer@agency.gov.au"
    }
    app.dependency_overrides[analyses.job_store_dependency] = lambda: store
    dispatch = Mock()
    monkeypatch.setattr(analyses.celery_app, "send_task", dispatch)
    payload = {
        "geometry_mode": "stage_storage",
        "stage_storage": [
            {"elevation_m_ahd": 10, "area_m2": 10},
            {"elevation_m_ahd": 11, "area_m2": 20},
            {"elevation_m_ahd": 12, "area_m2": 30},
        ],
        "design_gwl_m_ahd": 7,
    }
    with TestClient(app) as client:
        rejected = client.post("/api/analyses/design", json={**payload, "design_gwl_m_ahd": 12})
        assert rejected.status_code == 422
        assert store.created is None
        dispatch.assert_not_called()
        accepted = client.post("/api/analyses/design", json=payload)
        assert accepted.status_code == 202
    assert store.created["payload"]["geometry_mode"] == "stage_storage"
    assert store.created["payload"]["stage_storage"][1]["volume_m3"] is None
    dispatch.assert_called_once()


def test_standing_water_submission_reaches_worker(monkeypatch):
    app = FastAPI()
    app.include_router(analyses.router)
    store = SubmissionStore()
    app.dependency_overrides[analyses.require_current_eula] = lambda: {
        "id": "test-user", "email": "engineer@agency.gov.au"
    }
    app.dependency_overrides[analyses.job_store_dependency] = lambda: store
    dispatch = Mock()
    monkeypatch.setattr(analyses.celery_app, "send_task", dispatch)
    payload = {
        "geometry_mode": "stage_storage",
        "stage_storage": [{"elevation_m_ahd": 10, "area_m2": 10},
                          {"elevation_m_ahd": 12, "area_m2": 30}],
        "design_gwl_m_ahd": 10.5, "initial_depth_m": 0.75,
    }
    with TestClient(app) as client:
        assert client.post("/api/analyses/design", json=payload).status_code == 202
        assert store.created["payload"]["initial_depth_m"] == 0.75
        assert dispatch.call_args.kwargs["args"][1]["design_gwl_m_ahd"] == 10.5
        assert client.post("/api/analyses/design", json={**payload, "initial_depth_m": 2.1}).status_code == 422
        assert client.post("/api/analyses/design", json={**payload, "design_gwl_m_ahd": 12}).status_code == 422


@pytest.mark.parametrize("mode", ["uniform", "base_only", "separate"])
def test_main_clogging_submission_affects_routing(monkeypatch, mode):
    from src.soakhydro.application import design

    app = FastAPI()
    app.include_router(analyses.router)
    store = SubmissionStore()
    app.dependency_overrides[analyses.require_current_eula] = lambda: {
        "id": "test-user", "email": "engineer@agency.gov.au"
    }
    app.dependency_overrides[analyses.job_store_dependency] = lambda: store
    dispatch = Mock()
    monkeypatch.setattr(analyses.celery_app, "send_task", dispatch)
    payload = {
        "basin_base_length_m": 8, "basin_base_width_m": 5,
        "basin_side_slope_ratio": 4, "basin_max_depth_m": 1.2,
        "vertical_k_mm_per_hr": 50, "soil_moderation_factor": 0.5,
        "initial_moisture_deficit": 0.2, "capillary_suction_head_m": 0.15,
        "specific_yield": 0.25, "surface_level_m_ahd": 10,
        "design_gwl_m_ahd": 7, "base_aquifer_level_m_ahd": 0,
        "basin_side_infil_enabled": True, "design_drain_time_hours": 24,
        "external_hydrographs": [{
            "filename": "large_001h.csv", "duration_minutes": 60,
            "timestep_minutes": 30, "time_minutes": [0, 30, 60],
            "discharge_cms": [0, 0.3, 0], "source_format": "csv", "flow_column": "flow",
        }],
    }
    with TestClient(app) as client:
        assert client.post("/api/analyses/design", json=payload).status_code == 202
        clean_payload = store.created["payload"]
        clean = design.run_design_analysis(clean_payload)["model_runs"][0]
        assert client.post("/api/analyses/design", json={
            **payload, "basin_use_clogged_layer": False,
            "final_k_cl_m_per_day": 0.01, "final_l_cl_m": 0.2,
            "basin_clogged_k_m_per_day": 0.02, "basin_clogged_thickness_m": 0.1,
        }).status_code == 202
        clean_with_targets = design.run_design_analysis(store.created["payload"])["model_runs"][0]
        assert clean_with_targets == clean
        assert client.post("/api/analyses/design", json={
            **payload, "basin_use_clogged_layer": True,
            "basin_clogged_k_m_per_day": 0.02, "basin_clogged_thickness_m": 0.1,
            "clogging_mode": mode, "batter_clogged_k_m_per_day": 0.05,
            "batter_clogged_thickness_m": 0.1,
        }).status_code == 202
    queued = store.created["payload"]
    assert dispatch.call_args.kwargs["args"][1] == queued
    calls = []
    route = design.route_through_basin

    def capture_route(**kwargs):
        calls.append(kwargs)
        return route(**kwargs)

    monkeypatch.setattr(design, "route_through_basin", capture_route)
    clogged = design.run_design_analysis(queued)["model_runs"][0]
    assert calls and all(
        call["use_clogged_layer"] and call["clogging_mode"] == mode
        and call["clogged_k_m_per_day"] == 0.02 and call["clogged_thickness_m"] == 0.1
        and call["batter_clogged_k_m_per_day"] == 0.05
        and call["batter_clogged_thickness_m"] == 0.1 for call in calls
    )
    for metric in ("peak_depth_m", "drain_time_hours", "peak_mound_height_m"):
        assert clogged["depth_summary"][metric] != clean["depth_summary"][metric]