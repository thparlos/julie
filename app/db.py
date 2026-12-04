"""Accès PostgreSQL : deux pools.

- proprio() : julie_admin, propriétaire des tables, non soumis à la RLS. Réservé à la
  collecte et aux écritures, toujours après une vérification de droits dans le code.
- web(uid) : julie_web, soumis à la RLS ; indique l'utilisateur connecté à la base.
"""
from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

import config

_pools: dict[str, ConnectionPool] = {}


def ouvrir():
    if not _pools:
        _pools["proprio"] = ConnectionPool(config.DB_PROPRIO, min_size=1, max_size=4,
                                           kwargs={"row_factory": dict_row}, open=True)
        _pools["web"] = ConnectionPool(config.DB_WEB, min_size=1, max_size=8,
                                       kwargs={"row_factory": dict_row}, open=True)


def fermer():
    for p in _pools.values():
        p.close()
    _pools.clear()


@contextmanager
def proprio():
    with _pools["proprio"].connection() as c:
        with c.transaction():
            yield c


@contextmanager
def web(uid):
    with _pools["web"].connection() as c:
        with c.transaction():
            c.execute("select set_config('julie.uid', %s, true)", (str(uid) if uid else "",))
            yield c


def role(uid, hotel_id, nom: str) -> bool:
    if not uid:
        return False
    with web(uid) as c:
        return bool(c.execute("select a_role(%s, %s) ok", (hotel_id, nom)).fetchone()["ok"])


def roles(uid, hotel_id) -> set[str]:
    if not uid:
        return set()
    with web(uid) as c:
        r = c.execute("select a_role(%(h)s,'administration') a, a_role(%(h)s,'consultation') c, "
                      "a_role(%(h)s,'integration') i", {"h": hotel_id}).fetchone()
    return {n for n, k in (("administration", "a"), ("consultation", "c"), ("integration", "i")) if r[k]}


def membre_prestataire(uid, pid, admin=False) -> bool:
    if not uid:
        return False
    with web(uid) as c:
        return bool(c.execute("select est_membre_prestataire(%s, %s) ok", (pid, admin)).fetchone()["ok"])
