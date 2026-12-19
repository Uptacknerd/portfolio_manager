# Rapport des tests

## Résultats

- 92 tests passent avec Django 5.2.20 et Python 3.14.
- `manage.py check` ne signale aucun problème.
- `makemigrations --check --dry-run` ne détecte aucun changement manquant.
- La couverture n'a pas été mesurée.

## Couverture fonctionnelle

La suite couvre les vues d'authentification, les comptes de trading, les formulaires,
les permissions, l'administration, les positions, les transactions, le chiffrement,
les connecteurs de plateformes et la synchronisation Degiro.

Les vues d'historique vérifient la séparation par propriétaire, l'affichage global,
l'affichage par compte et la pagination. Les tests de synchronisation contrôlent la
conversion des données broker, l'idempotence des transactions et la suppression des
positions devenues absentes.
Les parcours de synchronisation transactionnelle vérifient les modes complet et
incrémental, leurs dates de départ, la déduplication et les erreurs broker.
La liste Django Admin vérifie aussi la présence des commandes et leur déclenchement.

## Exécution

Avec l'environnement virtuel de l'application :

```bash
python manage.py test
python manage.py check
python manage.py makemigrations --check --dry-run
```

La suite utilise le test runner Django et `unittest`. Le rapport de couverture n'a pas
été recalculé dans cet environnement.
