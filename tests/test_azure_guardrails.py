"""Unit tests for agentx.azure.guardrails — the least-privilege refusals."""
from __future__ import annotations

import pytest

from agentx.azure import guardrails as gr

SUB = "11111111-1111-1111-1111-111111111111"
RG_SCOPE = f"/subscriptions/{SUB}/resourceGroups/rg-demo"


@pytest.mark.parametrize("role", ["Owner", "User Access Administrator"])
def test_forbidden_roles_are_refused(role):
    with pytest.raises(gr.RiskyOperationError):
        gr.check_role(role)


@pytest.mark.parametrize("role", ["Contributor", "Reader", "Storage Blob Data Contributor"])
def test_allowed_roles_pass(role):
    gr.check_role(role)  # no raise


def test_resource_group_scope_passes():
    gr.check_scope(RG_SCOPE)  # no raise


def test_subscription_scope_is_refused():
    with pytest.raises(gr.RiskyOperationError, match="subscription"):
        gr.check_scope(f"/subscriptions/{SUB}")


def test_management_group_scope_is_refused():
    scope = "/providers/Microsoft.Management/managementGroups/mg-root"
    with pytest.raises(gr.RiskyOperationError, match="management group"):
        gr.check_scope(scope)


def test_resolve_role_id_from_friendly_name():
    role_id = gr.resolve_role_id("Contributor", SUB)
    assert role_id.endswith("/roleDefinitions/b24988ac-6180-42a0-ab88-20f7382dd24c")
    assert SUB in role_id


def test_resolve_role_id_passthrough_full_path():
    full = f"/subscriptions/{SUB}/providers/Microsoft.Authorization/roleDefinitions/abc"
    assert gr.resolve_role_id(full, SUB) == full


def test_assert_safe_combines_both_checks():
    with pytest.raises(gr.RiskyOperationError):
        gr.assert_safe("Owner", RG_SCOPE)
    with pytest.raises(gr.RiskyOperationError):
        gr.assert_safe("Contributor", f"/subscriptions/{SUB}")
    gr.assert_safe("Contributor", RG_SCOPE)  # no raise
