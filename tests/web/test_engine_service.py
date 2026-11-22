"""Tests for backend engine_service settings and batch parity."""
import os
import pytest
from cv_ranker.config import default_ui_provider
from backend.engine_service import settings_params


def test_settings_params_parity():
    # If no provider specified, it should default to default_ui_provider()
    expected_default = default_ui_provider()
    params = settings_params({})
    assert params["llm_provider"] == expected_default
    assert params["exact_initialism_guard"] is True

    # Explicit override
    override = settings_params({"provider": "openrouter", "openrouter_max_requests_per_run": 10})
    assert override["llm_provider"] == "openrouter"
    assert override["openrouter_max_requests_per_run"] == 10
    assert override["exact_initialism_guard"] is True

