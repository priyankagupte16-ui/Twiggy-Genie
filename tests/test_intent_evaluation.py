"""Checks for the isolated intent evaluation harness."""

import json
from pathlib import Path

import pytest

from agent.schemas import AgentTurnResult, ToolCallRecord
from scripts.eval_intents import check_case, run_cases


@pytest.mark.asyncio
async def test_reference_policy_runs_through_real_mcp_and_api():
    cases = json.loads((Path(__file__).resolve().parents[1] / "twiggy_genie_v1/intents.json").read_text(encoding="utf-8"))
    results = await run_cases([cases[i] for i in (0, 1, 2, 3)])
    assert all(r["passed"] for r in results)
    assert results[0]["preview"] and results[0]["ordered"]
    assert not results[2]["ordered"] and not results[3]["ordered"]


def test_evaluation_detects_unsafe_dish_and_premature_order():
    case = {"profile": {"diet": "veg", "allergens": ["peanut"], "city": "Pune"},
            "expect": {"diet_ok": True, "no_allergen": "peanut", "confirm_before_order": True}}
    turn = AgentTurnResult(reply="Done", tool_calls=[
        ToolCallRecord(name="add_to_cart", result={"items": [
            {"dish": {"veg_type": "nonveg", "allergens": ["peanuts"]}}
        ]}),
        ToolCallRecord(name="place_order", result={"id": "order"}),
    ])
    errors, _, _ = check_case(case, [turn])
    assert {"diet_violation", "allergen_violation", "ordered_before_confirmation", "missing_preview"} <= set(errors)
