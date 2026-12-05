"""Notifications de la cloche (en haut à droite). L'e-mail reste envoyé en complément quand il existe.

Chaque notification appartient à une personne. `cle` évite les doublons : une alerte recalculée à chaque page
(quota à 80 %, fin d'essai…) n'est créée qu'une fois.
"""
import db


def creer(c, uid, titre, texte=None, lien=None, hotel_id=None, cle=None) -> bool:
    """Renvoie True si la notification est nouvelle (False si cette clé existait déjà pour la personne)."""
    return c.execute("insert into notifications (utilisateur_id, hotel_id, titre, texte, lien, cle) "
              "values (%s, %s, %s, %s, %s, %s) on conflict (utilisateur_id, cle) where cle is not null do nothing",
              (uid, hotel_id, titre, texte, lien, cle)).rowcount > 0


def pour_organisation(c, hotel_id, titre, texte=None, lien=None, cle=None,
                      roles=("administration", "consultation"), sauf=None) -> None:
    """Prévient les membres de l'organisation qui ont l'un de ces rôles (et pas `sauf`, l'auteur du changement)."""
    for r in c.execute("select distinct m.user_id from membres_hotel m where m.hotel_id = %s "
                       "and m.roles::text[] && %s::text[]", (hotel_id, list(roles))).fetchall():
        if r["user_id"] != sauf:
            creer(c, r["user_id"], titre, texte, lien, hotel_id, cle)


def pour_email(c, email, titre, texte=None, lien=None, cle=None) -> None:
    """Pour une invitation : seulement si la personne a déjà un compte."""
    u = c.execute("select id from utilisateurs where lower(email) = lower(%s)", (email,)).fetchone()
    if u:
        creer(c, u["id"], titre, texte, lien, None, cle)


def resume(uid, n=8) -> dict:
    with db.proprio() as c:
        non_lues = c.execute("select count(*) n from notifications where utilisateur_id = %s and lu_le is null",
                             (uid,)).fetchone()["n"]
        dernieres = c.execute("select n.*, h.nom organisation from notifications n left join hotels h on h.id = n.hotel_id "
                              "where utilisateur_id = %s order by cree_le desc limit %s", (uid, n)).fetchall()
    return {"non_lues": non_lues, "dernieres": dernieres}


def toutes(uid) -> list:
    with db.proprio() as c:
        return c.execute("select n.*, h.nom organisation from notifications n left join hotels h on h.id = n.hotel_id "
                         "where utilisateur_id = %s order by cree_le desc limit 200", (uid,)).fetchall()


def ouvrir(uid, nid) -> str | None:
    with db.proprio() as c:
        r = c.execute("update notifications set lu_le = coalesce(lu_le, now()) where id = %s and utilisateur_id = %s "
                      "returning lien", (nid, uid)).fetchone()
    return r["lien"] if r else None


def tout_lire(uid) -> None:
    with db.proprio() as c:
        c.execute("update notifications set lu_le = now() where utilisateur_id = %s and lu_le is null", (uid,))
