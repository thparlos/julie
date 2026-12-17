"""Organisation du standard Yeastar : postes, files d'attente, groupes d'appel, menus vocaux et routes entrantes.

Lue à l'étape « Téléphones » de l'intégration et une fois par jour par la collecte. Sert à :
  - suivre les files, groupes et menus comme des téléphones (même table `postes`, colonne `genre`), pour que les
    appels qui y passent soient comptés dans le bon service ;
  - rattacher tout seul une file ou un groupe au service de ses membres quand ils sont tous du même service ;
  - savoir quel numéro composé (SDA) arrive sur quel poste, file, groupe ou menu (routes entrantes) ;
  - traduire les touches du menu vocal en destinations lisibles (« 2 → File Réservations »).
On ne lit ni les contacts, ni les messageries vocales, ni les réglages système : inutiles aux statistiques.
"""
import logging
import re

from psycopg.types.json import Jsonb

import telephones as tel
import yeastar

log = logging.getLogger("julie.structure")
GENRES = {"poste": "Poste", "file": "File d'attente", "groupe": "Groupe d'appel", "menu": "Menu vocal"}
DEST_GENRE = {"extension": "poste", "ext_vm": "poste", "queue": "file", "ring_group": "groupe", "ivr": "menu"}
DEST_AUTRES = {"end_call": "Fin d'appel", "external_num": "Numéro externe", "group_vm": "Messagerie de groupe",
               "play_greeting": "Message d'accueil", "play_prompt": "Message enregistré", "conference": "Conférence",
               "call_flow": "Scénario d'appel", "ai_receptionist": "Accueil IA", "fax_to_email": "Fax",
               "disabled": "Désactivée", "inroute": "Autre route entrante", "outroute": "Route sortante",
               "pattern_to_ext": "Poste selon le numéro", "range_to_ext": "Poste selon le numéro",
               "pattern_to_ext_list": "Poste selon le numéro", "send_sms": "SMS"}
TOUCHES = [str(i) for i in range(10)] + ["star", "hash"]


def _num(v) -> str | None:
    m = re.search(r"\d{2,7}", str(v or ""))
    return m.group(0) if m else None


def _nom(objet: dict) -> str:
    return str(objet.get("name") or objet.get("caller_id_name") or "").strip()


# ----------------------------------------------------------------- lecture
def lire(client) -> dict:
    """Toute l'organisation du standard. Une partie illisible (droit manquant…) est notée dans `erreurs`."""
    cfg = {"postes": [], "files": [], "groupes": [], "menus": [], "routes": [], "erreurs": []}
    for cle, methode in (("postes", "postes_details"), ("files", "files"), ("groupes", "groupes"),
                         ("menus", "menus"), ("routes", "routes")):
        try:
            cfg[cle] = getattr(client, methode)()
        except yeastar.ErreurYeastar as e:
            cfg["erreurs"].append(f"{cle} : {e}")
        except AttributeError:            # client simulé sans cette méthode
            pass
    return interpreter(cfg)


def interpreter(cfg: dict) -> dict:
    """Réponses brutes de Yeastar → objets lisibles {numero, nom, genre, membres, touches, numeros_entrants}."""
    ids = {g: {} for g in ("poste", "file", "groupe", "menu")}
    nums = {g: set() for g in ids}
    for g, cle in (("poste", "postes"), ("file", "files"), ("groupe", "groupes"), ("menu", "menus")):
        for o in cfg.get(cle) or []:
            n = str(o.get("numero") or o.get("number") or "").strip()
            if n:
                nums[g].add(n)
                if o.get("id") is not None:
                    ids[g][str(o["id"])] = n

    def membres(liste) -> list[str]:
        res = []
        for m in liste or []:
            candidats = [m.get(k) for k in ("text", "text2", "number", "value", "num")] if isinstance(m, dict) else [m]
            trouve = next((n for n in (_num(c) for c in candidats) if n in nums["poste"]), None)
            if not trouve and isinstance(m, dict):
                trouve = ids["poste"].get(str(m.get("value") or m.get("id") or ""))
            if trouve and trouve not in res:
                res.append(trouve)
        return res

    def destination(genre, valeur, prefixe=None) -> dict | None:
        if not genre:
            return None
        g = DEST_GENRE.get(str(genre))
        numero = None
        if g:
            v = str(valeur or "")
            n = _num(v)
            if n and n in nums[g]:
                numero = n
            elif v.strip() in ids[g]:
                numero = ids[g][v.strip()]
            elif n and n in ids[g]:
                numero = ids[g][n]
            libelle = f"{GENRES[g]} {numero}" if numero else GENRES[g]
            if str(genre) == "ext_vm":
                libelle = f"Messagerie du poste {numero}" if numero else "Messagerie d'un poste"
        else:
            libelle = DEST_AUTRES.get(str(genre), str(genre))
        return {"genre": g or str(genre), "numero": numero, "libelle": libelle}

    objets = []
    for p in cfg.get("postes") or []:
        n = str(p.get("numero") or p.get("number") or "")
        if n:
            objets.append({"numero": n, "nom": p.get("nom") or _nom(p), "genre": "poste", "yeastar_id": p.get("id"),
                           "membres": [], "touches": None})
    for f in cfg.get("files") or []:
        if f.get("number"):
            objets.append({"numero": str(f["number"]), "nom": _nom(f), "genre": "file", "yeastar_id": f.get("id"),
                           "membres": membres((f.get("static_agent_list") or []) + (f.get("dynamic_agent_list") or [])),
                           "touches": None})
    for g in cfg.get("groupes") or []:
        if g.get("number"):
            listes = [v for k, v in g.items() if "member" in k and isinstance(v, list)]
            objets.append({"numero": str(g["number"]), "nom": _nom(g), "genre": "groupe", "yeastar_id": g.get("id"),
                           "membres": membres([m for liste in listes for m in liste]), "touches": None})
    for m in cfg.get("menus") or []:
        if m.get("number"):
            touches = {}
            for t in TOUCHES:
                d = destination(m.get(f"press{t}_dest") or m.get(f"press_{t}_dest"),
                                m.get(f"press{t}_dest_value") or m.get(f"press_{t}_dest_value"))
                if d and d["genre"] != "disabled":
                    touches[{"star": "*", "hash": "#"}.get(t, t)] = d
            objets.append({"numero": str(m["number"]), "nom": _nom(m), "genre": "menu", "yeastar_id": m.get("id"),
                           "membres": [], "touches": touches or None})

    routes = []
    for r in cfg.get("routes") or []:
        motifs = [str(x.get("did_pattern")) for x in (r.get("did_pattern_list") or []) + (r.get("did_pattern_to_ext_list") or [])
                  if isinstance(x, dict) and x.get("did_pattern")]
        if r.get("did_to_ext_start") and r.get("did_to_ext_end"):
            motifs.append(f"{r['did_to_ext_start']}-{r['did_to_ext_end']}")
        horaires = r.get("time_condition") not in (None, "", "disabled") or r.get("enb_time_condition") in (1, "1")
        principale = (destination(r.get("business_hours_destination"), r.get("business_hours_destination_value"))
                      if horaires and r.get("business_hours_destination") else None) \
            or destination(r.get("def_dest") or r.get("default_destination"),
                           r.get("def_dest_value") or r.get("default_desination_value") or r.get("default_destination_value"))
        routes.append({"yeastar_id": r.get("id"), "nom": _nom(r), "numeros": motifs, "destination": principale,
                       "hors_heures": destination(r.get("outside_business_hours_destination"),
                                                  r.get("outside_business_hours_destination_value")) if horaires else None,
                       "feries": destination(r.get("holidays_hours_destination"),
                                             r.get("holidays_hours_destination_value")) if horaires else None})
    entrants = {}
    for r in routes:
        for d in (r["destination"], r["hors_heures"], r["feries"]):
            if d and d.get("numero"):
                liste = entrants.setdefault(d["numero"], [])
                liste += [m for m in r["numeros"] if m not in liste]
    for o in objets:
        o["numeros_entrants"] = entrants.get(o["numero"], [])
    return {"objets": objets, "routes": routes, "erreurs": cfg.get("erreurs") or []}


# ----------------------------------------------------------------- numéros entrants
def _regex(motif: str) -> re.Pattern | None:
    m = str(motif or "").strip()
    if not m:
        return None
    if re.fullmatch(r"\d+-\d+", m):
        return None
    m = m.lstrip("_+")
    out, i = "", 0
    while i < len(m):
        ch = m[i]
        if ch == "[":
            j = m.find("]", i)
            out += m[i:j + 1] if j > 0 else re.escape(ch)
            i = (j if j > 0 else i) + 1
            continue
        out += {"X": "[0-9]", "x": "[0-9]", "Z": "[1-9]", "z": "[1-9]", "N": "[2-9]", "n": "[2-9]",
                ".": "[0-9*#]+", "!": "[0-9*#]*"}.get(ch, re.escape(ch))
        i += 1
    try:
        return re.compile(out + "$")
    except re.error:
        return None


def correspond(motif: str, numero: str) -> bool:
    """Le numéro composé correspond-il au motif d'une route entrante ? (motifs Yeastar X, Z, N, [..], ., !)"""
    n = re.sub(r"[^\d*#]", "", str(numero or ""))
    if not n:
        return False
    m = str(motif or "").strip()
    if re.fullmatch(r"\d+-\d+", m):
        a, b = m.split("-")
        return len(a) == len(n) and int(a) <= int(n) <= int(b)
    rx = _regex(m)
    if not rx:
        return False
    if rx.match(n.lstrip("+")):
        return True
    chiffres = re.sub(r"\D", "", m)
    return len(chiffres) >= 9 and chiffres == m.lstrip("_+") and chiffres[-9:] == n[-9:]   # +33… / 0… / 33…


def route_du_numero(routes: list[dict], numero: str) -> dict | None:
    for r in routes:
        if any(correspond(m, numero) for m in r.get("numeros") or []):
            return r
    return None


# ----------------------------------------------------------------- enregistrement
def enregistrer(conn, cx: dict, cfg: dict) -> dict:
    """Met à jour les routes et les téléphones suivis de la connexion. Standard propre à une organisation :
    les files, groupes et menus apparaissent tout seuls (comme les nouveaux postes) ; standard mutualisé : seuls
    ceux qu'une organisation a cochés sont suivis. Renvoie {"ajoutes", "rattaches"}."""
    res = {"ajoutes": 0, "rattaches": 0, "retires": 0}
    vus = []
    for r in cfg["routes"]:
        if r.get("yeastar_id") is None:
            continue
        vus.append(int(r["yeastar_id"]))
        conn.execute("insert into routes_entrantes (connexion_id, yeastar_id, nom, numeros, destination, hors_heures, feries) "
                     "values (%s, %s, %s, %s, %s, %s, %s) on conflict (connexion_id, yeastar_id) do update set "
                     "nom = excluded.nom, numeros = excluded.numeros, destination = excluded.destination, "
                     "hors_heures = excluded.hors_heures, feries = excluded.feries, maj_le = now()",
                     (cx["id"], int(r["yeastar_id"]), r["nom"], r["numeros"], Jsonb(r["destination"]),
                      Jsonb(r["hors_heures"]), Jsonb(r["feries"])))
    if cfg["routes"] or not cfg["erreurs"]:
        conn.execute("delete from routes_entrantes where connexion_id = %s and not (yeastar_id = any(%s))", (cx["id"], vus))
    for o in cfg["objets"]:
        maj = conn.execute("update postes set genre = %s, membres = %s, touches = %s, numeros_entrants = %s, yeastar_id = %s, "
                           "nom_yeastar = coalesce(nullif(%s, ''), nom_yeastar) "
                           "where connexion_id = %s and numero = %s and valable_au is null returning id",
                           (o["genre"], o["membres"], Jsonb(o["touches"]), o["numeros_entrants"],
                            o.get("yeastar_id") if isinstance(o.get("yeastar_id"), int) else None, o["nom"],
                            cx["id"], o["numero"])).fetchall()
        if not maj and cx.get("hotel_id") and o["genre"] != "poste":
            sid = tel.service_pour(conn, cx["hotel_id"], tel.nom_par_defaut(o["numero"], o["nom"]))
            conn.execute("insert into postes (connexion_id, hotel_id, numero, nom_yeastar, service_id, detecte_le, genre, "
                         "membres, touches, numeros_entrants) values (%s, %s, %s, %s, %s, now(), %s, %s, %s, %s) "
                         "on conflict do nothing",
                         (cx["id"], cx["hotel_id"], o["numero"], o["nom"], sid, o["genre"], o["membres"],
                          Jsonb(o["touches"]), o["numeros_entrants"]))
            res["ajoutes"] += 1
    if not any(e.startswith("postes") for e in cfg["erreurs"]) and cfg["objets"]:
        standard = sorted({o["numero"] for o in cfg["objets"]})
        conn.execute("update pbx_connexions set numeros_standard = %s where id = %s", (standard, cx["id"]))
        if cx.get("hotel_id"):
            # numéros courts ajoutés automatiquement mais absents du standard (codes, numéros abrégés…) : retirés
            res["retires"] = conn.execute(
                "delete from postes where connexion_id = %s and valable_au is null and genre = 'poste' "
                "and yeastar_id is null and not (numero = any(%s))", (cx["id"], standard)).rowcount
    hotels = {r["hotel_id"] for r in conn.execute(
        "select distinct hotel_id from postes where connexion_id = %s and valable_au is null", (cx["id"],))}
    for hid in hotels:
        res["rattaches"] += rattacher_services(conn, hid)
    conn.execute("update pbx_connexions set config_maj_le = now(), config_erreur = %s where id = %s",
                 ("; ".join(cfg["erreurs"])[:500] or None, cx["id"]))
    return res


def rattacher_services(conn, hotel_id) -> int:
    """Une file ou un groupe qui porte encore son nom du standard prend le nom (service) de ses membres
    quand ils sont tous du même service : ses appels comptent alors avec ceux de ce service."""
    postes = conn.execute("select p.id, p.numero, p.genre, p.membres, p.nom_yeastar, p.exclu, s.nom service "
                          "from postes p left join services s on s.id = p.service_id "
                          "where p.hotel_id = %s and p.valable_au is null", (hotel_id,)).fetchall()
    par_num = {p["numero"]: p for p in postes if p["genre"] == "poste" and not p["exclu"]}
    noms = {}
    for p in postes:
        if p["genre"] not in ("file", "groupe") or not p["membres"]:
            continue
        if p["service"] and p["service"] != tel.nom_par_defaut(p["numero"], p["nom_yeastar"]):
            continue                         # nom choisi par l'organisation : on n'y touche pas
        services = {par_num[m]["service"] for m in p["membres"] if m in par_num and par_num[m]["service"]}
        if len(services) == 1:
            nom = services.pop()
            if nom != p["service"]:
                noms[p["id"]] = nom
    if noms:
        tel.appliquer_noms(conn, hotel_id, noms)
    return len(noms)


def synchroniser(conn_factory, cx: dict, client) -> dict:
    """Lit le standard puis enregistre. conn_factory : db.proprio."""
    cfg = lire(client)
    with conn_factory() as conn:
        res = enregistrer(conn, cx, cfg)
    return {**res, "cfg": cfg}
