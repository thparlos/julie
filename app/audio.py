"""Analyse des conversations : enregistrement Yeastar → tampon chiffré → transcription → synthèse anonymisée.

Lancé par la boucle de collecte après chaque tour (toutes les 5 minutes), pour les hôtels qui ont
activé l'analyse dans leurs réglages :
  1. chaque appel décroché par une personne (conversation d'au moins JULIE_IA_CONVERSATION_MIN_S s)
     reçoit une ligne « attendu » dans traitements_audio ;
  2. RÉCUPÉRATION, à chaque passage et sans plafond : on cherche ses enregistrements dans la liste Yeastar
     (recording/list, reliés par uid), on les télécharge et on les range, chiffrés (AES-GCM, clé hors base),
     dans le tampon privé tampon_audio → statut « recupere ». Le standard ne garde qu'un nombre limité de
     minutes (plein, il efface les plus anciens) : les récupérer tout de suite évite d'en perdre ;
  3. ANALYSE, à son rythme (plafond journalier de minutes) : chaque fichier est déchiffré en mémoire,
     transcrit, puis oublié ; la transcription est résumée et classée (sujets, langues) ; seule la synthèse
     anonymisée est enregistrée, la transcription brute est oubliée elle aussi ;
  4. l'audio est supprimé du tampon dès que l'appel est analysé, en échec définitif ou abandonné, et au plus
     tard JULIE_TAMPON_HEURES après sa récupération (statut « expire ») ; audio_supprime_le en garde la preuve.
Un appel sans enregistrement 6 heures après son import passe en « absent » (enregistrement non activé
sur ce poste dans Yeastar).
L'API Yeastar P-Series ne permet pas de supprimer un enregistrement : rien n'est effacé sur le standard.
"""
import logging
import re
import unicodedata
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx

import config
import db
import ia
import securite
import telephones
import yeastar

log = logging.getLogger("julie.audio")
ESSAIS = 3
PAGES_ENREG = 10
DELAI_ABSENT_H = 6
_plafond_signale = None
_tampon_plein_signale = 0.0
BUDGET_RECUP_S = 180                               # temps de téléchargement par passage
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
GENRE_IA = {"menu": "menu vocal (voix automatique, personne ne parle)", "file": "file d'attente", "groupe": "groupe d'appel",
            "poste": "téléphone"}


# Numéros classés par l'équipe (table correspondants) : ce que le modèle doit savoir de l'appelant.
APPELANTS_CLASSES = {
    "chambres": {"type": "chambre", "appelant": "un client déjà à l'hôtel appelle depuis le téléphone de sa chambre",
                 "note": "client sur place : pas de demande commerciale, demandes = []"},
    "equipe": {"appelant": "un membre de l'équipe de l'organisation, depuis un téléphone extérieur",
               "note": "échange entre collègues, aucun client au téléphone, demandes = []"},
    "partenaire": {"appelant": "un partenaire ou fournisseur de l'organisation (taxi, prestataire…)",
                   "note": "pas un client, demandes = []"},
    "relais": {"appelant": "un client transféré par un relais : son vrai numéro n'est pas connu",
               "note": "les appels précédents de ce numéro sont ceux d'autres clients"},
}


def _contexte(c, appel_id, hotel_id):
    """Ce que le modèle sait de l'appel en plus de la transcription : le parcours (avec le rôle de chaque étape),
    qui appelle (un client ou un poste de l'organisation), le catalogue de sujets et les appels précédents."""
    noms = telephones.noms_postes(c, hotel_id)
    etapes = c.execute("select e.numero, e.de, e.vers_numero, e.decroche_humain, e.messagerie, e.conversation_s, "
                       "s.nom service from etapes e left join services s on s.id = e.service_id "
                       "where e.appel_id = %s order by e.numero", (appel_id,)).fetchall()
    parcours = [{"etape": e["numero"], "service": e["service"] or (f"Poste {e['vers_numero']}" if e["vers_numero"] else None),
                 "genre": GENRE_IA.get((noms.get(e["vers_numero"]) or {}).get("genre"), "téléphone" if e["vers_numero"] != "externe"
                                       else "numéro extérieur"),
                 "decroche": e["decroche_humain"], "messagerie": e["messagerie"], "conversation_s": e["conversation_s"]}
                for e in etapes]
    catalogue = c.execute("select id, code, libelle from sujets_catalogue where hotel_id = %s "
                          "order by (statut = 'valide') desc, id limit 120", (hotel_id,)).fetchall()
    a = c.execute("select type, debut, categorie from appels where id = %s", (appel_id,)).fetchone()
    depuis = etapes[0]["de"] if etapes else None
    poste = (noms.get(depuis) or {}).get("nom") or (f"Poste {depuis}" if depuis and depuis != "externe" else None)
    if a and a["type"] == "Internal":
        appel = {"type": "interne", "appelant": f"poste interne de l'organisation : {poste or 'inconnu'}",
                 "note": "échange entre collègues, aucun client au téléphone"}
    elif a and a["type"] == "Outbound":
        appel = {"type": "sortant", "appelant": f"l'organisation ({poste or 'un poste'}) appelle un client"}
    else:
        appel = {"type": "entrant", "appelant": "client ou correspondant extérieur"}
    if a and a["categorie"] in APPELANTS_CLASSES:
        appel = {**appel, **APPELANTS_CLASSES[a["categorie"]]}
    if a and a["debut"]:          # pour situer « samedi », « mercredi prochain »… (heure locale du standard)
        appel["date"] = f"{a['debut']:%Y-%m-%d %H:%M} ({JOURS_SEMAINE[a['debut'].weekday()]})"
    return parcours, catalogue, precedents(c, appel_id), appel, demandes_precedentes(c, appel_id)


JOURS_SEMAINE = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
JOURS_NUMERO = 30        # même durée que collecte.JOURS_NUMERO (numéro d'une personne à rappeler)
LIEN_JOURS = 90          # au-delà, les appels d'un même numéro ne sont plus reliés entre eux


def precedents(c, appel_id) -> list[dict]:
    """Les 5 derniers appels du même numéro (même empreinte), sur 90 jours, avec leur synthèse s'il y en a une."""
    rows = c.execute(f"""select p.debut, p.type, p.duree_s, y.resume, y.issue, y.suivi,
                               exists (select 1 from etapes e where e.appel_id = p.id and e.decroche_humain) decroche
                        from appels a join appels p on p.hotel_id = a.hotel_id and p.origine_empreinte = a.origine_empreinte
                          and p.id <> a.id and p.debut < a.debut and p.debut >= a.debut - interval '{LIEN_JOURS} days'
                        left join syntheses y on y.appel_id = p.id
                        where a.id = %s and a.origine_empreinte is not null and p.type <> 'Internal'
                          and a.categorie is null and p.categorie is null
                        order by p.debut desc limit 5""", (appel_id,)).fetchall()
    return [{"date": r["debut"].strftime("%d/%m/%Y %H:%M"),
             "sens": {"Outbound": "l'organisation a appelé le client"}.get(r["type"], "le client a appelé"),
             "decroche": r["decroche"], "resume": r["resume"], "issue": r["issue"], "suivi": r["suivi"]}
            for r in rows]


DEMANDES_JOURS = 30      # demandes d'un même contact proposées au modèle pour un rapprochement


def demandes_precedentes(c, appel_id) -> list[dict]:
    """Les demandes déjà extraites des appels précédents du même contact (même empreinte exploitable, 30 jours),
    candidates à un rapprochement. Sans empreinte exploitable (numéro masqué, appel renvoyé avec le numéro de
    l'organisation, appel interne) : aucune, donc aucun rapprochement possible."""
    rows = c.execute(f"""select d.id, p.debut, d.objet, d.prestation, d.service, d.date_arrivee, d.date_depart,
                               d.chambres, d.nuits, d.participants, d.conclusion, d.justification,
                               (select string_agg(concat_ws(' ', x.qui, x.quoi, x.canal, x.echeance::text), ' ; ')
                                  from actions_extraites x where x.demande_extraite_id = d.id) actions
                        from appels a join appels p on p.hotel_id = a.hotel_id and p.origine_empreinte = a.origine_empreinte
                          and p.id <> a.id and p.debut < a.debut and p.debut >= a.debut - interval '{DEMANDES_JOURS} days'
                          and not p.renvoye and p.type <> 'Internal'
                        join demandes_extraites d on d.appel_id = p.id and d.schema_version = %s
                        where a.id = %s and a.origine_empreinte is not null and not a.renvoye and a.type <> 'Internal'
                          and a.categorie is null and p.categorie is null
                        order by p.debut desc, d.rang limit 10""", (ia.SCHEMA_DEMANDES, appel_id)).fetchall()
    jour = lambda d: d.isoformat() if d else None
    return [{"id": r["id"], "appel_du": r["debut"].strftime("%Y-%m-%d %H:%M"), "objet": r["objet"],
             "prestation": r["prestation"], "service": r["service"], "date_arrivee": jour(r["date_arrivee"]),
             "date_depart": jour(r["date_depart"]), "chambres": r["chambres"], "nuits": r["nuits"],
             "participants": r["participants"], "conclusion": r["conclusion"], "actions": r["actions"],
             "justification": r["justification"]} for r in rows]


def enregistrer_demandes(c, t: dict, s: dict):
    """Écrit l'extraction de l'appel (statut, demandes, actions) ; remplace une extraction précédente de même version.
    La référence citée n'est gardée que sous forme d'empreinte."""
    demandes = s.get("demandes") or []
    statut = s.get("statut_extraction") or ("demandes_extraites" if demandes else "synthese_sans_demande")
    c.execute("delete from demandes_extraites where appel_id = %s and schema_version = %s", (t["appel_id"], ia.SCHEMA_DEMANDES))
    c.execute("""insert into extractions (appel_id, hotel_id, schema_version, moteur, statut) values (%s, %s, %s, %s, %s)
                 on conflict (appel_id, schema_version) do update set moteur = excluded.moteur, statut = excluded.statut,
                   cree_le = now()""",
              (t["appel_id"], t["hotel_id"], ia.SCHEMA_DEMANDES, config.IA_SYNTHESE_MODELE[:120], statut))
    for rang, d in enumerate(demandes, 1):
        did = c.execute("""insert into demandes_extraites (appel_id, hotel_id, schema_version, rang, lien_type, lien_demande_id,
                               lien_raison, objet, prestation, service, date_arrivee, date_depart, chambres, nuits,
                               participants, montant_annonce, montant_unite, reference_empreinte, conclusion,
                               client_relance, justification, etape, sejour_reserve, a_vendre)
                           values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                   %s, %s)
                           returning id""",
                        (t["appel_id"], t["hotel_id"], ia.SCHEMA_DEMANDES, rang, d["lien"], d["lien_demande_id"],
                         d["lien_raison"], d["objet"], d["prestation"], d["service"], d["date_arrivee"], d["date_depart"],
                         d["chambres"], d["nuits"], d["participants"], d["montant_annonce"], d["montant_unite"],
                         securite.empreinte_reference(t["hotel_id"], d.get("reference")), d["conclusion"],
                         d["client_relance"], d["justification"], d["etape"], d.get("sejour_reserve"),
                         d.get("a_vendre"))).fetchone()["id"]
        for x in d["actions"]:
            c.execute("""insert into actions_extraites (demande_extraite_id, qui, quoi, canal, echeance, echeance_heure,
                                                       echeance_texte, service)
                         values (%s, %s, %s, %s, %s, %s, %s, %s)""",
                      (did, x["qui"], x["quoi"], x["canal"], x["echeance"], x["echeance_heure"], x["echeance_texte"],
                       x["service"]))


def a_rappeler_selon_demandes(s: dict) -> bool:
    """Le suivi des demandes peut proposer un rappel (l'hôtel a promis de rappeler, ou la demande est restée sans
    issue) : le numéro est alors gardé 30 jours comme pour un appel à rappeler. Réglage « à rappeler » seulement."""
    return any(any(x.get("qui") == "hotel" and x.get("quoi") == "rappeler" for x in d.get("actions") or [])
               or (d.get("conclusion") == "issue_inconnue" and d.get("objet") in ("nouvelle_reservation", "modification",
                                                                                  "annulation", "devis"))
               for d in s.get("demandes") or [])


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
    # Numéro de chambre : seulement pour un appel des chambres, gardé 30 jours (effacé par purger()).
    cat = c.execute("select categorie from appels where id = %s", (t["appel_id"],)).fetchone()
    c.execute("update syntheses set chambre = %s, chambre_expire_le = case when %s::text is null then null "
              "else now() + make_interval(days => %s) end where appel_id = %s",
              (s.get("chambre") if cat and cat["categorie"] == "chambres" else None,
               s.get("chambre") if cat and cat["categorie"] == "chambres" else None, JOURS_NUMERO, t["appel_id"]))
    # Réglage « à rappeler » : numéro gardé le temps de la synthèse, 30 jours s'il faut rappeler, effacé sinon.
    # Réglage « tous » : déjà gardé 30 jours, rien à changer.
    mode = c.execute("select numeros_mode from hotels where id = %s", (t["hotel_id"],)).fetchone()
    if mode and mode["numeros_mode"] == "tous":
        pass
    elif s.get("a_rappeler") or a_rappeler_selon_demandes(s):
        c.execute("update numeros_rappel n set expire_le = (a.debut at time zone h.fuseau) + make_interval(days => %s) "
                  "from appels a join hotels h on h.id = a.hotel_id where n.appel_id = a.id and a.id = %s",
                  (JOURS_NUMERO, t["appel_id"]))
    else:
        c.execute("delete from numeros_rappel where appel_id = %s", (t["appel_id"],))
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
    enregistrer_demandes(c, t, s)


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
             "langues": [langue] if langue else [], "sujets": [], "demandes": [], "statut_extraction": "pas_de_conversation",
             "jetons_entree": 0, "jetons_sortie": 0}
    else:
        with db.proprio() as c:
            parcours, catalogue, avant, appel, demandes_avant = _contexte(c, t["appel_id"], t["hotel_id"])
        s = ia.synthetiser(texte, parcours, catalogue, langue, http, avant, appel, demandes_avant)
    del texte, textes
    s["secondes"], s["fichiers"] = secondes, len(enregistrements)
    return s


FINAUX = ("traite", "absent", "expire")


def _maj(t, statut, essais=None, erreur=None, s=None):
    """Met à jour un traitement. Un appel terminé (analysé, sans enregistrement, abandonné ou en échec
    définitif) perd aussitôt son audio du tampon, dans la même transaction."""
    s = s or {}
    with db.proprio() as c:
        r = c.execute(
            """update traitements_audio set statut = %s, essais = coalesce(%s, essais), erreur = %s, maj_le = now(),
                 secondes_audio = coalesce(%s, secondes_audio), fichiers = coalesce(%s, fichiers),
                 jetons_entree = coalesce(%s, jetons_entree), jetons_sortie = coalesce(%s, jetons_sortie),
                 cout_euros = coalesce(%s, cout_euros),
                 audio_supprime_le = case when %s then now() else audio_supprime_le end
               where id = %s returning statut, essais""",
            (statut, essais, erreur, s.get("secondes"), s.get("fichiers"), s.get("jetons_entree"), s.get("jetons_sortie"),
             ia.cout(s["secondes"], s["jetons_entree"], s["jetons_sortie"]) if s else None,
             bool(s.get("fichiers")), t["id"])).fetchone()
        if r and (r["statut"] in FINAUX or (r["statut"] == "erreur" and r["essais"] >= ESSAIS)):
            if c.execute("delete from tampon_audio where traitement_id = %s", (t["id"],)).rowcount:
                c.execute("update traitements_audio set audio_supprime_le = now() where id = %s", (t["id"],))


# ----------------------------------------------------------------- tampon chiffré
def _contexte_chiffrement(traitement_id, record_id) -> str:
    return f"tampon:{traitement_id}:{record_id}"


def verifier_audio(audio: bytes, mime: str):
    """Un fichier tronqué (téléchargement coupé) ne doit pas passer pour récupéré."""
    if mime == "audio/wav" and len(audio) >= 12:
        annonce = int.from_bytes(audio[4:8], "little")
        if 0 < annonce < 0xFFFFFFF0 and annonce + 8 > len(audio):
            raise yeastar.ErreurYeastar("Enregistrement incomplet : téléchargement interrompu.")
    if len(audio) < 12:
        raise yeastar.ErreurYeastar("Enregistrement vide.")


def ranger(client: yeastar.Client, t: dict, enregistrements: list[dict]) -> int:
    """Télécharge les enregistrements d'un appel et les range, chiffrés, dans le tampon (tout ou rien).
    Renvoie le nombre de fichiers. Le standard n'est pas modifié."""
    lignes = []
    for rec in sorted(enregistrements, key=lambda r: (str(r.get("time") or ""), r.get("id") or 0)):
        audio, mime = client.telecharger(rec["id"])
        verifier_audio(audio, mime)
        rid = str(rec["id"])
        try:
            duree = int(float(rec.get("duration") or 0)) or None
        except (TypeError, ValueError):
            duree = None
        lignes.append((t["id"], t["hotel_id"], rid, str(rec.get("time") or ""), duree, mime, len(audio),
                       securite.chiffrer_audio(audio, _contexte_chiffrement(t["id"], rid))))
        del audio
    with db.proprio() as c:
        for ligne in lignes:
            c.execute("insert into tampon_audio (traitement_id, hotel_id, record_id, heure, duree_s, mime, taille, contenu) "
                      "values (%s, %s, %s, %s, %s, %s, %s, %s) on conflict (traitement_id, record_id) do nothing", ligne)
        c.execute("update traitements_audio set statut = 'recupere', recupere_le = now(), essais = 0, erreur = null, "
                  "fichiers = %s, maj_le = now() where id = %s", (len(lignes), t["id"]))
    return len(lignes)


class Tampon:
    """Lit l'audio d'un appel dans le tampon comme on le téléchargerait du standard : un fichier à la fois,
    déchiffré en mémoire seulement le temps de le transcrire."""

    def __init__(self, traitement_id):
        self.traitement_id = traitement_id

    def fichiers(self) -> list[dict]:
        with db.proprio() as c:
            return [{"id": r["id"], "time": r["heure"], "duration": r["duree_s"]} for r in c.execute(
                "select id, heure, duree_s from tampon_audio where traitement_id = %s order by heure, id",
                (self.traitement_id,))]

    def telecharger(self, tampon_id) -> tuple[bytes, str]:
        with db.proprio() as c:
            r = c.execute("select record_id, mime, contenu from tampon_audio where id = %s and traitement_id = %s",
                          (tampon_id, self.traitement_id)).fetchone()
        if not r:
            raise yeastar.ErreurYeastar("Enregistrement absent du tampon.")
        return securite.dechiffrer_audio(r["contenu"], _contexte_chiffrement(self.traitement_id, r["record_id"])), r["mime"]


def purger() -> int:
    """Supprime l'audio qui n'a plus à être gardé. Renvoie le nombre d'appels abandonnés (« expire »)."""
    with db.proprio() as c:
        # analyse interrompue (redémarrage du service) : l'appel repasse dans la file
        c.execute("update traitements_audio t set statut = 'recupere', maj_le = now() where t.statut = 'en_cours' "
                  "and t.maj_le < now() - interval '1 hour' and exists (select 1 from tampon_audio b where b.traitement_id = t.id)")
        expires = c.execute(
            """update traitements_audio t set statut = 'expire', maj_le = now(), audio_supprime_le = now(),
                 erreur = case when h.transcription then %s else 'Analyse désactivée : audio supprimé sans analyse.' end
               from hotels h where h.id = t.hotel_id and t.recupere_le is not null
                 and (t.statut in ('recupere', 'en_cours') or (t.statut = 'erreur' and t.essais < %s))
                 and (t.recupere_le < now() - make_interval(hours => %s) or not h.transcription)
               returning t.id""",
            (f"Non analysé dans les {config.TAMPON_HEURES} h (plafond journalier d'analyse atteint) : "
             "l'audio a été supprimé.", ESSAIS, config.TAMPON_HEURES)).rowcount
        c.execute("delete from tampon_audio b using traitements_audio t where t.id = b.traitement_id "
                  "and (t.statut in ('traite', 'absent', 'expire', 'attendu') or (t.statut = 'erreur' and t.essais >= %s))",
                  (ESSAIS,))
        # filet de sécurité : rien ne reste plus longtemps que la durée annoncée
        c.execute("delete from tampon_audio where cree_le < now() - make_interval(hours => %s)", (config.TAMPON_HEURES,))
        # numéros à rappeler arrivés à échéance, ou dont l'organisation a désactivé l'affichage
        c.execute("delete from numeros_rappel n using hotels h where h.id = n.hotel_id "
                  "and (n.expire_le < now() or h.numeros_mode = 'aucun')")
        c.execute("delete from numeros_etapes n using hotels h where h.id = n.hotel_id "
                  "and (n.expire_le < now() or h.numeros_mode = 'aucun')")
        c.execute("update syntheses set chambre = null, chambre_expire_le = null where chambre_expire_le < now()")
    if expires:
        log.warning("%s appel(s) non analysé(s) à temps : audio supprimé du tampon.", expires)
    return expires


def tampon_plein() -> bool:
    with db.proprio() as c:
        octets = c.execute("select coalesce(sum(taille), 0) o from tampon_audio").fetchone()["o"]
    return octets >= config.TAMPON_MAX_MO * 1024 * 1024


# ----------------------------------------------------------------- passage
def passage() -> dict:
    """Un passage complet : purge, récupération (sans plafond), analyse (plafonnée). Renvoie un compteur."""
    res = {"recuperes": 0, "traites": 0, "absents": 0, "erreurs": 0, "expires": 0}
    if not config.IA_ACTIVE:
        return res
    preparer()
    res["expires"] = purger()
    recuperer(res)
    analyser_tampon(res)
    return res


def recuperer(res: dict):
    """Télécharge dans le tampon les enregistrements des appels en attente, sans tenir compte du plafond d'analyse."""
    global _tampon_plein_signale
    if tampon_plein():
        if time.time() - _tampon_plein_signale > 3600:
            log.error("Tampon audio plein (%s Mo, JULIE_TAMPON_MAX_MO) : récupération suspendue, des enregistrements "
                      "risquent d'être effacés par le standard avant d'être récupérés.", config.TAMPON_MAX_MO)
            _tampon_plein_signale = time.time()
        return
    with db.proprio() as c:
        attente = c.execute(
            """select t.id, t.appel_id, t.hotel_id, t.essais, (t.cree_le < now() - make_interval(hours => %s)
                       or a.debut < (now() at time zone h.fuseau) - make_interval(hours => %s)) vieux,
                      t.cree_le < now() - interval '2 days' perime, a.uid, a.connexion_id
               from traitements_audio t join appels a on a.id = t.appel_id join hotels h on h.id = t.hotel_id
               where h.transcription and (t.statut = 'attendu'
                     or (t.statut = 'erreur' and t.essais < %s and t.maj_le < now() - interval '15 minutes'
                         and not exists (select 1 from tampon_audio b where b.traitement_id = t.id)))
               order by a.uid desc limit %s""", (DELAI_ABSENT_H, DELAI_ABSENT_H, ESSAIS, config.RECUP_PAR_TOUR)).fetchall()
    if not attente:
        return
    par_cx: dict[int, list[dict]] = {}
    for t in attente:
        par_cx.setdefault(t["connexion_id"], []).append(t)
    fin = time.monotonic() + BUDGET_RECUP_S
    import collecte                                  # import tardif : collecte importe ce module
    for cx_id, liste in par_cx.items():
        if time.monotonic() > fin:
            break
        with db.proprio() as c:
            cx = c.execute("select * from pbx_connexions where id = %s and secret_chiffre is not null",
                           (cx_id,)).fetchone()
        if not cx:
            continue
        try:
            client = collecte.client(cx)
            trouves, plus_ancien, complete = chercher(client, {t["uid"] for t in liste})
        except yeastar.ErreurYeastar as e:
            log.warning("Enregistrements Yeastar illisibles (connexion %s) : %s", cx_id, e)
            continue
        for t in liste:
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
            if time.monotonic() > fin:
                break
            try:
                ranger(client, t, recs)
                res["recuperes"] += 1
            except yeastar.ErreurYeastar as e:
                _maj(t, "erreur", essais=t["essais"] + 1, erreur=str(e)[:300])
                res["erreurs"] += 1
                log.warning("Récupération de l'enregistrement de l'appel %s en échec : %s", t["uid"], e)
            except Exception as e:                     # noqa: BLE001 — journalisé, l'appel sera retenté
                _maj(t, "erreur", essais=t["essais"] + 1, erreur=type(e).__name__)
                res["erreurs"] += 1
                log.exception("Récupération de l'enregistrement de l'appel %s en échec", t["uid"])


def analyser_tampon(res: dict):
    """Analyse les appels dont l'audio est dans le tampon, dans la limite du plafond journalier."""
    global _plafond_signale
    with db.proprio() as c:
        attente = c.execute(
            """select t.id, t.appel_id, t.hotel_id, t.essais, a.uid,
                      -- un appel précédent du même numéro (2 jours) pas encore analysé : on l'attend, 6 h au plus,
                      -- pour que la réflexion sur cet appel s'appuie sur celle du précédent
                      (select min(pt.id) from appels p join traitements_audio pt on pt.appel_id = p.id
                        where a.origine_empreinte is not null and a.categorie is null and p.hotel_id = a.hotel_id
                          and p.origine_empreinte = a.origine_empreinte and p.debut < a.debut
                          and p.debut >= a.debut - interval '2 days'
                          and (pt.statut in ('attendu', 'recupere', 'en_cours') or (pt.statut = 'erreur' and pt.essais < %s)))
                        attend,
                      coalesce(t.recupere_le, t.maj_le) > now() - interval '6 hours' peut_attendre
               from traitements_audio t join appels a on a.id = t.appel_id join hotels h on h.id = t.hotel_id
               where h.transcription and (t.statut = 'recupere'
                     or (t.statut = 'erreur' and t.essais < %s and t.maj_le < now() - interval '15 minutes'
                         and exists (select 1 from tampon_audio b where b.traitement_id = t.id)))
               order by a.uid desc limit %s""", (ESSAIS, ESSAIS, config.IA_PAR_TOUR)).fetchall()
    if not attente:
        return
    with httpx.Client(timeout=300, transport=_transport) as http:
        # les plus récents sont choisis d'abord, mais traités du plus ancien au plus récent : la synthèse d'un
        # appel peut ainsi s'appuyer sur celles des appels précédents du même client
        vus = set()
        for t in sorted(attente, key=lambda t: t["uid"]):
            if t["attend"] and t["attend"] not in vus and t["peut_attendre"]:
                continue                       # l'appel précédent du même numéro d'abord
            vus.add(t["id"])
            if minutes_du_jour() >= config.IA_MAX_MINUTES_JOUR:
                if _plafond_signale != date.today().isoformat():
                    log.warning("Plafond de %s minutes d'audio atteint aujourd'hui : analyse suspendue jusqu'à minuit "
                                "(JULIE_IA_MAX_MINUTES_JOUR). Les enregistrements restent dans le tampon %s h au plus.",
                                config.IA_MAX_MINUTES_JOUR, config.TAMPON_HEURES)
                    _plafond_signale = date.today().isoformat()
                return
            _maj(t, "en_cours")
            try:
                source = Tampon(t["id"])
                s = analyser(source, t, source.fichiers(), http)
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
                    return
            except Exception as e:                 # noqa: BLE001 — journalisé, l'appel sera retenté
                _maj(t, "erreur", essais=t["essais"] + 1, erreur=type(e).__name__)
                res["erreurs"] += 1
                log.exception("Analyse de l'appel %s en échec", t["uid"])


# ----------------------------------------------------------------- remplissage du standard
PAGES_MESURE = 30


def mesurer(client: yeastar.Client, fuseau: str = "Europe/Paris") -> dict:
    """Minutes d'enregistrement gardées par le standard et période couverte (du plus ancien à maintenant).
    L'API Yeastar ne donne pas ce remplissage : on additionne les durées de la liste des enregistrements."""
    secondes, fichiers, plus_ancien, complet = 0, 0, None, False
    for page in range(1, PAGES_MESURE + 1):
        rows = client.enregistrements(page)
        for r in rows:
            try:
                secondes += float(r.get("duration") or 0)
            except (TypeError, ValueError):
                pass
            fichiers += 1
            u = str(r.get("uid") or "")
            if u and (plus_ancien is None or u < plus_ancien):
                plus_ancien = u
        if len(rows) < 100:
            complet = True
            break
    couverture = None
    if plus_ancien:
        try:
            debut = datetime.strptime(plus_ancien[:14], "%Y%m%d%H%M%S")
            maintenant = datetime.now(ZoneInfo(fuseau)).replace(tzinfo=None)
            couverture = max(0.0, (maintenant - debut).total_seconds() / 3600)
        except (ValueError, KeyError):
            couverture = None
    return {"minutes": round(secondes / 60), "fichiers": fichiers, "couverture_h": couverture, "complet": complet}


def mesurer_standards() -> int:
    """Une fois par heure : remplissage des standards dont une organisation analyse les conversations."""
    import collecte
    n = 0
    with db.proprio() as c:
        connexions = c.execute(
            "select cx.*, (select h.fuseau from hotels h where h.transcription and (h.id = cx.hotel_id or h.id in "
            "  (select hotel_id from postes where connexion_id = cx.id and valable_au is null "
            "   union select hotel_id from numeros where connexion_id = cx.id)) limit 1) fuseau_hotel "
            "from pbx_connexions cx where cx.archive_le is null and cx.connecte_le is not null "
            "and cx.secret_chiffre is not null").fetchall()
    for cx in connexions:
        if not cx["fuseau_hotel"]:
            continue                                   # aucune organisation n'analyse ses conversations
        try:
            m = mesurer(collecte.client(cx), cx["fuseau_hotel"])
        except yeastar.ErreurYeastar as e:
            log.info("Remplissage des enregistrements illisible (connexion %s) : %s", cx["id"], e)
            continue
        with db.proprio() as c:
            c.execute("update pbx_connexions set enreg_minutes = %s, enreg_fichiers = %s, enreg_couverture_h = %s, "
                      "enreg_maj_le = now() where id = %s",
                      (m["minutes"], m["fichiers"], m["couverture_h"], cx["id"]))
        n += 1
    return n


def consommation(hotel_id) -> dict:
    """Consommation du mois en cours pour un hôtel (page Réglages)."""
    with db.proprio() as c:
        r = c.execute("""select count(*) filter (where statut = 'traite') traites,
                                count(*) filter (where statut in ('attendu', 'recupere', 'en_cours')) attente,
                                count(*) filter (where statut = 'expire') expires,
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
