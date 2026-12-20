# Requirement → implementation → test

Code paths are given as `file::function`. Tests are given as `file::test_name`. Requirement IDs come from [SPEC.md](SPEC.md) §1, and AC IDs from §6.

| Req | AC | Implementation | Tests |
|---|---|---|---|
| FR-01 list own participants/funds | — | `service.py::list_participants`, `list_funds`, `_fund_rows` | `test_permissions.py::test_all_roles_can_read`, `test_lists_only_show_own_nonprofit` |
| FR-02 create request (pending) | AC-01 | `service.py::create_request`; `server.py::create_request` | `test_service.py::test_full_lifecycle_matches_business_example`; `test_e2e_mcp.py::test_full_workflow_over_stdio` |
| FR-03 submission reserves nothing | AC-01 | `_fund_rows` counts only `approved`/`paid` requests | `test_full_lifecycle_matches_business_example` (available still $10,000 after create) |
| FR-04 approve + reserve if sufficient | AC-02, 06, 07 | `service.py::approve_request` | `test_full_lifecycle_…`, `test_approval_over_allocation_is_insufficient`, `test_second_approval_sees_first_reservation`, `test_paid_money_still_counts_against_availability` |
| FR-05 reject, funding unchanged | AC-08 | `service.py::reject_request` | `test_reject_leaves_funding_unchanged_and_is_final`, `test_cannot_reject_approved_request` |
| FR-06 pay full amount, committed → paid | AC-03, 09 | `service.py::record_payment` | `test_full_lifecycle_…`, `test_cannot_pay_pending_request` |
| FR-07 pay at most once | AC-04 | `_require_status(…, "approved")` + `payments.request_id UNIQUE` (`db.py`) | `test_payment_retry_fails_and_does_not_pay_twice`, `test_concurrency.py::test_competing_payments_pay_once`, e2e retry step |
| FR-08 no edits | — | No edit tool exists; the only `UPDATE`s are guarded status changes | `test_e2e_mcp.py` checks that exactly the 10 listed tools exist |
| FR-09 get/list requests | — | `service.py::get_request`, `list_requests` | `test_list_requests_filters_and_summary_totals`, `test_invalid_status_filter` |
| FR-10 funding summary | AC-19 | `service.py::get_funding_summary` | `test_list_requests_filters_and_summary_totals`, e2e summary step |
| FR-11 safe create retry | AC-17 | `create_request` (`client_request_id` branch) + `UNIQUE(created_by, client_request_id)` | `test_client_request_id_replay_and_conflict` |
| NFR-01 exact cents | AC-14 | `INTEGER` columns + `CHECK` (`db.py`); `_check_amount`; `Cents` strict int (`server.py`); `format_cents` | `test_invalid_create_inputs_are_rejected` (12.5, "300", True, 0, −5, over max), `test_max_amount_and_one_cent_are_accepted`, `test_format_cents` |
| NFR-02 atomic approval | AC-16 | `_write_tx` (`BEGIN IMMEDIATE`) + guarded `UPDATE` in `approve_request` | `test_concurrency.py::test_competing_approvals_never_overspend` (×20); mutation check in AI_WORKFLOW §3 |
| NFR-03 failure → no state change | AC-04, 10, 11 | All checks run before writes; `_write_tx` rolls back on error | `snapshot()` comparisons in `test_payment_retry_…`, `test_only_program_managers_decide`, `test_only_finance_pays`, `test_cross_nonprofit_reads_and_writes_are_not_found` |
| NFR-04 persistent storage | AC-18 | SQLite file at `FUNDING_DB` (`db.py::db_path`) | e2e: separate server processes share state through the file |
| NFR-05 reset separate from startup | AC-18 | `seed.py::reset` (`python -m funding.seed`); `server.py::main` never resets | Every test fixture calls `reset` (`conftest.py::db_path`) |
| NFR-06 stdio, logs on stderr | AC-13, 19 | `server.py::main` (`logging` → stderr, `mcp.run("stdio")`) | `test_server_refuses_to_start_without_valid_identity` (`stdout == ""`); e2e protocol works |
| NFR-07 pinned deps | — | `pyproject.toml` (`==` pins) + `uv.lock` | `uv sync` |
| NFR-08 schemas + structured results | AC-19 | Pydantic output models in `server.py`; errors via `CallToolResult(structured_content=…)` | e2e: `all(t.output_schema …)`, `structured_content["error"]["code"]` checks |
| SEC-01 identity from config only | AC-13 | `auth.py::resolve_caller`; `server.py::main` (exits at startup) and `_run` (checks every call) | `test_missing_or_unknown_identity_is_unauthenticated`, `test_server_refuses_to_start_without_valid_identity` |
| SEC-02 args/text grant nothing | AC-14, 15 | No identity parameters on any tool; role looked up from `staff` table | `test_note_text_cannot_grant_permissions`; e2e `sneaky` call with `role`/`staff_id` → `FORBIDDEN` |
| SEC-03 nonprofit boundary | AC-11, 12 | Every query filters on `caller.nonprofit_id` (`_load_request`, `_fund_rows`, `create_request` checks) | `test_cross_nonprofit_reads_and_writes_are_not_found`, `test_cross_nonprofit_payment_is_not_found`, `test_cannot_create_with_other_nonprofits_records`, `test_lists_only_show_own_nonprofit` |
| SEC-04 role matrix | AC-10 | `auth.py::require_role`, called in every write | `test_only_case_workers_create`, `test_only_program_managers_decide`, `test_only_finance_pays`, `test_all_roles_can_read` |
