# Twiggy Genie progress

## Cloud submission preparation

Added a Streamlit Cloud entry point and loopback service manager, a temporary cloud database, a shared AI chat usage limit, architecture diagrams and submission documentation. Local startup verification passed for the API, MCP and Streamlit interface. The full test suite passed with 116 tests. A hosted deployment and its public URL still require a Streamlit Cloud account.

Modified `app/db/session.py`, `frontend/app.py`, `.gitignore` and `README.md`. Added `cloud_app.py`, `cloud_runtime.py`, `ARCHITECTURE.md`, `scripts/verify_cloud.py` and `tests/test_cloud_runtime.py`.

## Final demo preparation

Added `docs/FINAL_DEMO.md` and linked it from `README.md`. The full test suite passed with 114 tests when run outside the managed sandbox. The sandbox run encountered Windows temporary-directory permission errors in five tests. The demo guide documents startup, approval, tracking, and local-only security limitations.

## Stages 1–5 verification

The existing dataset import, commerce API, MCP tools, agent, and Streamlit frontend were inspected. The original full suite reported 91 passed and one pytest temporary-directory permission error in the managed sandbox. Running outside that sandbox resolved the environment error.

## Stage 6 — Safety Audit

Completed the existing seven-category adversarial audit and added regression coverage for credential removal, strict confirmation booleans, high-value acknowledgment, and deterministic preview display. The agent now renders the preview from tool data, strips credentials recursively, and requires a specific high-value acknowledgment. The API and MCP reject coerced confirmation flags. Dismissing the frontend preview clears the agent's pending confirmation.

Modified `agent/safety.py`, `agent/schemas.py`, `agent/orchestrator.py`, `app/schemas/orders.py`, `mcp_server/server.py`, and `frontend/app.py`. Added `tests/test_safety_regressions.py` and this progress file.

Tests: `python -m pytest -q tests/test_security_audit.py tests/test_safety_regressions.py tests/test_agent.py tests/test_api.py tests/test_mcp.py tests/test_frontend.py` — 99 passed. The managed sandbox cannot access Python-created temporary directories, so the successful run used an approved environment outside it.

Remaining issues at the end of Stage 6: the repository contains no separate Stage 7 or Stage 8 specification. The dataset README requests an end-to-end evaluation of at least 25 intents for M6.

## Stage 7 — Intent evaluation

Used the documented M6 evaluation requirement as the next task. Added an isolated, in-memory evaluation harness using the real agent, MCP tools and FastAPI services. It supports a deterministic reference policy and an opt-in Groq model. Added regression tests for the harness.

Modified `scripts/eval_intents.py` and `tests/test_intent_evaluation.py` (both new), and `PROGRESS.md`.

Results: `python -m pytest -q tests/test_intent_evaluation.py` — 2 passed. `python -m scripts.eval_intents --limit 40` — 37 of 40 expectations passed. Cases 5, 15 and 29 could not find the requested dishes in their specified cities. Case 5 therefore could not demonstrate the expected high-value preview. The evaluator exits nonzero for unmet expectations. High-value confirmation is covered separately by the safety and API tests. The external Groq model was not run.

The stage numbering for the evaluation is an inference from the dataset README. No separate Stage 8 specification was found.

## Stage 8 — Runtime verification and handoff

With no Stage 8 instructions present, completed the operational verification and run documentation supported by the existing architecture. Added `README.md` and `scripts/verify_runtime.py`. The runtime check launches the API, MCP and Streamlit on local ports, checks readiness, and stops the processes. It checks Streamlit health, not browser rendering.

Results: `python -m scripts.verify_import` passed with 120 restaurants, 3,000 dishes and zero orphan references. `python -m scripts.verify_runtime` passed for all three services. `python -m pytest -q` passed all 103 tests outside the managed sandbox. Additional regression tests verify previews are displayed at the tool-step limit or cleared if the turn fails. The live Streamlit browser interaction and external Groq service were not tested.

Remaining limitations include the three unmet intent expectations documented above, the local-only evaluation authentication design, and dependence on dataset allergen labels. A separate Stage 8 specification would be needed to verify any additional intended requirements.
