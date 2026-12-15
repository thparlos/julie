"""Mise en page synthétique des comptes rendus, des analyses et des alertes (fpdf2, dessin vectoriel).

Une page quand tout va bien, deux quand il y a des points à surveiller, une pour une alerte :
verdict coloré en haut, réponse à la question posée, 4 chiffres avec leur fourchette habituelle, un graphique
seulement pour ce qui ne va pas, la liste de ce qui va bien et un seul conseil. Le détail complet reste en ligne.
"""
from fpdf import FPDF

from pdf_rapport import BLEU, ENCRE, GRIS, GRIS_CLAIR, LIGNE, ROUGE, VERT, RapportPDF, latin

BANDE = (232, 241, 240)
GRIS_BARRE = (185, 211, 208)
SPARK = (159, 185, 182)
ETATS = {   # fond, pastille, titre, bord de tuile
    "ok": ((226, 240, 238), VERT, (11, 79, 75), None),
    "info": ((231, 239, 250), BLEU, (23, 70, 140), None),
    "att": ((251, 240, 222), (194, 122, 23), (122, 74, 8), (236, 210, 166)),
    "ko": ((249, 227, 224), ROUGE, (140, 42, 33), (232, 180, 173)),
}


class SynthesePDF(RapportPDF):
    """Reprend les dessins de RapportPDF (graphiques choisis par l'analyste) avec un nouveau cadre."""

    def __init__(self, organisation: str, titre: str, sous_titre: str, url: str, pied_droite: str = "", cr=None):
        FPDF.__init__(self, format="A4")
        self.cr, self.figure = cr or {}, 0
        self.organisation, self.titre_doc, self.sous_titre, self.url = organisation, titre, sous_titre, url
        self.pied_droite = pied_droite
        self.set_margins(16, 14, 16)
        self.set_auto_page_break(True, margin=18)
        self.alias_nb_pages()
        self.set_title(latin(f"CallPlot - {organisation} - {titre}"))
        self.set_author("CallPlot")
        self.W = self.w - self.l_margin - self.r_margin

    # ------------------------------------------------------------ cadre
    def header(self):
        x, y = self.l_margin, 11
        self.set_fill_color(*VERT)
        self.rect(x, y, 6, 6, style="F", round_corners=True, corner_radius=1.5)
        self.set_draw_color(255, 255, 255)
        self.set_line_width(0.55)
        k = 6 / 24
        self.polyline([(x + a * k, y + b * k) for a, b in [(5, 17), (10, 11), (13, 14), (19, 6)]])
        self.set_xy(x + 8, y + 0.4)
        self.set_font("Helvetica", "B", 10.5)
        self.set_text_color(*VERT)
        self.cell(30, 5.2, "CallPlot")
        self.set_xy(x, y - 1.2)
        self.set_font("Helvetica", "B", 8.5)
        self.set_text_color(*ENCRE)
        droite = latin(self.organisation)
        suite = latin(f" · {self.titre_doc}")
        self.set_font("Helvetica", "", 8.5)
        ls = self.get_string_width(suite)
        self.set_font("Helvetica", "B", 8.5)
        lo = self.get_string_width(droite)
        self.set_x(self.l_margin + self.W - ls - lo)
        self.cell(lo, 4.4, droite)
        self.set_font("Helvetica", "", 8.5)
        self.set_text_color(*GRIS)
        self.cell(ls, 4.4, suite)
        self.set_xy(x, y + 3.4)
        self.cell(self.W, 4.4, latin(self.sous_titre), align="R")
        self.set_draw_color(*LIGNE)
        self.set_line_width(0.25)
        self.line(self.l_margin, 21.5, self.w - self.r_margin, 21.5)
        self.set_y(27)

    def footer(self):
        self.set_y(-12)
        self.set_draw_color(238, 241, 240)
        self.set_line_width(0.2)
        self.line(self.l_margin, self.get_y() - 1.5, self.w - self.r_margin, self.get_y() - 1.5)
        self.set_font("Helvetica", "", 7.2)
        self.set_text_color(138, 147, 145)
        self.cell(self.W / 2, 4, latin("Données anonymisées · " + self.url.replace("https://", "")))
        droite = self.pied_droite + (f" · page {self.page_no()} / {{nb}}" if self.page_no() > 1 else "")
        self.cell(self.W / 2, 4, latin(droite.strip(" ·")), align="R")

    def place(self, h):
        if self.get_y() + h > self.h - self.b_margin:
            self.add_page()

    def lignes(self, texte, largeur, taille, style=""):
        self.set_font("Helvetica", style, taille)
        return max(1, len(self.multi_cell(largeur, 1, latin(texte), dry_run=True, output="LINES")))

    # ------------------------------------------------------------ éléments
    def icone(self, cx, cy, r, etat, symbole=None):
        """Rond coloré avec une coche (ok) ou un point d'exclamation (att, ko)."""
        fond = ETATS[etat][1]
        self.set_fill_color(*fond)
        self.ellipse(cx - r, cy - r, 2 * r, 2 * r, style="F")
        self.set_draw_color(255, 255, 255)
        self.set_text_color(255, 255, 255)
        symbole = symbole or ("v" if etat == "ok" else "!")
        if symbole == "v":
            self.set_line_width(r * 0.22)
            self.polyline([(cx - r * 0.42, cy + r * 0.02), (cx - r * 0.1, cy + r * 0.34), (cx + r * 0.45, cy - r * 0.3)])
        elif symbole == ">":
            self.set_line_width(r * 0.2)
            self.line(cx - r * 0.45, cy, cx + r * 0.4, cy)
            self.polyline([(cx + r * 0.05, cy - r * 0.38), (cx + r * 0.42, cy), (cx + r * 0.05, cy + r * 0.38)])
        else:
            self.set_font("Helvetica", "B", r * 4.2)
            self.set_xy(cx - r, cy - r)
            self.cell(2 * r, 2 * r, symbole, align="C")
        self.set_text_color(*ENCRE)

    def verdict(self, niveau, titre, texte):
        fond, _, couleur_titre, _ = ETATS.get(niveau, ETATS["ok"])
        lt = self.lignes(titre, self.W - 30, 17, "B")
        lx = self.lignes(texte, self.W - 30, 10.2)
        h = 10 + lt * 7.4 + 1.5 + lx * 5.2 + 4
        self.place(h + 6)
        x, y = self.l_margin, self.get_y()
        self.set_fill_color(*fond)
        self.rect(x, y, self.W, h, style="F", round_corners=True, corner_radius=4)
        self.icone(x + 11, y + 11.5, 5.2, niveau if niveau in ETATS else "ok")
        self.set_xy(x + 22, y + 7)
        self.set_font("Helvetica", "B", 17)
        self.set_text_color(*couleur_titre)
        self.multi_cell(self.W - 30, 7.4, latin(titre), new_x="LEFT", new_y="NEXT")
        self.ln(1.5)
        self.set_x(x + 22)
        self.set_font("Helvetica", "", 10.2)
        self.set_text_color(43, 52, 51)
        self.multi_cell(self.W - 30, 5.2, latin(texte), new_x="LMARGIN", new_y="NEXT")
        self.set_y(y + h + 6)
        self.set_text_color(*ENCRE)

    def question(self, demande, reponse, precisions=()):
        lq = self.lignes(f"Votre question : « {demande} »", self.W - 6, 8.6, "I")
        lr = self.lignes(reponse, self.W - 6, 10.4)
        h = lq * 4.4 + 2 + lr * 5.4 + len(precisions) * 4.4
        self.place(min(h, 80) + 6)
        x, y = self.l_margin, self.get_y()
        self.set_xy(x + 5, y)
        self.set_font("Helvetica", "I", 8.6)
        self.set_text_color(*GRIS)
        self.multi_cell(self.W - 6, 4.4, latin(f"Votre question : « {demande} »"), new_x="LEFT", new_y="NEXT")
        for p in precisions:
            self.multi_cell(self.W - 6, 4.4, latin(f"Précision : « {p[:200]} »"), new_x="LEFT", new_y="NEXT")
        self.ln(1.6)
        self.set_font("Helvetica", "", 10.4)
        self.set_text_color(*ENCRE)
        self.multi_cell(self.W - 6, 5.4, latin(reponse), new_x="LMARGIN", new_y="NEXT")
        y2 = self.get_y()
        self.set_fill_color(*VERT)
        self.rect(x, y, 0.9, y2 - y, style="F")
        self.ln(6)

    def spark(self, x, y, w, h, valeurs, bande, etat):
        pts = [(i, v) for i, v in enumerate(valeurs) if v is not None]
        if len(pts) < 2:
            return
        tout = [v for _, v in pts] + (list(bande) if bande else [])
        lo, hi = min(tout), max(tout)
        pad = (hi - lo) * 0.15 or 1
        lo, hi = lo - pad, hi + pad
        n = len(valeurs)
        X = lambda i: x + 1 + i * (w - 3) / max(n - 1, 1)
        Y = lambda v: y + h - (v - lo) / (hi - lo) * h
        if bande:
            self.set_fill_color(*BANDE)
            self.rect(x, Y(bande[1]), w, max(Y(bande[0]) - Y(bande[1]), 0.6), style="F")
        self.set_draw_color(*SPARK)
        self.set_line_width(0.45)
        self.polyline([(X(i), Y(v)) for i, v in pts])
        i, v = pts[-1]
        self.set_fill_color(*{"ok": VERT, "info": VERT, "att": ETATS["att"][1], "ko": ROUGE}[etat])
        self.set_draw_color(255, 255, 255)
        self.set_line_width(0.35)
        self.ellipse(X(i) - 1.1, Y(v) - 1.1, 2.2, 2.2, style="FD")

    def pastille(self, x_droite, y, etat, texte):
        fond = {"ok": (211, 233, 230), "info": (219, 232, 250), "att": (246, 224, 187), "ko": (243, 205, 200)}[etat]
        encre = ETATS[etat][2]
        self.set_font("Helvetica", "B", 6.4)
        t = latin(texte)
        w = (self.get_string_width(t) + 6.2) if t else 5.2
        self.set_fill_color(*fond)
        self.rect(x_droite - w, y, w, 4.2, style="F", round_corners=True, corner_radius=2.1)
        cx = x_droite - w + 2.6
        self.set_draw_color(*encre)
        self.set_line_width(0.3)
        if etat in ("ok", "info"):
            self.polyline([(cx - 1, y + 2.1), (cx - 0.3, y + 2.8), (cx + 0.9, y + 1.4)])
        else:
            self.set_text_color(*encre)
            self.set_xy(cx - 1.2, y)
            self.cell(2.4, 4.2, "!" if etat == "att" else "!", align="C")
        if t:
            self.set_text_color(*encre)
            self.set_xy(cx + 1.4, y)
            self.cell(w - 4, 4.2, t)
        self.set_text_color(*ENCRE)

    def tuiles(self, indicateurs):
        n = len(indicateurs)
        gap = 3.5
        w = (self.W - gap * (n - 1)) / n
        h = 31 if any(t.get("serie") for t in indicateurs) else 22
        self.place(h + 6)
        y = self.get_y()
        for k, t in enumerate(indicateurs):
            x = self.l_margin + k * (w + gap)
            etat = t.get("etat") or "ok"
            fond = {"att": (253, 246, 234), "ko": (253, 241, 239)}.get(etat, GRIS_CLAIR)
            self.set_fill_color(*fond)
            bord = ETATS.get(etat, ETATS["ok"])[3]
            if bord:
                self.set_draw_color(*bord)
                self.set_line_width(0.4)
            self.rect(x, y, w, h, style="FD" if bord else "F", round_corners=True, corner_radius=2.6)
            self.set_xy(x + 3.2, y + 2.6)
            self.set_font("Helvetica", "", 7.6)
            self.set_text_color(*GRIS)
            self.cell(w - 18, 4, latin(t["nom"]))
            if etat != "info":
                self.pastille(x + w - 2.6, y + 2.5, etat, "" if etat == "ok" else t.get("pastille") or "")
            self.set_xy(x + 3.2, y + 7.6)
            self.set_font("Helvetica", "B", 15)
            self.set_text_color(*ENCRE)
            self.cell(w - 6, 7, latin(t["texte"]))
            self.set_xy(x + 3.2, y + 15)
            self.set_font("Helvetica", "", 6.9)
            self.set_text_color(*GRIS)
            self.cell(w - 6, 3.6, latin(t.get("habituel") or ""))
            if t.get("serie"):
                self.spark(x + 3.2, y + 20.5, w - 6.4, 7.5, t["serie"], t.get("bande"), etat)
        self.set_y(y + h + 6)
        self.set_text_color(*ENCRE)

    # ------------------------------------------------------------ graphiques
    def g_periodes(self, x, y, w, h, g, etat="att"):
        """Courbe par période avec la fourchette habituelle et l'objectif ; la dernière valeur mise en avant."""
        vals, labels, bande, obj, unite = g["valeurs"], g["labels"], g.get("bande"), g.get("objectif"), g.get("unite") or ""
        connus = [v for v in vals if v is not None]
        if not connus:
            return
        tout = connus + (list(bande) if bande else []) + ([obj] if obj is not None else [])
        lo, hi = min(tout), max(tout)
        if unite == "%":
            pas = 5 if hi - lo <= 30 else 10 if hi - lo <= 60 else 20
            lo, hi = max(0, (lo // pas) * pas - (pas if lo % pas == 0 else 0)), min(100, -(-hi // pas) * pas)
            if hi - lo < 2 * pas:
                lo = max(0, hi - 2 * pas)
        else:
            pas = max(1, round((hi - lo) / 4 + 0.5)) if hi > lo else max(1, round(hi / 4 + 0.5))
            lo = 0 if unite in ("", "s") else lo
            hi = -(-hi // pas) * pas + (pas if hi % pas == 0 else 0)
        L, R = x + 11, x + w - 20
        Y = lambda v: y + h - (v - lo) / ((hi - lo) or 1) * h
        n = len(vals)
        X = lambda i: L + 4 + i * (R - L - 8) / max(n - 1, 1)
        self.set_font("Helvetica", "", 6.8)
        self.set_line_width(0.2)
        g_ = lo
        while g_ <= hi + 1e-9:
            self.set_draw_color(232, 236, 236)
            self.line(L, Y(g_), R, Y(g_))
            self.set_text_color(*GRIS)
            self.set_xy(x - 2, Y(g_) - 1.8)
            self.cell(12, 3.6, f"{round(g_)}{' ' + unite if unite else ''}", align="R")
            g_ += pas
        if bande:
            self.set_fill_color(*BANDE)
            self.rect(L, Y(bande[1]), R - L, max(Y(bande[0]) - Y(bande[1]), 0.6), style="F")
            self.set_text_color(95, 143, 138)
            self.set_xy(R + 1.5, Y(bande[1]) - 3.6)
            self.cell(20, 3.4, "habituel")
        if obj is not None:
            self.set_draw_color(*ENCRE)
            self.set_line_width(0.3)
            self.set_dash_pattern(dash=1.2, gap=0.9)
            self.line(L, Y(obj), R, Y(obj))
            self.set_dash_pattern()
            self.set_text_color(*ENCRE)
            self.set_xy(R + 1.5, Y(obj) - 1.7)
            self.cell(20, 3.4, latin(f"objectif {obj} {unite}"))
        pts = [(i, v) for i, v in enumerate(vals) if v is not None]
        self.set_draw_color(*VERT)
        self.set_line_width(0.6)
        if len(pts) > 1:
            self.polyline([(X(i), Y(v)) for i, v in pts])
        couleur = {"ko": ROUGE, "att": ETATS["att"][1]}.get(etat, VERT)
        for i, v in pts:
            dernier = i == n - 1
            self.set_fill_color(*(couleur if dernier else VERT))
            self.set_draw_color(255, 255, 255)
            self.set_line_width(0.4)
            r = 1.5 if dernier else 0.95
            self.ellipse(X(i) - r, Y(v) - r, 2 * r, 2 * r, style="FD")
            if dernier:
                self.set_font("Helvetica", "B", 8)
                self.set_text_color(*couleur)
                self.set_xy(X(i) - 22, Y(v) + 1.6)
                self.cell(20, 4, latin(f"{v} {unite}".strip()), align="R")
        self.set_font("Helvetica", "", 6.8)
        for i, lab in enumerate(labels):
            dernier = i == n - 1
            self.set_font("Helvetica", "B" if dernier else "", 6.8)
            self.set_text_color(*(ENCRE if dernier else GRIS))
            self.set_xy(X(i) - 9, y + h + 1.2)
            self.cell(18, 3.6, latin(lab), align="C")
        self.set_text_color(*ENCRE)

    def g_heures_hab(self, x, y, w, h, g):
        """Barres heure par heure : en rouge les heures au-dessus de l'habitude, trait noir = habitude."""
        vals, hab, labels, surl = g["valeurs"], g.get("habitude") or [], g["labels"], set(g.get("surligne") or [])
        vmax = max(vals + hab + [1]) * 1.18
        pas = 1 if vmax <= 5 else 2 if vmax <= 10 else 5 if vmax <= 25 else 10 if vmax <= 50 else 20 if vmax <= 100 else 50
        vmax = -(-vmax // pas) * pas
        L = x + 7
        bw = (x + w - L) / max(len(vals), 1)
        Y = lambda v: y + h - v / vmax * h
        self.set_font("Helvetica", "", 6.8)
        self.set_line_width(0.2)
        v = 0
        while v <= vmax + 1e-9:
            self.set_draw_color(232, 236, 236)
            self.line(L, Y(v), x + w, Y(v))
            self.set_text_color(*GRIS)
            self.set_xy(x - 4, Y(v) - 1.8)
            self.cell(10, 3.6, str(round(v)), align="R")
            v += pas
        for i, val in enumerate(vals):
            fort = i in surl
            bx, bwi = L + i * bw + bw * 0.18, bw * 0.64
            if val:
                self.set_fill_color(*(ROUGE if fort else GRIS_BARRE))
                self.rect(bx, Y(val), bwi, y + h - Y(val), style="F", round_corners=("TOP_LEFT", "TOP_RIGHT"),
                          corner_radius=0.8)
            if i < len(hab) and hab[i] is not None:
                self.set_draw_color(*ENCRE)
                self.set_line_width(0.45)
                self.line(bx - 0.6, Y(hab[i]), bx + bwi + 0.6, Y(hab[i]))
            if fort:
                self.set_font("Helvetica", "B", 7)
                self.set_text_color(*ENCRE)
                self.set_xy(bx - 2, Y(val) - 4.2)
                self.cell(bwi + 4, 3.8, str(val), align="C")
            self.set_font("Helvetica", "B" if fort else "", 6.8)
            self.set_text_color(*(ENCRE if fort else GRIS))
            self.set_xy(L + i * bw, y + h + 1.2)
            self.cell(bw, 3.6, latin(labels[i]), align="C")
        self.set_text_color(*ENCRE)

    def legende(self, items):
        x, y = self.l_margin + 6, self.get_y()
        self.set_font("Helvetica", "", 7.6)
        for couleur, texte, trait in items:
            if trait:
                self.set_draw_color(*couleur)
                self.set_line_width(0.5)
                self.line(x, y + 2, x + 4.5, y + 2)
            else:
                self.set_fill_color(*couleur)
                self.rect(x, y + 0.6, 3, 3, style="F", round_corners=True, corner_radius=0.6)
            self.set_xy(x + (6 if trait else 4.4), y)
            self.set_text_color(*GRIS)
            t = latin(texte)
            self.cell(self.get_string_width(t) + 1, 4.2, t)
            x += (6 if trait else 4.4) + self.get_string_width(t) + 6
        self.set_y(y + 6)
        self.set_text_color(*ENCRE)

    def point(self, numero, p, cadre=True, compact=False):
        """Un problème : titre qui dit la conclusion, une phrase, et son graphique."""
        g = p.get("graphique")
        lt = self.lignes(p["titre"], self.W - 18, 11.5, "B")
        lx = self.lignes(p.get("texte") or "", self.W - 12, 9)
        hg = ({"periodes": 36, "heures": 36} if compact else {"periodes": 46, "heures": 44}).get((g or {}).get("type"), 0)
        leg = 6 if (g or {}).get("type") == "heures" else 0
        h = 7 + lt * 5.6 + 1.5 + lx * 4.6 + (3 + leg + hg if g else 0) + 3
        self.place(h + 5)
        x, y = self.l_margin, self.get_y()
        if cadre:
            self.set_draw_color(*LIGNE)
            self.set_line_width(0.3)
            self.rect(x, y, self.W, h, style="D", round_corners=True, corner_radius=3)
        etat = p.get("niveau") if p.get("niveau") in ("att", "ko") else "att"
        if numero:
            self.set_fill_color(*ETATS[etat][1])
            self.ellipse(x + 5, y + 5.5, 5, 5, style="F")
            self.set_font("Helvetica", "B", 8)
            self.set_text_color(255, 255, 255)
            self.set_xy(x + 5, y + 5.5)
            self.cell(5, 5, str(numero), align="C")
        self.set_xy(x + (12.5 if numero else (6 if cadre else 0)), y + (5 if cadre else 1))
        self.set_font("Helvetica", "B", 11.5)
        self.set_text_color(*ENCRE)
        self.multi_cell(self.W - 18, 5.6, latin(p["titre"]), new_x="LMARGIN", new_y="NEXT")
        self.ln(1.5)
        self.set_x(x + (6 if cadre else 0))
        self.set_font("Helvetica", "", 9)
        self.set_text_color(*GRIS)
        self.multi_cell(self.W - 12, 4.6, latin(p.get("texte") or ""), new_x="LMARGIN", new_y="NEXT")
        if g:
            self.ln(3)
            if g["type"] == "heures":
                self.legende([(ROUGE, "Au-dessus de l'habitude", False), (GRIS_BARRE, "Autres heures", False),
                              (ENCRE, "Habituel", True)])
                self.g_heures_hab(x + 8, self.get_y() + 2, self.W - 14, hg - 8, g)
            else:
                self.g_periodes(x + 6, self.get_y() + 3, self.W - 10, hg - 9, g, etat)
        self.set_y(y + h + (5 if cadre else 0))
        self.set_text_color(*ENCRE)

    def etiquette(self, texte):
        self.set_font("Helvetica", "B", 7.6)
        self.set_text_color(*GRIS)
        self.set_char_spacing(0.4)
        self.cell(self.W, 5, latin(texte.upper()), new_x="LMARGIN", new_y="NEXT")
        self.set_char_spacing(0)
        self.ln(1)
        self.set_text_color(*ENCRE)

    def liste(self, titre, items):
        if not items:
            return
        self.place(12 + 8 * min(len(items), 3))
        self.etiquette(titre)
        for k, it in enumerate(items):
            self.place(8)
            y = self.get_y()
            etat = it.get("etat") if it.get("etat") in ("ok", "att") else "ok"
            self.icone(self.l_margin + 2.2, y + 3.3, 2.2, etat)
            self.set_font("Helvetica", "", 9.4)
            self.set_text_color(*ENCRE)
            detail = latin(it.get("detail") or "")
            self.set_font("Helvetica", "", 8.6)
            wd = min(self.get_string_width(detail) + 1, self.W * 0.55)
            self.set_xy(self.l_margin + 7, y + 1.1)
            self.set_font("Helvetica", "", 9.4)
            texte = latin(it["texte"])
            while self.get_string_width(texte) > self.W - 9 - wd and len(texte) > 10:
                texte = texte[:-2]
            self.cell(self.W - 7 - wd, 4.6, texte if texte == latin(it["texte"]) else texte + ".")
            self.set_font("Helvetica", "", 8.6)
            self.set_text_color(*GRIS)
            self.set_xy(self.l_margin + self.W - wd, y + 1.1)
            self.cell(wd, 4.6, detail, align="R")
            if k < len(items) - 1:
                self.set_draw_color(238, 241, 240)
                self.set_line_width(0.2)
                self.line(self.l_margin, y + 7.2, self.l_margin + self.W, y + 7.2)
            self.set_y(y + 7.6)
        self.ln(4)
        self.set_text_color(*ENCRE)

    def deux_colonnes(self, sujets, bon):
        if not sujets and not bon:
            return
        lb = self.lignes(bon or "", self.W / 2 - 4, 9.4) if bon else 0
        h = max(len(sujets) * 6.4, lb * 5) + 10
        self.place(h + 4)
        y = self.get_y()
        col = self.W / 2 - 4
        if sujets:
            self.set_xy(self.l_margin, y)
            self.etiquette("Pourquoi vos clients appellent")
            for s in sujets:
                yy = self.get_y()
                self.set_font("Helvetica", "", 9.2)
                self.set_text_color(*ENCRE)
                self.set_x(self.l_margin)
                self.cell(col - 12, 5.6, latin(s["sujet"][:48]))
                self.set_text_color(*GRIS)
                self.cell(12, 5.6, str(s["n"]), align="R")
                self.set_draw_color(238, 241, 240)
                self.line(self.l_margin, yy + 6.2, self.l_margin + col, yy + 6.2)
                self.set_y(yy + 6.4)
        if bon:
            x2 = self.l_margin + (self.W / 2 + 4 if sujets else 0)
            w2 = col if sujets else self.W
            self.set_xy(x2, y)
            self.set_font("Helvetica", "B", 7.6)
            self.set_text_color(*GRIS)
            self.set_char_spacing(0.4)
            self.cell(w2, 5, "BON A SAVOIR")
            self.set_char_spacing(0)
            self.set_xy(x2, y + 6)
            self.set_font("Helvetica", "", 9.4)
            self.set_text_color(*ENCRE)
            self.multi_cell(w2, 5, latin(bon), new_x="LEFT", new_y="NEXT")
        self.set_y(y + h + 2)

    def conseil(self, texte, titre="Notre conseil", etat="ok"):
        lt = self.lignes(texte, self.W - 22, 9.8)
        h = 9.5 + lt * 5 + 4
        self.place(h + 5)
        x, y = self.l_margin, self.get_y()
        fond, pastille, encre, _ = ETATS[etat]
        self.set_fill_color(*fond)
        self.rect(x, y, self.W, h, style="F", round_corners=True, corner_radius=3)
        self.icone(x + 7.5, y + 7.5, 3.4, etat, ">" if etat == "ok" else "!")
        self.set_xy(x + 14, y + 4)
        self.set_font("Helvetica", "B", 7.6)
        self.set_text_color(*encre)
        self.set_char_spacing(0.4)
        self.cell(self.W - 20, 4.4, latin(titre.upper()))
        self.set_char_spacing(0)
        self.set_xy(x + 14, y + 9)
        self.set_font("Helvetica", "", 9.8)
        self.set_text_color(*ENCRE)
        self.multi_cell(self.W - 22, 5, latin(texte), new_x="LMARGIN", new_y="NEXT")
        self.set_y(y + h + 5)

    def petit_texte(self, texte, lien=None, texte_lien=""):
        self.place(12)
        self.set_font("Helvetica", "", 8.2)
        self.set_text_color(*GRIS)
        self.multi_cell(self.W, 4.4, latin(texte), new_x="LMARGIN", new_y="NEXT")
        if lien:
            self.set_font("Helvetica", "B", 8.2)
            self.set_text_color(*VERT)
            self.cell(self.W, 4.6, latin(texte_lien), link=lien, new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(*ENCRE)

    def section_ia(self, titre, texte, points):
        self.place(16)
        self.set_font("Helvetica", "B", 10.5)
        self.set_text_color(*ENCRE)
        self.multi_cell(self.W, 5.4, latin(titre), new_x="LMARGIN", new_y="NEXT")
        if texte:
            self.set_font("Helvetica", "", 9.4)
            self.set_text_color(43, 52, 51)
            self.multi_cell(self.W, 4.9, latin(texte), new_x="LMARGIN", new_y="NEXT")
        for pt in points or []:
            self.place(6)
            y = self.get_y()
            self.set_fill_color(*VERT)
            self.ellipse(self.l_margin + 1, y + 1.9, 1.3, 1.3, style="F")
            self.set_xy(self.l_margin + 4.5, y)
            self.set_font("Helvetica", "", 9.4)
            self.multi_cell(self.W - 4.5, 4.9, latin(pt), new_x="LMARGIN", new_y="NEXT")
        self.ln(3)
        self.set_text_color(*ENCRE)


def _titre_doc(cr) -> str:
    if cr.get("analyse") or cr.get("demande"):
        return "Analyse"
    return "Compte rendu"


def construire(cr: dict, graphiques: list[dict], url: str) -> bytes:
    """Compte rendu ou analyse, à partir du contenu calculé par comptes_rendus.construire (clé « synthese »)."""
    s = cr["synthese"]
    an = cr.get("analyse")
    sous = cr["periode"] + (f" · {', '.join(cr['cibles'])}" if cr.get("cibles") else "") + f" · généré le {cr['genere_le']}"
    pdf = SynthesePDF(cr["organisation"], an["titre"] if an else _titre_doc(cr), sous, url, s.get("comparaison") or "", cr)
    pdf.add_page()
    v = s["verdict"]
    pdf.verdict(v["niveau"], v["titre"], v["texte"])

    if an:
        pdf.question(cr.get("demande") or "", an["resume"], (cr.get("precisions") or [])[-2:])
    elif cr.get("demande"):
        pdf.question(cr["demande"], f"L'analyse demandée n'a pas pu être rédigée ({cr.get('analyse_erreur') or 'service indisponible'}). "
                                    "Voici l'essentiel de la période.")

    pdf.tuiles(s["indicateurs"])

    if an and an.get("sections"):
        for sct in an["sections"][:4]:
            pdf.section_ia(sct["titre"], sct.get("texte"), (sct.get("points") or [])[:5])
        for g in (graphiques or [])[:2]:
            _figure_classique(pdf, g)

    for i, p in enumerate(s["problemes"], 1):
        pdf.point(i if len(s["problemes"]) > 1 else i, p)

    pdf.liste("Ce que nous avons vérifié" if not s["problemes"] else "Le reste va bien", s["verifie"])
    pdf.deux_colonnes(s.get("sujets") or [], s.get("bon_a_savoir"))
    conseil = (an.get("recommandations") or [None])[0] if an else None
    conseil = conseil or s.get("conseil")
    if conseil:
        pdf.conseil(conseil)
    pdf.ln(2)
    pdf.petit_texte("Le détail complet (graphiques par heure, par téléphone, transferts, sujets et langues) est dans votre "
                    "espace CallPlot.", url, "Voir en ligne")
    return bytes(pdf.output())


def _figure_classique(pdf: SynthesePDF, g: dict):
    """Un graphique choisi par l'analyste pour répondre à la question (dessins de l'ancien compte rendu)."""
    pdf.place(pdf.hauteur_graphique(g) + 4)
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_text_color(*ENCRE)
    pdf.multi_cell(pdf.W, 5.2, latin(g.get("commentaire") or g["titre"]), new_x="LMARGIN", new_y="NEXT")
    if g.get("commentaire"):
        pdf.set_font("Helvetica", "", 8)
        pdf.set_text_color(*GRIS)
        pdf.cell(pdf.W, 4.2, latin(g["titre"]), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    cr, se = pdf.cr, pdf.cr.get("series") or {}
    k = g["cle"]
    if k == "volume":
        pdf.g_volume(se)
    elif k == "heures":
        pdf.g_heures(se)
    elif k == "issues":
        pdf.g_issues(se)
    elif k == "telephones":
        tels = cr["telephones"][:10]
        pdf.g_barres([(t["nom"], t["taux"] or 0) for t in tels], fmt=lambda v: f"{v} %", vmax=100,
                     couleurs={t["nom"]: ROUGE for t in tels if t.get("sous_objectif")},
                     repere={t["nom"]: t["objectif"] for t in tels})
    elif k == "transferts":
        pdf.g_barres([(f"{x['de']} > {x['vers']}", x["n"]) for x in cr["transferts"]["principaux"]])
    elif k == "sujets":
        pdf.g_barres([(s["sujet"], s["n"]) for s in cr["conversations"]["sujets"][:8]])
    elif k == "langues":
        pdf.g_barres([(x["langue"], x["part"] or 0) for x in cr["conversations"]["langues"]],
                     fmt=lambda v: f"{v} %", vmax=100)
    pdf.ln(4)


# ----------------------------------------------------------------- alertes
def construire_alerte(a: dict, url: str) -> bytes:
    """a : contenu d'une alerte (alertes.contenu_pdf)."""
    pdf = SynthesePDF(a["organisation"], "Alerte", f"Détectée le {a['detectee_le']}", url, a.get("comparaison") or "")
    pdf.add_page()
    pdf.verdict("ko" if a.get("grave", True) else "att", a["titre"], a["texte"])
    if a.get("tuiles"):
        pdf.tuiles(a["tuiles"])
    for g in a.get("graphiques") or []:
        pdf.point(None, {"titre": g["titre"], "texte": g.get("texte") or "", "graphique": g, "niveau": "ko"}, cadre=False,
                  compact=True)
    if a.get("exemples"):
        pdf.liste("Ce que disent les appels", [{"etat": "att", "texte": e, "detail": ""} for e in a["exemples"][:4]])
    if a.get("a_retenir"):
        pdf.conseil(a["a_retenir"], "À retenir", "ko" if a.get("grave", True) else "att")
    pdf.ln(1)
    pdf.petit_texte(a.get("pourquoi") or "", url + a.get("lien", ""), "Voir les appels concernés et régler les alertes")
    return bytes(pdf.output())
