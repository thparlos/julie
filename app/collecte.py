"""Collecte des appels Yeastar pour toutes les connexions PBX.

Pour chaque connexion, toutes les JULIE_COLLECTE_INTERVALLE secondes :
  1. lit les CDR récents jusqu'à la « frontière » de la dernière collecte complète ;
  2. attribue chaque appel à un hôtel :
     - PBX propre à un hôtel : tous ses appels ;
     - PBX mutualisé : seulement si le numéro entrant (SDA) ou un poste de l'appel a été
       attribué à un hôtel. Sinon l'appel est ignoré et rien n'est enregistré ;
  3. enregistre l'appel et ses étapes, sans numéro appelant en clair (empreinte HMAC).
Après chaque tour, audio.passage() analyse les conversations des hôtels qui l'ont activé
(enregistrement → tampon chiffré 48 h au plus → transcription en mémoire → synthèse anonymisée).
"""
import logging
import re
import threading
import time

import config
import correspondants
import db
import securite
import notifications
import telephones
import yeastar

log = logging.getLogger("julie.collecte")
PAGE = 100
MAX_PAGES = 20
_clients: dict[int, yeastar.Client] = {}
_reveil = threading.Event()


def entier(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip()
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return int(float(s))
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}", s):
        t = 0
        for p in s.split(":"):
            t = t * 60 + int(p)
        return t
    return None


def debut_depuis_uid(uid: str):
    m = re.match(r"(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})", uid or "")
    return "{}-{}-{} {}:{}:{}".format(*m.groups()) if m else None


def numero(texte, explicite=None):
    if explicite not in (None, ""):
        return str(explicite)
    s = str(texte or "")
    m = re.search(r"<(\d+)>", s) or re.search(r"\b(\d{3,})\b", s)
    return m.group(1) if m else (s or None)


def est_messagerie(leg: dict) -> bool:
    if str(leg.get("status", "")).upper() == "VOICEMAIL":
        return True
    vers = f"{leg.get('call_to', '')} {leg.get('call_to_number', '')}".lower()
    return "voicemail" in vers or "messagerie" in vers


_verrou_clients = threading.Lock()


def client(cx: dict) -> yeastar.Client:
    """Un seul client (donc un seul jeton Yeastar) par connexion, partagé par la collecte, l'analyse audio et les
    vérifications du site. Le jeton est gardé en base et repris après un redémarrage."""
    with _verrou_clients:
        c = _clients.get(cx["id"])
        if c is None or c.hote != cx["hote"] or c.client_id != cx["client_id"]:
            if c:
                c.fermer()
            jeton, expire = None, 0.0
            with db.proprio() as conn:
                r = conn.execute("select jeton_chiffre, extract(epoch from jeton_expire) expire from pbx_connexions "
                                 "where id = %s", (cx["id"],)).fetchone()
            if r and r["jeton_chiffre"] and r["expire"]:
                try:
                    jeton, expire = securite.dechiffrer(r["jeton_chiffre"]), float(r["expire"])
                except Exception:       # noqa: BLE001 — clé de chiffrement changée : on redemande un jeton
                    jeton, expire = None, 0.0
            cx_id = cx["id"]

            def sauver(j, e):
                with db.proprio() as conn:
                    conn.execute("update pbx_connexions set jeton_chiffre = %s, jeton_expire = to_timestamp(%s) "
                                 "where id = %s", (securite.chiffrer(j) if j else None, e if j else None, cx_id))

            c = yeastar.Client(cx["hote"], cx["client_id"], securite.dechiffrer(cx["secret_chiffre"]),
                               jeton=jeton, expire=expire, sauver=sauver)
            _clients[cx["id"]] = c
        return c


def oublier(connexion_id: int, conn=None):
    """Clés changées ou standard archivé : le jeton est libéré auprès de Yeastar et effacé."""
    with _verrou_clients:
        c = _clients.pop(connexion_id, None)
    if c:
        c.fermer(revoquer=True)
    sql = "update pbx_connexions set jeton_chiffre = null, jeton_expire = null where id = %s"
    if conn is not None:        # appelé au milieu d'une transaction qui modifie déjà cette connexion
        conn.execute(sql, (connexion_id,))
    else:
        with db.proprio() as c:
            c.execute(sql, (connexion_id,))


def reveiller():
    _reveil.set()


# ----------------------------------------------------------------- attribution
def _tables(conn, cx) -> tuple[dict, dict]:
    numeros = {r["numero"]: r["hotel_id"] for r in conn.execute(
        "select numero, hotel_id from numeros where connexion_id = %s", (cx["id"],))}
    postes = {r["numero"]: r["hotel_id"] for r in conn.execute(     # un poste exclu n'attribue aucun appel
        "select numero, hotel_id from postes where connexion_id = %s and valable_au is null and not exclu", (cx["id"],))}
    return numeros, postes


def internes(row, detail) -> set[str]:
    """Numéros courts (postes, files, groupes, menus) qui apparaissent dans l'appel."""
    nums = {numero(row.get("call_from"), row.get("call_from_number")), numero(row.get("call_to"), row.get("call_to_number"))}
    for leg in (detail or {}).get("timeline") or []:
        nums |= {numero(leg.get("call_to"), leg.get("call_to_number")), numero(leg.get("call_from"), leg.get("call_from_number"))}
    return {n for n in nums if n and re.fullmatch(r"\d{2,7}", n)}


def tout_exclu(conn, cx, hotel_id, row, detail) -> bool:
    """Vrai si les seuls téléphones suivis de l'appel sont exclus de l'import (poste de test…) : l'appel est ignoré.
    Un appel qui passe aussi par un téléphone suivi est gardé."""
    nums = internes(row, detail)
    if not nums:
        return False
    r = conn.execute("select count(*) filter (where exclu) exclus, count(*) filter (where not exclu) suivis from postes "
                     "where connexion_id = %s and hotel_id = %s and valable_au is null and numero = any(%s)",
                     (cx["id"], hotel_id, list(nums))).fetchone()
    return r["exclus"] > 0 and r["suivis"] == 0


def _anonyme(texte):
    """Les numéros longs (externes) d'un événement Yeastar ne sont jamais gardés."""
    return re.sub(r"\+?\d[\d\s.-]{6,}\d", "externe", str(texte)) if texte not in (None, "") else None


def _evenements(leg) -> list[dict]:
    res = []
    def parcourir(liste):
        for ev in liste or []:
            if isinstance(ev, dict):
                res.append(ev)
                parcourir(ev.get("children") or ev.get("child_list") or ev.get("event_list"))
    parcourir(leg.get("event_list"))
    return res


def hotel_de_l_appel(cx, row, detail, numeros, postes):
    if cx["hotel_id"]:
        return cx["hotel_id"]
    d = yeastar.did(row)
    if d and d in numeros:
        return numeros[d]
    candidats = [numero(row.get("call_from"), row.get("call_from_number")),
                 numero(row.get("call_to"), row.get("call_to_number"))]
    for leg in (detail or {}).get("timeline") or []:
        candidats += [numero(leg.get("call_to"), leg.get("call_to_number")),
                      numero(leg.get("call_from"), leg.get("call_from_number"))]
    for n in candidats:
        if n in postes:
            return postes[n]
    return None


def _standard(conn, cx):
    r = conn.execute("select numeros_standard from pbx_connexions where id = %s", (cx["id"],)).fetchone()
    return set(r["numeros_standard"] or []) if r else set()


def _poste(conn, cx, hotel_id, num, nom):
    """(id du poste, id du service, genre : poste | file | groupe | menu) du numéro interne `num`."""
    if not num:
        return None, None, None
    r = conn.execute("select id, service_id, genre from postes where connexion_id = %s and hotel_id = %s "
                     "and numero = %s and valable_au is null", (cx["id"], hotel_id, num)).fetchone()
    if r:
        return r["id"], r["service_id"], r["genre"]
    # PBX propre : un nouveau poste du standard est ajouté (sans service). PBX mutualisé : jamais.
    # Un numéro absent du standard (code, numéro abrégé…) n'est jamais ajouté.
    if cx["hotel_id"] and re.fullmatch(r"\d{2,6}", num) and num in (_standard(conn, cx) or ()):
        # affiché sous son nom dans le standard, que l'organisation peut changer ensuite
        sid = telephones.service_pour(conn, hotel_id, telephones.nom_par_defaut(num, nom))
        r = conn.execute("insert into postes (connexion_id, hotel_id, numero, nom_yeastar, service_id, detecte_le) "
                         "values (%s, %s, %s, %s, %s, now()) on conflict do nothing returning id",
                         (cx["id"], hotel_id, num, nom, sid)).fetchone()
        return (r["id"], sid, "poste") if r else (None, None, None)
    return None, None, None


def _sortant(row, basic=None) -> bool:
    return str(row.get("call_type") or (basic or {}).get("call_type") or "").lower() == "outbound"


def _externe(row):
    """Numéro du correspondant externe : l'appelant, ou l'appelé pour un appel sortant."""
    if _sortant(row):
        return numero(row.get("call_to"), row.get("call_to_number"))
    return numero(row.get("call_from"), row.get("call_from_number"))


def _national(n) -> str:
    """0185491212, +33185491212, 0033185491212 et 33185491212 : la même forme, pour comparer."""
    n = re.sub(r"[^\d]", "", str(n or ""))
    if n.startswith("0033"):
        n = "0" + n[4:]
    elif n.startswith("33") and len(n) == 11:
        n = "0" + n[2:]
    return n


def numeros_de_l_hotel(conn, hotel_id) -> set[str]:
    return {_national(r["numero"]) for r in conn.execute("select numero from numeros where hotel_id = %s", (hotel_id,))
            if len(_national(r["numero"])) >= 6}


def _renvoi(conn, hotel_id, row) -> bool:
    """Le correspondant « extérieur » est un numéro de l'organisation elle-même (appel renvoyé vers l'hôtel avec le
    numéro de l'hôtel, ou poste qui appelle le numéro principal) : ce n'est pas un client."""
    if _interne(row):
        return False
    n = _national(_externe(row))
    return len(n) >= 6 and n in numeros_de_l_hotel(conn, hotel_id)


def marquer_renvois(conn, hotel_id) -> int:
    """Appels déjà importés dont l'appelant est un numéro de l'organisation : empreinte retirée, marqués « renvoyé »."""
    empreintes = set()
    for n in numeros_de_l_hotel(conn, hotel_id):
        if n.startswith("0") and len(n) == 10:
            empreintes |= {securite.empreinte_numero(v) for v in (n, "+33" + n[1:], "33" + n[1:], "0033" + n[1:])}
        else:
            empreintes.add(securite.empreinte_numero(n))
    empreintes.discard(None)
    if not empreintes:
        return 0
    ids = [r["id"] for r in conn.execute(
        "update appels set renvoye = true, origine_empreinte = null where hotel_id = %s and origine_empreinte = any(%s) "
        "returning id", (hotel_id, list(empreintes)))]
    if ids:
        conn.execute("delete from numeros_rappel where appel_id = any(%s)", (ids,))
        conn.execute("delete from stats_cache where hotel_id = %s", (hotel_id,))
    return len(ids)


def _interne(row, basic=None) -> bool:
    return str(row.get("call_type") or (basic or {}).get("call_type") or "").lower() == "internal"


JOURS_NUMERO = 30        # numéro d'une personne à rappeler : effacé au plus tard 30 jours après l'appel
HEURES_ATTENTE_SYNTHESE = 48


def sans_limite(h) -> bool:
    """Option de prototype : avec « tous », numéros gardés sans la limite de 30 jours (à désactiver ensuite)."""
    return bool(h and h.get("numeros_mode") == "tous" and h.get("numeros_sans_limite"))


def appliquer_duree_numeros(conn, hotel_id):
    """Après un changement de réglage : sans limite, les numéros gardés le restent ; sinon, chaque numéro sans limite
    revient à 30 jours après son appel (le passage horaire efface ceux qui ont dépassé)."""
    h = conn.execute("select numeros_mode, numeros_sans_limite, fuseau from hotels where id = %s", (hotel_id,)).fetchone()
    if sans_limite(h):
        conn.execute("update numeros_rappel set expire_le = 'infinity' where hotel_id = %s", (hotel_id,))
        conn.execute("update numeros_etapes set expire_le = 'infinity' where hotel_id = %s", (hotel_id,))
        return
    conn.execute("""update numeros_rappel n set expire_le = (a.debut at time zone %s) + make_interval(days => %s)
                      from appels a where a.id = n.appel_id and n.hotel_id = %s and n.expire_le = 'infinity'""",
                 (h["fuseau"], JOURS_NUMERO, hotel_id))
    conn.execute("""update numeros_etapes n set expire_le = (a.debut at time zone %s) + make_interval(days => %s)
                      from etapes e join appels a on a.id = e.appel_id
                     where e.id = n.etape_id and n.hotel_id = %s and n.expire_le = 'infinity'""",
                 (h["fuseau"], JOURS_NUMERO, hotel_id))


def garder_numero(conn, hotel_id, appel_id, row, decroche: bool):
    """Numéro du correspondant, selon le choix de l'organisation (hotels.numeros_mode), toujours chiffré :
    - « tous » : chaque appel avec l'extérieur, entrant ou sortant, 30 jours après l'appel (sans limite avec
      l'option de prototype numeros_sans_limite) ;
    - « rappel » : 30 jours après un appel entrant manqué ; pour un appel entrant décroché, le temps de la synthèse
      (48 h au plus), qui dira s'il faut rappeler ;
    - « aucun » : rien. Jamais pour un appel interne."""
    h = conn.execute("select numeros_mode, numeros_sans_limite, transcription, fuseau from hotels where id = %s",
                     (hotel_id,)).fetchone()
    mode = (h or {}).get("numeros_mode") or "aucun"
    if mode == "aucun" or _interne(row) or (mode == "rappel" and _sortant(row)) or _renvoi(conn, hotel_id, row):
        return
    num = re.sub(r"[^\d+]", "", str(_externe(row) or ""))
    if not re.fullmatch(r"\+?\d{6,}", num):
        return
    attente = mode == "rappel" and decroche
    if attente and not h["transcription"]:
        return                                           # pas de synthèse : on ne saura pas s'il faut rappeler
    expire = conn.execute(
        "select case when %s then least(now() + make_interval(hours => %s), (a.debut at time zone %s) + make_interval(days => %s)) "
        "else (a.debut at time zone %s) + make_interval(days => %s) end e from appels a where a.id = %s",
        (attente, HEURES_ATTENTE_SYNTHESE, h["fuseau"], JOURS_NUMERO, h["fuseau"], JOURS_NUMERO, appel_id)).fetchone()["e"]
    if expire is None:
        return
    if sans_limite(h):
        expire = "infinity"
    conn.execute("insert into numeros_rappel (appel_id, hotel_id, numero_chiffre, expire_le) "
                 "select %s, %s, %s, %s where %s > now() on conflict (appel_id) do nothing",
                 (appel_id, hotel_id, securite.chiffrer(num), expire, expire))


def _num_long(n):
    n = re.sub(r"[^\d+]", "", str(n or ""))
    return n if re.fullmatch(r"\+?\d{6,}", n) else None


def garder_numeros_etapes(conn, hotel_id, appel_id, row, sorties):
    """Numéros extérieurs vers lesquels l'appel a été transféré ou renvoyé (autres que le correspondant), chiffrés,
    30 jours après l'appel, si l'organisation affiche des numéros. `sorties` : [(etape_id, numéro)]."""
    h = conn.execute("select numeros_mode, numeros_sans_limite, fuseau from hotels where id = %s", (hotel_id,)).fetchone()
    if not sorties or not h or h["numeros_mode"] == "aucun":
        return
    client = _num_long(_externe(row))
    expire = conn.execute("select (debut at time zone %s) + make_interval(days => %s) e from appels where id = %s",
                          (h["fuseau"], JOURS_NUMERO, appel_id)).fetchone()["e"]
    if expire and sans_limite(h):
        expire = "infinity"
    for etape_id, num in sorties:
        num = _num_long(num)
        if num and num != client and expire:
            conn.execute("insert into numeros_etapes (etape_id, hotel_id, numero_chiffre, expire_le) "
                         "select %s, %s, %s, %s where %s > now() on conflict (etape_id) do nothing",
                         (etape_id, hotel_id, securite.chiffrer(num), expire, expire))


def etapes_sans_numero(conn, cx, hotel_id, uid) -> bool:
    """Appel déjà importé dont une étape part vers un numéro extérieur non encore gardé."""
    return bool(conn.execute(
        "select 1 from appels a join etapes e on e.appel_id = a.id where a.connexion_id = %s and a.uid = %s "
        "and a.hotel_id = %s and e.vers = 'externe' and not exists (select 1 from numeros_etapes n where n.etape_id = e.id) "
        "limit 1", (cx["id"], uid, hotel_id)).fetchone())


def completer_etapes(conn, cx, hotel_id, row, detail):
    """Import de l'historique, appel déjà connu : garde les numéros extérieurs de ses étapes."""
    a = conn.execute("select id from appels where connexion_id = %s and uid = %s and hotel_id = %s",
                     (cx["id"], row["uid"], hotel_id)).fetchone()
    if not a:
        return
    ids = {r["numero"]: r["id"] for r in conn.execute(
        "select id, numero from etapes where appel_id = %s and vers = 'externe'", (a["id"],))}
    timeline = sorted((detail or {}).get("timeline") or [], key=lambda l: entier(l.get("leg")) or 0)
    sorties = [(ids[entier(l.get("leg")) or i], numero(l.get("call_to"), l.get("call_to_number")))
               for i, l in enumerate(timeline, start=1) if (entier(l.get("leg")) or i) in ids]
    garder_numeros_etapes(conn, hotel_id, a["id"], row, sorties)


def completer_numero(conn, cx, hotel_id, row):
    """Appel déjà importé, revu par l'import de l'historique : son numéro est gardé s'il manque (réglage activé
    après l'import), dans les mêmes conditions qu'à l'import."""
    a = conn.execute("select a.id, exists (select 1 from etapes e where e.appel_id = a.id and e.decroche_humain) dec, "
                     "exists (select 1 from numeros_rappel n where n.appel_id = a.id) deja, y.a_rappeler, "
                     "y.appel_id is not null synthese from appels a left join syntheses y on y.appel_id = a.id "
                     "where a.connexion_id = %s and a.uid = %s and a.hotel_id = %s", (cx["id"], row["uid"], hotel_id)).fetchone()
    if not a or a["deja"]:
        return
    if a["dec"] and a["synthese"]:
        mode = conn.execute("select numeros_mode from hotels where id = %s", (hotel_id,)).fetchone()["numeros_mode"]
        if mode == "rappel" and not a["a_rappeler"]:
            return                                       # synthèse déjà faite : rien à rappeler
        garder_numero(conn, hotel_id, a["id"], row, False)   # rappel demandé (ou tous) : 30 jours
        return
    garder_numero(conn, hotel_id, a["id"], row, a["dec"])


def enregistrer_appel(conn, cx, hotel_id, row, detail):
    uid = row["uid"]
    basic = (detail or {}).get("basic") or {}
    debut = debut_depuis_uid(uid)
    renvoye = _renvoi(conn, hotel_id, row)
    appel_id = conn.execute(
        """insert into appels (hotel_id, connexion_id, uid, debut, heure_yeastar, type, origine_empreinte,
                               destination, did, statut_final, nb_etapes, duree_s, attente_s, traitement_s,
                               menu_s, raccroche_par, renvoye)
           values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           on conflict (connexion_id, uid) do update set statut_final = excluded.statut_final,
             nb_etapes = excluded.nb_etapes, duree_s = excluded.duree_s, attente_s = excluded.attente_s,
             traitement_s = excluded.traitement_s, menu_s = excluded.menu_s, raccroche_par = excluded.raccroche_par
           returning id""",
        (hotel_id, cx["id"], uid, debut, row.get("time"), row.get("call_type") or basic.get("call_type"),
         None if _interne(row, basic) or renvoye else securite.empreinte_numero(_externe(row)),
         None if _sortant(row, basic) else numero(row.get("call_to"), row.get("call_to_number")), yeastar.did(row),
         row.get("last_status") or basic.get("last_status"),
         entier(row.get("segments")) or len((detail or {}).get("timeline") or []) or None,
         entier(row.get("call_duration")), entier(row.get("routing_duration")),
         entier(row.get("handling_duration")),
         entier(basic.get("ivr_duration") if basic.get("ivr_duration") is not None else row.get("ivr_duration")),
         basic.get("disconnected_by") or row.get("disconnected_by"), renvoye)).fetchone()["id"]
    # Numéro classé par l'équipe (chambres, équipe, partenaire, relais) : la catégorie suit chaque nouvel appel ;
    # un relais arrivé par une ligne « sur place » (file IA Chambre) compte comme un appel des chambres.
    conn.execute(f"""update appels a set categorie = {correspondants.CATEGORIE_APPEL} from correspondants k
                      where a.id = %s and k.hotel_id = a.hotel_id and k.empreinte = a.origine_empreinte""", (appel_id,))
    timeline = sorted((detail or {}).get("timeline") or [], key=lambda l: entier(l.get("leg")) or 0)
    decroche = False
    sorties = []
    for i, leg in enumerate(timeline, start=1):
        n = entier(leg.get("leg")) or i
        vers_num = numero(leg.get("call_to"), leg.get("call_to_number"))
        poste_id, service_id, genre = _poste(conn, cx, hotel_id, vers_num, leg.get("call_to"))
        interne = poste_id is not None
        messagerie = est_messagerie(leg)
        conv = entier(leg.get("talk_duration")) or 0
        # Un menu vocal « décroche » (voix automatique) : ce n'est pas une personne.
        humain = str(leg.get("status", "")).upper() == "ANSWERED" and conv > 0 and not messagerie and genre != "menu"
        decroche = decroche or humain
        # Les numéros externes ne sont jamais gardés en clair dans les étapes.
        de_num = numero(leg.get("call_from"), leg.get("call_from_number"))
        de = de_num if de_num in (None, "") or re.fullmatch(r"\d{2,6}", de_num) else "externe"
        vers = vers_num if interne or not vers_num or re.fullmatch(r"\d{2,6}", vers_num) else "externe"
        etape = conn.execute(
            """insert into etapes (appel_id, numero, heure, de, vers, vers_numero, poste_id, service_id, statut,
                                   sonnerie_s, conversation_s, attente_s, messagerie, decroche_humain)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               on conflict (appel_id, numero) do update set statut = excluded.statut,
                 sonnerie_s = excluded.sonnerie_s, conversation_s = excluded.conversation_s,
                 attente_s = excluded.attente_s, messagerie = excluded.messagerie,
                 decroche_humain = excluded.decroche_humain, poste_id = excluded.poste_id,
                 service_id = excluded.service_id
               returning id""",
            (appel_id, n, leg.get("time"), de, vers, vers, poste_id, service_id, leg.get("status"),
             entier(leg.get("ring_duration")), conv, entier(leg.get("hold_duration")), messagerie, humain)).fetchone()
        if vers == "externe":
            sorties.append((etape["id"], vers_num))
        # Événements de l'étape (transfert, mise en attente, entrée en file…), sans numéro externe
        for k, ev in enumerate(_evenements(leg)[:50], start=1):
            conn.execute("insert into evenements (etape_id, numero, heure, type, nom, contenu) values (%s,%s,%s,%s,%s,%s) "
                         "on conflict (etape_id, numero) do update set type = excluded.type, nom = excluded.nom, "
                         "contenu = excluded.contenu, heure = excluded.heure",
                         (etape["id"], k, str(ev.get("event_time") if ev.get("event_time") is not None else ev.get("event_ts") or "")[:40] or None,
                          str(ev.get("event_type") or "")[:60] or None, _anonyme(ev.get("event_name"))[:120] if ev.get("event_name") else None,
                          (_anonyme(ev.get("event_content")) or "")[:500] or None))
    garder_numero(conn, hotel_id, appel_id, row, decroche)
    garder_numeros_etapes(conn, hotel_id, appel_id, row, sorties)
    return appel_id


# ----------------------------------------------------------------- collecte
def collecter(cx: dict) -> dict:
    res = {"nouveaux": 0, "ignores": 0, "erreur": None}
    debut = time.time()
    try:
        c = client(cx)
        with db.proprio() as conn:
            numeros, postes = _tables(conn, cx)
        if not cx["hotel_id"] and not numeros and not postes:
            return res                                   # PBX mutualisé sans attribution : rien à prendre
        frontiere, nouvelle = cx["frontiere"], None
        # Premier passage : seulement les 30 derniers jours. Plus loin, c'est l'import de l'historique (historique.py).
        limite = None if frontiere else (time.strftime("%Y%m%d%H%M%S",
                                                       time.localtime(time.time() - config.HISTORIQUE_JOURS * 86400)))
        for page in range(1, MAX_PAGES + 1):
            corps = c.requete("/openapi/v2.0/cdr/list", page=page, page_size=PAGE, sort_by="time", order_by="desc")
            rows = [r for r in corps.get("data", []) if r.get("uid")]
            if page == 1 and rows:
                nouvelle = max(r["uid"] for r in rows)
            uids = [r["uid"] for r in rows]
            with db.proprio() as conn:
                connus = {r["uid"] for r in conn.execute(
                    "select uid from appels where connexion_id = %s and uid = any(%s)", (cx["id"], uids))}
            for row in rows:
                if row["uid"] in connus or (frontiere and row["uid"] <= frontiere) or (limite and row["uid"] < limite):
                    continue
                detail = c.requete("/openapi/v2.0/cdr/detail", uid=row["uid"]).get("data")
                hotel_id = hotel_de_l_appel(cx, row, detail, numeros, postes)
                if not hotel_id:
                    res["ignores"] += 1
                    continue
                with db.proprio() as conn:
                    if tout_exclu(conn, cx, hotel_id, row, detail):
                        res["ignores"] += 1
                        continue
                    enregistrer_appel(conn, cx, hotel_id, row, detail)
                res["nouveaux"] += 1
            if (frontiere and any(u <= frontiere for u in uids)) or (limite and any(u < limite for u in uids)) \
                    or len(rows) < PAGE:
                break
        if nouvelle and (frontiere is None or nouvelle > frontiere):
            with db.proprio() as conn:
                conn.execute("update pbx_connexions set frontiere = %s where id = %s", (nouvelle, cx["id"]))
    except Exception as e:                               # noqa: BLE001 — journalisé et stocké
        tech = getattr(e, "technique", None)
        res["erreur"] = (str(e) + (f" [détail : {tech}]" if tech else ""))[:600]
        log.warning("Collecte connexion %s : %s", cx["id"], e)
    with db.proprio() as conn:
        precedente = conn.execute("select erreur from collectes where connexion_id = %s order by id desc limit 1",
                                  (cx["id"],)).fetchone()
        if res["erreur"] and (precedente is None or not precedente["erreur"]):     # passage en erreur : on prévient
            for h in conn.execute("select id from hotels where id = %s union select hotel_id from postes "
                                  "where connexion_id = %s and valable_au is null union select hotel_id from numeros "
                                  "where connexion_id = %s", (cx["hotel_id"], cx["id"], cx["id"])).fetchall():
                notifications.pour_organisation(
                    conn, h["id"], "La connexion au standard ne répond plus",
                    "Les nouveaux appels ne sont pas récupérés. Testez la connexion ou prévenez votre prestataire.",
                    f"/h/{h['id']}/integration", roles=("administration", "integration"))
        elif not res["erreur"] and precedente and precedente["erreur"]:
            for h in conn.execute("select id from hotels where id = %s union select hotel_id from postes "
                                  "where connexion_id = %s and valable_au is null", (cx["hotel_id"], cx["id"])).fetchall():
                notifications.pour_organisation(conn, h["id"], "La connexion au standard fonctionne de nouveau",
                                                "Les appels sont de nouveau récupérés.", f"/h/{h['id']}/integration",
                                                roles=("administration", "integration"))
        conn.execute("insert into collectes (connexion_id, debut, fin, nouveaux, audios, erreur) "
                     "values (%s, to_timestamp(%s), now(), %s, 0, %s)",
                     (cx["id"], debut, res["nouveaux"], res["erreur"]))
    return res


def tour():
    with db.proprio() as conn:
        for h in conn.execute("select distinct hotel_id from numeros").fetchall():
            if marquer_renvois(conn, h["hotel_id"]):
                log.info("Organisation %s : appels renvoyés avec son propre numéro repérés.", h["hotel_id"])
        connexions = conn.execute("select * from pbx_connexions where connecte_le is not null "
                                  "and secret_chiffre is not null and archive_le is null").fetchall()
    for cx in connexions:
        r = collecter(cx)
        if r["nouveaux"] or r["erreur"]:
            log.info("Connexion %s : +%s appel(s), %s ignoré(s)%s", cx["id"], r["nouveaux"], r["ignores"],
                     f", erreur : {r['erreur']}" if r["erreur"] else "")


def precalculer():
    """Pré-calcule le tableau de bord (filtres par défaut) de chaque hôtel qui a des appels."""
    import stats
    from psycopg.types.json import Jsonb
    with db.proprio() as conn:
        hotels = [r["hotel_id"] for r in conn.execute("select distinct hotel_id from appels")]
    for hid in hotels:
        try:
            with db.proprio() as conn:
                for periode in stats.PERIODES:
                    v = stats.calculer(conn, hid, periode)
                    conn.execute("insert into stats_cache (hotel_id, cle, valeur, calcule_le) values (%s, %s, %s, now()) "
                                 "on conflict (hotel_id, cle) do update set valeur = excluded.valeur, calcule_le = now()",
                                 (hid, periode, Jsonb(v)))
        except Exception:                                # noqa: BLE001
            log.exception("Pré-calcul du tableau de bord en échec (hôtel %s)", hid)


def alertes_intervalle() -> int:
    import alertes
    return alertes.INTERVALLE - 5


def boucle(arret: threading.Event):
    dernier_calcul = derniere_conservation = derniere_alerte = 0.0
    while not arret.is_set():
        try:
            tour()
        except Exception:                                # noqa: BLE001
            log.exception("Tour de collecte en échec")
        try:
            import historique
            historique.avancer()
        except Exception:                                # noqa: BLE001
            log.exception("Import de l'historique en échec")
        try:
            import rapports_yeastar
            rapports_yeastar.configuration_du_jour()
            r = rapports_yeastar.passage()
            if r["lignes"] or r["erreurs"]:
                log.info("Rapports files d'attente et menu vocal : %s", r)
        except Exception:                                # noqa: BLE001
            log.exception("Rapports Yeastar en échec")
        try:
            import audio
            r = audio.passage()
            if any(r.values()):
                log.info("Analyse des conversations : %s récupérée(s), %s traitée(s), %s sans enregistrement, "
                         "%s en échec, %s abandonnée(s)", r["recuperes"], r["traites"], r["absents"], r["erreurs"],
                         r["expires"])
        except Exception:                                # noqa: BLE001
            log.exception("Analyse des conversations en échec")
        try:
            import suivi
            r = suivi.passage()                      # demandes à suivre : nouvelles extractions, rappels, états
            if r["decisions"] or r["integres"]:
                log.info("Suivi des demandes : %s", r)
        except Exception:                                # noqa: BLE001
            log.exception("Suivi des demandes en échec")
        try:
            import comptes_rendus
            n = comptes_rendus.echeances()
            if n:
                log.info("Comptes rendus automatiques : %s envoyé(s)", n)
        except Exception:                                # noqa: BLE001
            log.exception("Comptes rendus automatiques en échec")
        if time.time() - derniere_alerte >= alertes_intervalle():      # alertes : toutes les 10 minutes
            try:
                import alertes
                r = alertes.passage()
                if r["ouvertes"] or r["resolues"]:
                    log.info("Alertes : %s", r)
            except Exception:                                # noqa: BLE001
                log.exception("Alertes en échec")
            derniere_alerte = time.time()
        if time.time() - derniere_conservation >= 3600:      # rappels et suppressions des données, une fois par heure
            try:
                import conservation
                r = conservation.passage()
                if any(r.values()):
                    log.info("Conservation des données : %s", r)
            except Exception:                                # noqa: BLE001
                log.exception("Conservation des données en échec")
            try:
                import calendrier
                calendrier.mettre_a_jour()            # vacances scolaires et jours fériés, relus chaque semaine
            except Exception:                                # noqa: BLE001
                log.exception("Calendrier des vacances en échec")
            try:
                import audio
                audio.mesurer_standards()             # remplissage des enregistrements sur chaque standard
            except Exception:                                # noqa: BLE001
                log.exception("Mesure du remplissage des enregistrements en échec")
            try:
                import surveillance
                r = surveillance.passage()
                if r["signalements"]:
                    log.info("Surveillance de l'analyse : %s", r)
            except Exception:                                # noqa: BLE001
                log.exception("Surveillance de l'analyse en échec")
            derniere_conservation = time.time()
        if time.time() - dernier_calcul >= config.STATS_INTERVALLE - 5:
            precalculer()
            dernier_calcul = time.time()
        _reveil.wait(config.COLLECTE_INTERVALLE)
        _reveil.clear()
