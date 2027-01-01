# TODO

## Quality control - 2027-01-01

- [x] Remove unused imports in the main modules and tests.
- [x] Fix shadowed `transaction` variables in `trading_accounts/broker_service.py`.
- [ ] Reduce priority complexity: `_async_login` (37), `_commit_transaction_batch` (30), `_discover` (27), `_run_sync_job` (19), then the remaining functions rated C+ by Radon.
- [ ] Split `trading_accounts/broker_service.py` (1512 lines), `trading_accounts/views.py` (997 lines), and `trading_accounts/tests.py` (2838 lines) to reduce mixed responsibilities.
- [x] Remove the unused `currency_pairs` test parameter; keep `sender` as the required Django signal signature.
- [x] Ruff and Vulture pass locally; no significant dead code remains outside protocol/test false positives.
- [ ] Keep `etoro_api` in this root repository until it has its own Git repository.
