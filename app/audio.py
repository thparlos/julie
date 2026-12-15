"""Analyse des conversations : enregistrement Yeastar → transcription → synthèse anonymisée.

Lancé par la boucle de collecte après chaque tour (toutes les 5 minutes), pour les hôtels qui ont
activé l'analyse dans leurs réglages :
  1. chaque appel décroché par une personne (conversation d'au moins JULIE_IA_CONVERSATION_MIN_S s)
     reçoit une ligne « attendu » dans traitements_audio ;
  2. on cherche ses enregistrements dans la liste Yeastar (recording/list, reliés par uid) ;
  3. chaque fichier est téléchargé EN MÉMOIRE, transcrit, puis oublié : il n'est jamais écrit sur disque ;
  4. la transcription est résumée et classée (sujets, langues) ; seule la synthèse anonymisée est
     enregistrée, la transcription brute est oubliée elle aussi ;
  5. audio_supprime_le garde la preuve que l'audio n'est plus détenu.
Un appel sans enregistrement 6 heures après son import passe en « absent » (enregistrement non activé
sur ce poste dans Yeastar). Un plafond journalier de minutes protège contre une facture imprévue.
"""
import logging
import re
import unicodedata
from datetime import date

import httpx

import config
import db
import ia
import yeastar

log = logging.getLogger("julie.audio")
ESSAIS = 3
PAGES_ENREG = 10
DELAI_ABSENT_H = 6
_plafond_signale = None
_transport = None                                  # tests : transport httpx simulé


def _code(libelle: str) -> str:
    s = unicodedata.normalize("NFKD", libelle).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:40] or "sujet"


# ----------------------------------------------------------------- 1. appels à analyser
def preparer():
    import abonnement
    with db.proprio() as c:
        pause = abonnement.hotels_en_pause(c)   # essai ou abonnement terminé, forfait et plafond atteints
        c.execute(
            """insert into traitements_audio (hotel_id, appel_id, duree_s, statut, maj_le)
               select a.hotel_id, a.id, a.duree_s, 'attendu', now()
               from appels a join hotels h on h.id = a.hotel_id
               where h.transcription and a.connexion_id is not null and h.id <> all(%s::uuid[])
                 and a.importe_le >= coalesce(h.transcription_depuis, now()) - interval '1 day'
                 -- un appel ancien (import de l'historique) n'est analysé que sur demande : analyser_passe()
                 and a.debut >= (coalesce(h.transcription_depuis, now()) at time zone h.fuseau) - interval '1 day'
                 and exists (select 1 from etapes e where e.appel_id = a.id and e.decroche_humain
                             and coalesce(e.conversation_s, 0) >= %s)
               on conflict (appel_id) do nothing""", (pause, config.IA_CONVERSATION_MIN_S))


def minutes_du_jour() -> float:
    with db.proprio() as c:
        return c.execute("select coalesce(sum(secondes_audio), 0) s from traitements_audio "
                         "where statut = 'traite' and maj_le >= date_trunc('day', now())").fetchone()["s"] / 60


# ----------------------------------------------------------------- 2. enregistrements Yeastar
def chercher(client: yeastar.Client, uids: set[str]) -> tuple[dict[str, list[dict]], str | None, bool]:
    """Enregistrements des appels voulus : ({uid: [enregistrements]}, plus ancien uid vu, liste complète)."""
    trouves: dict[str, list[dict]] = {}
    plus_ancien, complete = None, False
    minimum = min(uids)
    for page in range(1, PAGES_ENREG + 1):
        rows = client.enregistrements(page)
        for r in rows:
            u = str(r.get("uid") or "")
            if u and (plus_ancien is None or u < plus_ancien):
                plus_ancien = u
            if u in uids:
                trouves.setdefault(u, []).append(r)
        if len(rows) < 100:
            complete = True
            break
        if plus_ancien and plus_ancien < minimum:
            break
    return trouves, plus_ancien, complete


# ----------------------------------------------------------------- 3-5. traitement d'un appel
def _contexte(c, appel_id, hotel_id):
    parcours = [{"etape": e["numero"], "service": e["service"] or (f"Poste {e['vers_numero']}" if e["vers_numero"] else None),
                 "decroche": e["decroche_humain"], "messagerie": e["messagerie"], "conversation_s": e["conversation_s"]}
                for e in c.execute("select e.numero, e.vers_numero, e.decroche_humain, e.messagerie, e.conversation_s, "
                                   "s.nom service from etapes e left join services s on s.id = e.service_id "
                                   "where e.appel_id = %s order by e.numero", (appel_id,))]
    catalogue = c.execute("select id, code, libelle from sujets_catalogue where hotel_id = %s "
                          "order by (statut = 'valide') desc, id limit 120", (hotel_id,)).fetchall()
    return parcours, catalogue, precedents(c, appel_id)


LIEN_JOURS = 90          # au-delà, les appels d'un même numéro ne sont plus reliés entre eux


def precedents(c, appel_id) -> list[dict]:
    """Les 5 derniers appels du même numéro (même empreinte), sur 90 jours, avec leur synthèse s'il y en a une."""
    rows = c.execute(f"""select p.debut, p.type, p.duree_s, y.resume, y.issue, y.suivi,
                               exists (select 1 from etapes e where e.appel_id = p.id and e.decroche_humain) decroche
                        from appels a join appels p on p.hotel_id = a.hotel_id and p.origine_empreinte = a.origine_empreinte
                          and p.id <> a.id and p.debut < a.debut and p.debut >= a.debut - interval '{LIEN_JOURS} days'
                        left join syntheses y on y.appel_id = p.id
                        where a.id = %s and a.origine_empreinte is not null
                        order by p.debut desc limit 5""", (appel_id,)).fetchall()
    return [{"date": r["debut"].strftime("%d/%m/%Y %H:%M"),
             "sens": {"Outbound": "l'organisation a appelé le client"}.get(r["type"], "le client a appelé"),
             "decroche": r["decroche"], "resume": r["resume"], "issue": r["issue"], "suivi": r["suivi"]}
            for r in rows]


def enregistrer(c, t: dict, s: dict):
    """Écrit la synthèse et les sujets d'un appel (remplace une analyse précédente)."""
    c.execute("""insert into syntheses (appel_id, hotel_id, langue, langues, resume, issue, ressenti, a_rappeler, suivi,
                                        suivi_service, contexte, moteur)
                 values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                 on conflict (appel_id) do update set langue = excluded.langue, langues = excluded.langues,
                   resume = excluded.resume, issue = excluded.issue, ressenti = excluded.ressenti,
                   a_rappeler = excluded.a_rappeler, suivi = excluded.suivi, suivi_service = excluded.suivi_service,
                   contexte = excluded.contexte, moteur = excluded.moteur, cree_le = now()""",
              (t["appel_id"], t["hotel_id"], s["langue"], s["langues"], s["resume"], s["issue"], s.get("ressenti"),
               s.get("a_rappeler"), s.get("suivi"), s.get("suivi_service"), s.get("contexte"),
               f"{config.IA_TRANSCRIPTION_MODELE} + {config.IA_SYNTHESE_MODELE}"[:120]))
    c.execute("delete from sujets where appel_id = %s", (t["appel_id"],))
    catalogue = {r["code"]: r["id"] for r in c.execute(
        "select id, code from sujets_catalogue where hotel_id = %s", (t["hotel_id"],))}
    services = {r["nom"].lower(): r["id"] for r in c.execute(
        "select id, nom from services where hotel_id = %s", (t["hotel_id"],))}
    for sj in s["sujets"]:
        sujet_id = catalogue.get(sj["code"])
        if sujet_id is None:
            if not sj["libelle"]:
                continue
            code = _code(sj["libelle"])
            sujet_id = catalogue.get(code)
            if sujet_id is None:                       # nouveau sujet proposé par l'IA
                sujet_id = c.execute(
                    "insert into sujets_catalogue (hotel_id, code, libelle, statut) values (%s, %s, %s, 'propose') "
                    "on conflict (hotel_id, code) do update set libelle = sujets_catalogue.libelle returning id",
                    (t["hotel_id"], code, sj["libelle"])).fetchone()["id"]
                catalogue[code] = sujet_id
        c.execute("""insert into sujets (appel_id, sujet_id, service_id, extrait, repondu) values (%s, %s, %s, %s, %s)
                     on conflict (appel_id, sujet_id) do update set extrait = excluded.extrait, repondu = excluded.repondu""",
                  (t["appel_id"], sujet_id, services.get((sj["service"] or "").lower()), sj["reformulation"], sj["repondu"]))


AUDIO_MIN_S = 1.0


def duree_audio(audio: bytes, mime: str, rec: dict) -> float:
    """Durée réelle d'un WAV d'après son en-tête ; sinon celle annoncée par le standard (99 si inconnue)."""
    if mime == "audio/wav" and len(audio) >= 44 and audio[12:16] == b"fmt ":
        debit = int.from_bytes(audio[28:32], "little")
        i = audio.find(b"data", 36)
        if debit > 0 and i > 0:
            return max(0, len(audio) - i - 8) / debit
    try:
        return float(rec.get("duration") or 99)
    except (TypeError, ValueError):
        return 99.0


def analyser(client: yeastar.Client, t: dict, enregistrements: list[dict], http: httpx.Client) -> dict:
    """Télécharge, transcrit et résume un appel. L'audio et le texte brut restent en mémoire locale."""
    textes, langues, secondes, refus = [], [], 0, []
    for rec in sorted(enregistrements, key=lambda r: (str(r.get("time") or ""), r.get("id") or 0)):
        audio, mime = client.telecharger(rec["id"])
        try:
            if duree_audio(audio, mime, rec) < AUDIO_MIN_S:
                continue                               # fichier vide ou de quelques dixièmes : le service le refuse
            tr = ia.transcrire(audio, mime, http)
        except ia.ErreurIA as e:
            if not e.definitif:
                raise
            refus.append(e)                            # un fichier refusé n'empêche pas d'analyser les autres
            continue
        finally:
            del audio                                  # l'audio n'est gardé nulle part
        secondes += tr["duree"] or int(rec.get("duration") or 0)
        if tr["texte"]:
            textes.append(tr["texte"])
        if tr["langue"]:
            langues.append(tr["langue"])
    if refus and not textes and secondes == 0 and len(refus) == len(enregistrements):
        raise refus[0]
    texte = "\n\n".join(f"[Partie {i}]\n{x}" if len(textes) > 1 else x for i, x in enumerate(textes, 1))
    langue = max(set(langues), key=langues.count) if langues else None
    if len(texte.strip()) < 15:
        s = {"resume": "Conversation inaudible ou trop courte.", "issue": "Autre", "ressenti": None, "a_rappeler": False,
             "suivi": None, "suivi_service": None, "contexte": None, "langue": langue,
             "langues": [langue] if langue else [], "sujets": [], "jetons_entree": 0, "jetons_sortie": 0}
    else:
        with db.proprio() as c:
            parcours, catalogue, avant = _contexte(c, t["appel_id"], t["hotel_id"])
        s = ia.synthetiser(texte, parcours, catalogue, langue, http, avant)
    del texte, textes
    s["secondes"], s["fichiers"] = secondes, len(enregistrements)
    return s


def _maj(t, statut, essais=None, erreur=None, s=None):
    s = s or {}
    with db.proprio() as c:
        c.execute(
            """update traitements_audio set statut = %s, essais = coalesce(%s, essais), erreur = %s, maj_le = now(),
                 secondes_audio = coalesce(%s, secondes_audio), fichiers = coalesce(%s, fichiers),
                 jetons_entree = coalesce(%s, jetons_entree), jetons_sortie = coalesce(%s, jetons_sortie),
                 cout_euros = coalesce(%s, cout_euros),
                 audio_supprime_le = case when %s then now() else audio_supprime_le end
               where id = %s""",
            (statut, essais, erreur, s.get("secondes"), s.get("fichiers"), s.get("jetons_entree"), s.get("jetons_sortie"),
             ia.cout(s["secondes"], s["jetons_entree"], s["jetons_sortie"]) if s else None,
             bool(s.get("fichiers")), t["id"]))


# ----------------------------------------------------------------- passage
def passage() -> dict:
    """Un passage complet. Renvoie un compteur pour le journal."""
    global _plafond_signale
    res = {"traites": 0, "absents": 0, "erreurs": 0}
    if not config.IA_ACTIVE:
        return res
    preparer()
    with db.proprio() as c:
        attente = c.execute(
            """select t.id, t.appel_id, t.hotel_id, t.essais, t.cree_le < now() - make_interval(hours => %s) vieux,
                      t.cree_le < now() - interval '2 days' perime, a.uid, a.connexion_id
               from traitements_audio t join appels a on a.id = t.appel_id join hotels h on h.id = t.hotel_id
               where h.transcription and (t.statut = 'attendu'
                     or (t.statut = 'erreur' and t.essais < %s and t.maj_le < now() - interval '15 minutes'))
               order by a.uid desc limit %s""", (DELAI_ABSENT_H, ESSAIS, config.IA_PAR_TOUR * 3)).fetchall()
    if not attente:
        return res
    par_cx: dict[int, list[dict]] = {}
    for t in attente:
        par_cx.setdefault(t["connexion_id"], []).append(t)
    restant = config.IA_PAR_TOUR
    with httpx.Client(timeout=300, transport=_transport) as http:
        for cx_id, liste in par_cx.items():
            if restant <= 0:
                break
            with db.proprio() as c:
                cx = c.execute("select * from pbx_connexions where id = %s and secret_chiffre is not null",
                               (cx_id,)).fetchone()
            if not cx:
                continue
            import collecte                          # import tardif : collecte importe ce module
            try:
                client = collecte.client(cx)
                trouves, plus_ancien, complete = chercher(client, {t["uid"] for t in liste})
            except yeastar.ErreurYeastar as e:
                log.warning("Enregistrements Yeastar illisibles (connexion %s) : %s", cx_id, e)
                continue
            # les plus récents sont choisis d'abord, mais traités du plus ancien au plus récent : la synthèse d'un
            # appel peut ainsi s'appuyer sur celles des appels précédents du même client
            for t in sorted(liste, key=lambda t: t["uid"]):
                if restant <= 0:
                    break
                recs = trouves.get(t["uid"])
                if not recs:
                    couvert = complete or (plus_ancien is not None and plus_ancien <= t["uid"])
                    if couvert and t["vieux"]:
                        _maj(t, "absent", erreur="Aucun enregistrement sur le PBX pour cet appel.")
                        res["absents"] += 1
                    elif t["perime"]:          # appel ancien analysé sur demande : enregistrement trop ancien ou effacé
                        _maj(t, "absent", erreur="Enregistrement introuvable sur le PBX (trop ancien ou effacé).")
                        res["absents"] += 1
                    continue
                if minutes_du_jour() >= config.IA_MAX_MINUTES_JOUR:
                    if _plafond_signale != date.today().isoformat():
                        log.warning("Plafond de %s minutes d'audio atteint aujourd'hui : analyse suspendue "
                                    "jusqu'à minuit (JULIE_IA_MAX_MINUTES_JOUR).", config.IA_MAX_MINUTES_JOUR)
                        _plafond_signale = date.today().isoformat()
                    return res
                restant -= 1
                _maj(t, "en_cours")
                try:
                    s = analyser(client, t, recs, http)
                    with db.proprio() as c:
                        enregistrer(c, t, s)
                    _maj(t, "traite", erreur=None, s=s)
                    res["traites"] += 1
                except (ia.ErreurIA, yeastar.ErreurYeastar) as e:
                    essais = t["essais"] + 1
                    definitif = getattr(e, "definitif", False)
                    _maj(t, "erreur", essais=ESSAIS if definitif else essais, erreur=str(e)[:300])
                    res["erreurs"] += 1
                    log.warning("Analyse de l'appel %s en échec : %s", t["uid"], e)
                    if "Clé IA refusée" in str(e):     # inutile d'insister sur les autres appels
                        return res
                except Exception as e:                 # noqa: BLE001 — journalisé, l'appel sera retenté
                    _maj(t, "erreur", essais=t["essais"] + 1, erreur=type(e).__name__)
                    res["erreurs"] += 1
                    log.exception("Analyse de l'appel %s en échec", t["uid"])
    return res


def consommation(hotel_id) -> dict:
    """Consommation du mois en cours pour un hôtel (page Réglages)."""
    with db.proprio() as c:
        r = c.execute("""select count(*) filter (where statut = 'traite') traites,
                                count(*) filter (where statut in ('attendu', 'en_cours')) attente,
                                count(*) filter (where statut = 'absent') absents,
                                count(*) filter (where statut = 'erreur' and essais >= %s) erreurs,
                                coalesce(sum(secondes_audio) filter (where statut = 'traite'), 0) secondes,
                                coalesce(sum(cout_euros), 0) cout
                         from traitements_audio where hotel_id = %s and cree_le >= date_trunc('month', now())""",
                      (ESSAIS, hotel_id)).fetchone()
        analyses = c.execute("select count(*) filter (where cout_euros > 0) n, coalesce(sum(cout_euros), 0) cout "
                             "from documents where hotel_id = %s and cree_le >= date_trunc('month', now())",
                             (hotel_id,)).fetchone()
        derniere = c.execute("select erreur from traitements_audio where hotel_id = %s and statut = 'erreur' "
                             "order by maj_le desc limit 1", (hotel_id,)).fetchone()
    return {**r, "minutes": round(r["secondes"] / 60), "cout": float(r["cout"]) + float(analyses["cout"]),
            "analyses_ia": analyses["n"], "cout_analyses": float(analyses["cout"]),
            "derniere_erreur": derniere["erreur"] if derniere else None}


# ----------------------------------------------------------------- appels passés et enregistrements manquants
def etat_enregistrements(c, hotel_id) -> dict | None:
    """Les enregistrements arrivent-ils ? Sur 7 jours : aucun trouvé alors que 3 appels ou plus en attendaient
    → « aucun » ; plus d'appels sans enregistrement qu'avec → « partiel ». None si rien à signaler."""
    r = c.execute("select count(*) filter (where t.statut = 'traite') traites, "
                  "count(*) filter (where t.statut = 'absent' and coalesce(t.erreur, '') not like 'Enregistrement introuvable%%') absents "
                  "from traitements_audio t join hotels h on h.id = t.hotel_id "
                  "where t.hotel_id = %s and h.transcription and t.cree_le > now() - interval '7 days'",
                  (hotel_id,)).fetchone()
    if r["absents"] >= 3 and r["traites"] == 0:
        return {"niveau": "aucun", **r}
    if r["absents"] >= 3 and r["absents"] > r["traites"]:
        return {"niveau": "partiel", **r}
    return None


PAGES_RECHERCHE = 40


def rechercher_enregistrements(c, hotel_id, cx, jours: int, uid=None) -> dict:
    """Interroge le standard : quels enregistrements des N derniers jours correspondent à des appels de
    l'organisation pas encore analysés ? Le résultat est gardé pour lancer ensuite exactement ces appels."""
    import collecte
    from datetime import datetime, timedelta
    limite_uid = (datetime.now() - timedelta(days=jours)).strftime("%Y%m%d%H%M%S")
    client = collecte.client(cx)
    par_uid: dict[str, int] = {}
    fichiers, coupe = {}, False
    for page in range(1, PAGES_RECHERCHE + 1):
        rows = client.enregistrements(page)
        fin = len(rows) < 100
        for r in rows:
            u = str(r.get("uid") or "")
            if not u:
                continue
            if u < limite_uid:
                fin = True
                break
            par_uid[u] = par_uid.get(u, 0) + int(r.get("duration") or 0)
            fichiers[u] = fichiers.get(u, 0) + 1
        if fin:
            break
    else:
        coupe = True
    connus = {r["uid"]: r for r in c.execute(
        "select a.id, a.uid, t.statut from appels a left join traitements_audio t on t.appel_id = a.id "
        "where a.hotel_id = %s and a.connexion_id = %s and a.uid = any(%s)",
        (hotel_id, cx["id"], list(par_uid)))} if par_uid else {}
    a_analyser = [r for u, r in connus.items() if r["statut"] in (None, "absent")]
    secondes = sum(par_uid[r["uid"]] for r in a_analyser)
    nb_fichiers = sum(fichiers[r["uid"]] for r in a_analyser)
    hors = sum(1 for u in par_uid if u not in connus) if cx["hotel_id"] else 0
    deja = sum(1 for r in connus.values() if r["statut"] not in (None, "absent"))
    decroches = c.execute(
        "select count(*) n from appels a join hotels h on h.id = a.hotel_id where a.hotel_id = %s "
        "and a.connexion_id = %s and a.debut >= (now() at time zone h.fuseau) - make_interval(days => %s) "
        "and exists (select 1 from etapes e where e.appel_id = a.id and e.decroche_humain)",
        (hotel_id, cx["id"], jours)).fetchone()["n"]
    rid = c.execute("insert into recherches_enregistrements (hotel_id, jours, appels, fichiers, secondes, "
                    "hors_historique, limite, cree_par, decroches, trouves, deja) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
                    (hotel_id, jours, [r["id"] for r in a_analyser], nb_fichiers, secondes, hors, coupe, uid,
                     decroches, len(connus), deja)).fetchone()["id"]
    return {"id": rid, "jours": jours, "appels": len(a_analyser), "fichiers": nb_fichiers, "heures": secondes / 3600,
            "hors_historique": hors, "deja": deja, "limite": coupe, "total": len(par_uid), "decroches": decroches}


def lancer_recherche(c, hotel_id, rid) -> int:
    """Met en analyse les appels trouvés par une recherche (une seule fois). Renvoie leur nombre."""
    r = c.execute("update recherches_enregistrements set lance_le = now() where id = %s and hotel_id = %s "
                  "and lance_le is null and cree_le > now() - interval '1 day' returning appels",
                  (rid, hotel_id)).fetchone()
    if not r or not r["appels"]:
        return 0
    return c.execute("insert into traitements_audio (hotel_id, appel_id, duree_s, statut, maj_le) "
                     "select a.hotel_id, a.id, a.duree_s, 'attendu', now() from appels a "
                     "where a.id = any(%s) and a.hotel_id = %s "
                     "on conflict (appel_id) do update set statut = 'attendu', essais = 0, erreur = null, "
                     "cree_le = now(), maj_le = now() where traitements_audio.statut = 'absent'",
                     (r["appels"], hotel_id)).rowcount
