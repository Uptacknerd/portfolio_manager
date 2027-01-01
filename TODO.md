# TODO

## Contrôle qualité - 2027-01-01

- [ ] Nettoyer les imports inutilisés : `accounts/admin.py`, `accounts/models.py`, `accounts/views.py`, `portfolio/urls.py`, `trading_accounts/views.py`, `trading_accounts/broker_service.py`, `trading_accounts/tests.py`.
- [ ] Corriger les deux imports `transaction` masqués par des variables locales dans `trading_accounts/broker_service.py:1158,1261`.
- [ ] Réduire la complexité prioritaire : `_async_login` (37), `_commit_transaction_batch` (30), `_discover` (27), `_run_sync_job` (19), puis les autres fonctions notées C+ par Radon.
- [ ] Découper `trading_accounts/broker_service.py` (1512 lignes), `trading_accounts/views.py` (997 lignes) et `trading_accounts/tests.py` (2838 lignes) pour réduire les responsabilités mélangées.
- [ ] Supprimer ou justifier `currency_pairs` dans `trading_accounts/tests.py:1524` ; conserver `sender` dans `portfolio/db.py` comme signature de signal Django.
- [ ] Aucun code mort significatif détecté hors faux positifs de protocoles/tests. Conserver `etoro_api` sous ce dépôt racine tant qu'il n'a pas son propre dépôt Git.
