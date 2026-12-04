"""Chiffres clés et liste des appels, lus avec la connexion web (soumise à la RLS)."""
import db

PERIODES = {"jour": ("Aujourd'hui", "1 day"), "7j": ("7 derniers jours", "7 days"), "30j": ("30 derniers jours", "30 days")}

# Statut d'un appel : décroché par une personne, messagerie, sinon manqué.
_STATUT = """case when exists (select 1 from etapes e where e.appel_id = a.id and e.decroche_humain) then 'Répondu'
                  when exists (select 1 from etapes e where e.appel_id = a.id and e.messagerie) then 'Messagerie'
                  else 'Manqué' end"""


def _depuis(periode: str) -> str:
    return "date_trunc('day', localtimestamp)" if periode == "jour" else f"localtimestamp - interval '{PERIODES[periode][1]}'"


def chiffres(uid, hotel_id, periode: str = "7j") -> dict:
    periode = periode if periode in PERIODES else "7j"
    with db.web(uid) as c:
        r = c.execute(f"""
            with a as (select a.*, {_STATUT} statut from appels a
                       where a.hotel_id = %s and a.type = 'Inbound' and a.debut >= {_depuis(periode)})
            select count(*) entrants,
                   count(*) filter (where statut = 'Répondu') repondus,
                   count(*) filter (where statut <> 'Répondu') manques,
                   (select round(avg(s)) from (select sum(e.conversation_s) s from etapes e
                      join a on a.id = e.appel_id where e.decroche_humain group by e.appel_id) t) conv_moy
            from a""", (hotel_id,)).fetchone()
    taux = round(100 * r["repondus"] / r["entrants"]) if r["entrants"] else None
    return {"periode": periode, "libelle": PERIODES[periode][0], "entrants": r["entrants"],
            "taux": taux, "manques": r["manques"], "conv_moy": r["conv_moy"]}


def appels(uid, hotel_id, limite: int = 50) -> list[dict]:
    with db.web(uid) as c:
        rows = c.execute(f"""
            select a.id, a.debut, a.type, a.did, a.duree_s, a.traitement_s, {_STATUT} statut,
                   left(a.origine_empreinte, 4) appelant,
                   (select count(*) from appels b where b.hotel_id = a.hotel_id
                      and b.origine_empreinte = a.origine_empreinte and b.debut < a.debut
                      and b.debut > a.debut - interval '7 days') rappels,
                   (select s.nom from etapes e join services s on s.id = e.service_id
                      where e.appel_id = a.id order by e.decroche_humain desc, e.numero limit 1) service,
                   (select resume from syntheses y where y.appel_id = a.id) resume
            from appels a where a.hotel_id = %s order by a.debut desc nulls last limit %s""",
                         (hotel_id, limite)).fetchall()
    return [dict(r) for r in rows]


def duree(s) -> str:
    if s is None:
        return "—"
    s = int(s)
    return f"{s // 60} min {s % 60:02d}" if s >= 60 else f"{s} s"
