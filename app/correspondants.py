"""Numéros fréquents : ceux qui appellent ou que l'hôtel appelle très souvent ne sont pas toujours des clients.
Téléphones des chambres derrière une passerelle, portable de l'équipe, taxi ou fournisseur, relais qui transfère de
vrais clients en masquant leur numéro : l'équipe les classe une fois, et CallPlot en tient compte partout (pas de
fiche « à suivre », pas de « client qui rappelle », pas d'historique mélangé pour l'IA).

CallPlot signale lui-même les numéros suspects, mais ne reclasse jamais rien sans l'équipe."""
from datetime import timedelta

import suivi

CATEGORIES = {"client": "Client", "chambres": "Téléphones des chambres", "equipe": "Équipe (portable, autre site)",
              "partenaire": "Partenaire ou fournisseur", "relais": "Relais (le vrai client est masqué)"}
EXPLICATIONS = {
    "client": "Un vrai client, qui appelle souvent : rien ne change, il n'est plus signalé.",
    "chambres": "Des clients déjà à l'hôtel, depuis leur chambre : jamais de fiche ; le numéro de chambre cité est "
                "gardé 30 jours.",
    "equipe": "Un membre de l'équipe : jamais de fiche, pas compté comme client.",
    "partenaire": "Taxi, fournisseur, prestataire : jamais de fiche, pas compté comme client.",
    "relais": "De vrais clients transférés sans leur numéro : appels gardés, mais jamais regroupés en un seul client. "
              "Cochez ensuite les lignes par lesquelles arrivent les clients déjà sur place : ces appels sont traités "
              "comme ceux des chambres.",
}
JOURS = 120

# Catégorie d'un appel d'après le classement de son numéro : un relais arrivé par une ligne « sur place » est un appel
# des chambres. a = appels, k = correspondants.
CATEGORIE_APPEL = """case when k.categorie = 'relais'
                         and right(regexp_replace(coalesce(a.did, ''), '[^0-9]', '', 'g'), 9) = any(k.lignes_sur_place)
                         then 'chambres' when k.categorie = 'client' then null else k.categorie end"""


def suffixe(numero) -> str:
    return "".join(ch for ch in str(numero or "") if ch.isdigit())[-9:]
SEUIL_APPELS = 40


def suspicions(r) -> list[str]:
    """Pourquoi ce numéro ne ressemble pas à un client."""
    res = []
    if r["lignes"] >= 3:
        res.append(f"appelle {r['lignes']} lignes différentes de l'hôtel")
    if r["n"] >= 60 and r["jours"] >= 15:
        res.append(f"{r['n']} appels sur {r['jours']} jours")
    if r["sortants"] >= 50 and r["entrants"] <= r["sortants"] // 10:
        res.append("presque toujours appelé par l'hôtel")
    if r["entrants"] >= 30 and r["nuit"] * 3 >= r["entrants"]:
        res.append("beaucoup d'appels le soir et la nuit")
    return res


def frequents(c, hotel_id, maintenant) -> list[dict]:
    """Les numéros qui ont le plus d'appels sur 120 jours, avec leur classement et ce qui les rend suspects."""
    rows = c.execute(
        """select a.origine_empreinte empreinte, count(*) n, count(distinct a.debut::date) jours,
                  sum((a.type = 'Inbound')::int) entrants, sum((a.type = 'Outbound')::int) sortants,
                  count(distinct a.did) filter (where a.type = 'Inbound') lignes,
                  sum((a.type = 'Inbound' and (extract(hour from a.debut) >= 20 or extract(hour from a.debut) < 7))::int) nuit,
                  min(a.debut) premier, max(a.debut) dernier, k.categorie, k.classe_le, k.lignes_sur_place
             from appels a left join correspondants k on k.hotel_id = a.hotel_id and k.empreinte = a.origine_empreinte
            where a.hotel_id = %s and a.origine_empreinte is not null and a.type <> 'Internal' and a.debut >= %s
            group by a.origine_empreinte, k.categorie, k.classe_le, k.lignes_sur_place
           having count(*) >= %s
            order by count(*) desc limit 30""", (hotel_id, maintenant - timedelta(days=JOURS), SEUIL_APPELS)).fetchall()
    res = []
    for r in rows:
        r = dict(r)
        r["code"] = r["empreinte"][:4]
        r["raisons"] = suspicions(r)
        r["suspect"] = bool(r["raisons"]) and not r["categorie"]
        r["exemples"] = [x["resume"] for x in c.execute(
            """select y.resume from appels a join syntheses y on y.appel_id = a.id
                where a.hotel_id = %s and a.origine_empreinte = %s and y.resume not like 'Conversation inaudible%%'
                order by a.debut desc limit 3""", (hotel_id, r["empreinte"]))]
        r["lignes_appelees"] = lignes_appelees(c, hotel_id, r["empreinte"], maintenant) \
            if r["categorie"] == "relais" else []
        res.append(r)
    return res


def a_classer(c, hotel_id, maintenant) -> int:
    """Nombre de numéros suspects que l'équipe n'a pas encore classés (bandeau sur les demandes et le journal)."""
    return sum(1 for r in frequents(c, hotel_id, maintenant) if r["suspect"])


def classer(c, hotel_id, empreinte, categorie, utilisateur_id=None) -> dict:
    """Classe un numéro. Ses appels passés et futurs portent la catégorie ; pour un numéro qui n'est pas un client
    (chambres, équipe, partenaire), ses fiches encore ouvertes sont closes comme « pas une demande »."""
    if categorie not in CATEGORIES:
        raise ValueError(categorie)
    c.execute("""insert into correspondants (hotel_id, empreinte, categorie, classe_par) values (%s, %s, %s, %s)
                 on conflict (hotel_id, empreinte) do update set categorie = excluded.categorie,
                   classe_par = excluded.classe_par, classe_le = now()""", (hotel_id, empreinte, categorie, utilisateur_id))
    return _appliquer(c, hotel_id, empreinte, utilisateur_id)


def regler_lignes(c, hotel_id, empreinte, lignes, utilisateur_id=None) -> dict:
    """Relais : les lignes de l'hôtel par lesquelles arrivent les clients déjà sur place."""
    c.execute("update correspondants set lignes_sur_place = %s where hotel_id = %s and empreinte = %s",
              (sorted({suffixe(x) for x in lignes if len(suffixe(x)) == 9}), hotel_id, empreinte))
    return _appliquer(c, hotel_id, empreinte, utilisateur_id)


def _appliquer(c, hotel_id, empreinte, utilisateur_id=None) -> dict:
    """Recalcule la catégorie des appels du numéro ; les fiches ouvertes nées d'un appel qui n'est pas un client
    (chambres, équipe, partenaire) sont closes comme « pas une demande »."""
    appels = c.execute(f"""update appels a set categorie = {CATEGORIE_APPEL} from correspondants k
                           where k.hotel_id = a.hotel_id and k.empreinte = a.origine_empreinte
                             and a.hotel_id = %s and a.origine_empreinte = %s""", (hotel_id, empreinte)).rowcount
    closes = 0
    maintenant = suivi.maintenant_local(c, hotel_id)
    for r in c.execute("""select distinct d.id from demandes d left join v_demandes_etat v on v.demande_id = d.id
                           join appels a on a.id = d.appel_origine_id
                           where d.hotel_id = %s and a.origine_empreinte = %s
                             and a.categorie in ('chambres', 'equipe', 'partenaire')
                             and coalesce(v.etat, '') not in ('close_reservee', 'close_sans_suite')""",
                       (hotel_id, empreinte)).fetchall():
        suivi.corriger(c, r["id"], "pas_une_demande", utilisateur_id, maintenant)
        suivi.recalculer(c, r["id"], maintenant)
        closes += 1
    c.execute("delete from stats_cache where hotel_id = %s", (hotel_id,))
    return {"appels": appels, "fiches_closes": closes}


def lignes_appelees(c, hotel_id, empreinte, maintenant) -> list[dict]:
    """Les lignes de l'hôtel qu'un relais appelle, avec le téléphone ou la file où elles arrivent."""
    rows = c.execute("""select right(regexp_replace(a.did, '[^0-9]', '', 'g'), 9) suffixe, min(a.did) did, count(*) n
                          from appels a where a.hotel_id = %s and a.origine_empreinte = %s and a.type = 'Inbound'
                           and a.did is not null and a.debut >= %s
                         group by 1 order by count(*) desc""",
                     (hotel_id, empreinte, maintenant - timedelta(days=JOURS))).fetchall()
    res = []
    for r in rows:
        if len(r["suffixe"] or "") != 9:
            continue
        p = c.execute("""select p.nom_yeastar, s.nom service from postes p left join services s on s.id = p.service_id
                          where p.hotel_id = %s and p.valable_au is null and exists (select 1 from unnest(p.numeros_entrants) x
                                where right(regexp_replace(x, '[^0-9]', '', 'g'), 9) = %s)
                          order by p.genre <> 'file' limit 1""", (hotel_id, r["suffixe"])).fetchone()
        res.append({**r, "arrivee": " · ".join(x for x in [(p or {}).get("service"), (p or {}).get("nom_yeastar")] if x)})
    return res
