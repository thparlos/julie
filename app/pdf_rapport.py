"""Mise en page PDF des comptes rendus et des analyses (fpdf2, sans dépendance graphique).

Couverture, sommaire, chiffres clés en tuiles, graphiques dessinés en vectoriel à partir des vraies données,
recommandations, en-tête et pied de page numérotés. Polices standard (Helvetica) : le texte est ramené au
jeu de caractères latin-1 (accents français compris).
"""
from fpdf import FPDF

VERT, VERT_CLAIR, VERT_MOYEN = (15, 107, 102), (226, 240, 238), (120, 181, 175)
ENCRE, GRIS, GRIS_CLAIR, LIGNE = (17, 24, 39), (100, 110, 108), (244, 246, 246), (222, 228, 227)
ROUGE, ORANGE, BLEU = (196, 64, 52), (214, 140, 40), (52, 104, 180)
COULEURS_ISSUES = {"Répondu": VERT, "Messagerie": BLEU, "Abandonné": ORANGE, "Sans réponse": ROUGE}

_REMPLACE = {"’": "'", "‘": "'", "“": '"', "”": '"', "—": "-", "–": "-", "…": "...", "→": "->", "€": "EUR",
             " ": " ", " ": " ", "•": "-", "≥": ">=", "≤": "<=", "œ": "oe", "Œ": "OE"}


def latin(t) -> str:
    t = str(t if t is not None else "")
    for a, b in _REMPLACE.items():
        t = t.replace(a, b)
    return t.encode("latin-1", "replace").decode("latin-1")


def _nb(v) -> str:
    return f"{v:,}".replace(",", " ") if isinstance(v, int) else str(v)


class RapportPDF(FPDF):
    def __init__(self, cr: dict, url: str):
        super().__init__(format="A4")
        self.cr, self.url = cr, url
        self.set_margins(18, 22, 18)
        self.set_auto_page_break(True, margin=20)
        self.alias_nb_pages()
        self.set_title(latin(f"CallPlot - {cr['organisation']} - {cr['periode']}"))
        self.set_author("CallPlot")
        self.figure = 0
        self.W = self.w - self.l_margin - self.r_margin

    def multi_cell(self, *a, **k):
        k.setdefault("align", "L")
        return super().multi_cell(*a, **k)

    # ------------------------------------------------------------ cadre
    def header(self):
        if self.page_no() <= 1:
            return
        self.set_y(9)
        self.logo(self.l_margin, 8.2, 5.2)
        self.set_xy(self.l_margin + 7, 8.5)
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(*VERT)
        self.cell(30, 5, "CallPlot")
        self.set_font("Helvetica", "", 8.5)
        self.set_text_color(*GRIS)
        self.set_xy(self.l_margin, 8.5)
        self.cell(self.W, 5, latin(f"{self.cr['organisation']} · {self.cr['periode']}"), align="R")
        self.set_draw_color(*LIGNE)
        self.set_line_width(0.3)
        self.line(self.l_margin, 15.5, self.w - self.r_margin, 15.5)
        self.set_y(22)

    def footer(self):
        if self.page_no() <= 1:
            return
        self.set_y(-13)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*GRIS)
        self.cell(self.W / 2, 5, latin("Données anonymisées · " + self.url.replace("https://", "")))
        self.cell(self.W / 2, 5, f"Page {self.page_no()} / {{nb}}", align="R")

    def logo(self, x, y, taille, fond=VERT, trait=(255, 255, 255)):
        self.set_fill_color(*fond)
        self.rect(x, y, taille, taille, style="F", round_corners=True, corner_radius=taille * 0.25)
        self.set_draw_color(*trait)
        self.set_line_width(taille * 0.09)
        k = taille / 24
        pts = [(6, 16), (10, 11), (13, 14), (18, 7)]
        self.polyline([(x + a * k, y + b * k) for a, b in pts])

    # ------------------------------------------------------------ éléments
    def place(self, h):
        if self.get_y() + h > self.h - self.b_margin:
            self.add_page()

    def titre_section(self, t, sommaire=True, besoin=30):
        self.place(besoin)
        if sommaire:
            self.start_section(latin(t))
        self.ln(2)
        self.set_font("Helvetica", "B", 15)
        self.set_text_color(*VERT)
        self.cell(self.W, 9, latin(t), new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(*VERT)
        self.set_line_width(0.6)
        self.line(self.l_margin, self.get_y(), self.l_margin + 18, self.get_y())
        self.ln(4)
        self.set_text_color(*ENCRE)

    def sous_titre(self, t):
        self.place(16)
        self.ln(1.5)
        self.set_font("Helvetica", "B", 11)
        self.set_text_color(*ENCRE)
        self.multi_cell(self.W, 6, latin(t), new_x="LMARGIN", new_y="NEXT")

    def para(self, t, taille=10, style="", couleur=ENCRE, h=5.4):
        self.set_font("Helvetica", style, taille)
        self.set_text_color(*couleur)
        self.multi_cell(self.W, h, latin(t), new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(*ENCRE)

    def puces(self, items, couleur=VERT):
        for it in items:
            self.place(8)
            y = self.get_y()
            self.set_fill_color(*couleur)
            self.ellipse(self.l_margin + 1, y + 1.9, 1.6, 1.6, style="F")
            self.set_x(self.l_margin + 5)
            self.set_font("Helvetica", "", 10)
            self.multi_cell(self.W - 5, 5.4, latin(it), new_x="LMARGIN", new_y="NEXT")
            self.ln(0.6)

    def encadre(self, titre, items, fond=VERT_CLAIR, bord=VERT):
        self.set_font("Helvetica", "", 10)
        hauteur = 12 + sum(5.6 * max(1, len(self.multi_cell(self.W - 14, 5.4, latin(i), dry_run=True,
                                                               output="LINES"))) + 1 for i in items)
        self.place(hauteur + 4)
        x, y = self.l_margin, self.get_y()
        self.set_fill_color(*fond)
        self.rect(x, y, self.W, hauteur, style="F", round_corners=True, corner_radius=2.5)
        self.set_fill_color(*bord)
        self.rect(x, y, 1.6, hauteur, style="F")
        self.set_xy(x + 7, y + 4)
        self.set_font("Helvetica", "B", 10.5)
        self.set_text_color(*bord)
        self.cell(self.W - 14, 5, latin(titre), new_x="LMARGIN", new_y="NEXT")
        self.ln(1.5)
        self.set_text_color(*ENCRE)
        for it in items:
            self.set_x(x + 7)
            self.set_font("Helvetica", "", 10)
            self.multi_cell(self.W - 14, 5.4, latin(it), new_x="LMARGIN", new_y="NEXT")
            self.ln(1)
        self.set_y(y + hauteur + 4)

    def tuiles(self, tuiles, par_ligne=4):
        gap, h = 4, 25
        w = (self.W - gap * (par_ligne - 1)) / par_ligne
        for i, t in enumerate(tuiles):
            if i % par_ligne == 0:
                self.place(h + gap)
                y0 = self.get_y()
            x = self.l_margin + (i % par_ligne) * (w + gap)
            y = y0
            self.set_fill_color(*GRIS_CLAIR)
            self.rect(x, y, w, h, style="F", round_corners=True, corner_radius=2.5)
            self.set_xy(x + 3.5, y + 3)
            self.set_font("Helvetica", "", 7.8)
            self.set_text_color(*GRIS)
            self.multi_cell(w - 7, 3.6, latin(t["nom"]), new_x="LMARGIN", new_y="NEXT", max_line_height=3.6)
            self.set_xy(x + 3.5, y + 11)
            self.set_font("Helvetica", "B", 15)
            self.set_text_color(*ENCRE)
            self.cell(w - 7, 7, latin(t["texte"]))
            if t.get("ev") is not None:
                v = t["ev"]
                mieux = (v > 0) != bool(t.get("inverse"))
                self.set_text_color(*((VERT if mieux else ROUGE) if v else GRIS))
                self.set_xy(x + 3.5, y + 18.5)
                self.set_font("Helvetica", "B", 7.8)
                self.cell(w - 7, 4, latin(f"{'+' if v > 0 else ''}{v}{' pts' if t.get('points') else ' %'} vs période préc."))
            if i % par_ligne == par_ligne - 1 or i == len(tuiles) - 1:
                self.set_y(y0 + h + gap)
        self.set_text_color(*ENCRE)

    def tableau(self, entetes, lignes, largeurs, alignements=None):
        alignements = alignements or ["L"] + ["R"] * (len(entetes) - 1)
        ws = [self.W * l for l in largeurs]
        self.place(min(14 + 7 * len(lignes), 110))
        self.set_font("Helvetica", "B", 8.5)
        self.set_fill_color(*VERT)
        self.set_text_color(255, 255, 255)
        for e, w, a in zip(entetes, ws, alignements):
            self.cell(w, 7, latin(e), fill=True, align=a)
        self.ln()
        self.set_font("Helvetica", "", 9)
        for k, ligne in enumerate(lignes):
            self.place(7)
            self.set_fill_color(*(GRIS_CLAIR if k % 2 else (255, 255, 255)))
            for v, w, a in zip(ligne, ws, alignements):
                couleur = ROUGE if isinstance(v, tuple) else ENCRE
                self.set_text_color(*couleur)
                self.cell(w, 6.5, latin(v[0] if isinstance(v, tuple) else v), fill=True, align=a)
            self.ln()
        self.set_text_color(*ENCRE)
        self.ln(2)

    # ------------------------------------------------------------ graphiques
    def legende_figure(self, titre, commentaire):
        self.figure += 1
        self.set_font("Helvetica", "B", 9.5)
        self.set_text_color(*ENCRE)
        self.multi_cell(self.W, 5, latin(f"Figure {self.figure} · {titre}"), new_x="LMARGIN", new_y="NEXT")
        if commentaire:
            self.set_font("Helvetica", "I", 8.8)
            self.set_text_color(*GRIS)
            self.multi_cell(self.W, 4.6, latin(commentaire), new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(*ENCRE)
        self.ln(1.5)

    def _axes(self, x, y, w, h, vmax, graduations=None, fmt=lambda v: _nb(int(v))):
        graduations = graduations or next((g for g in (4, 5, 3, 2) if vmax % g == 0), 4)
        self.set_draw_color(*LIGNE)
        self.set_line_width(0.2)
        self.set_font("Helvetica", "", 7)
        self.set_text_color(*GRIS)
        for i in range(graduations + 1):
            yy = y + h - h * i / graduations
            self.line(x, yy, x + w, yy)
            self.set_xy(x - 11, yy - 2)
            self.cell(10, 4, fmt(vmax * i / graduations), align="R")

    def _echelle(self, vmax):
        if vmax <= 4:
            return 4
        for pas in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000):
            if vmax / pas <= 5:
                return pas * -(-vmax // pas)
        return vmax

    def carre_legende(self, x, y, couleur, texte):
        self.set_fill_color(*couleur)
        self.rect(x, y + 1, 3, 3, style="F")
        self.set_xy(x + 4, y)
        self.set_font("Helvetica", "", 7.5)
        self.set_text_color(*GRIS)
        self.cell(40, 5, latin(texte))
        return x + 6 + self.get_string_width(latin(texte))

    def g_volume(self, series):
        pts = series["volume"]
        h, x0 = 52, self.l_margin + 12
        self.place(h + 22)
        y0, w = self.get_y() + 6, self.W - 22
        vmax = self._echelle(max([p["recus"] for p in pts] + [1]))
        lx = self.carre_legende(x0, y0 - 6, VERT, "Reçus")
        self.carre_legende(lx, y0 - 6, VERT_MOYEN, "Décrochés")
        self._axes(x0, y0, w, h, vmax)
        n = len(pts)
        pas_x = w / max(n - 1, 1)
        for cle, couleur, ep in (("recus", VERT, 0.9), ("decroches", VERT_MOYEN, 0.7)):
            coords = [(x0 + i * pas_x, y0 + h - h * p[cle] / vmax) for i, p in enumerate(pts)]
            self.set_draw_color(*couleur)
            self.set_line_width(ep)
            if len(coords) > 1:
                self.polyline(coords)
            self.set_fill_color(*couleur)
            if n <= 40:
                for cx, cy in coords:
                    self.ellipse(cx - 0.8, cy - 0.8, 1.6, 1.6, style="F")
        self.set_font("Helvetica", "", 6.8)
        self.set_text_color(*GRIS)
        saut = max(1, -(-n // 10))
        for i, p in enumerate(pts):
            if i % saut == 0 or i == n - 1:
                self.set_xy(x0 + i * pas_x - 8, y0 + h + 1.2)
                self.cell(16, 4, latin(p["label"]), align="C")
        self.set_y(y0 + h + 8)

    def g_heures(self, series):
        hs = series["heures"]
        debut = min((x["h"] for x in hs if x["recus"]), default=7)
        fin = max((x["h"] for x in hs if x["recus"]), default=20)
        debut, fin = min(debut, 7), max(fin, 20)
        hs = [x for x in hs if debut <= x["h"] <= fin]
        h, x0 = 48, self.l_margin + 12
        self.place(h + 22)
        y0, w = self.get_y() + 6, self.W - 14
        vmax = self._echelle(max([x["recus"] for x in hs] + [1]))
        lx = self.carre_legende(x0, y0 - 6, VERT_MOYEN, "Reçus")
        self.carre_legende(lx, y0 - 6, ROUGE, "Manqués")
        self._axes(x0, y0, w, h, vmax)
        bw = w / len(hs)
        for i, x in enumerate(hs):
            bx = x0 + i * bw + bw * 0.15
            for v, couleur in ((x["recus"], VERT_MOYEN), (x["manques"], ROUGE)):
                if v:
                    bh = h * v / vmax
                    self.set_fill_color(*couleur)
                    self.rect(bx, y0 + h - bh, bw * 0.7, bh, style="F")
            self.set_font("Helvetica", "", 6.8)
            self.set_text_color(*GRIS)
            self.set_xy(x0 + i * bw, y0 + h + 1.2)
            self.cell(bw, 4, f"{x['h']}h", align="C")
        self.set_y(y0 + h + 8)

    def g_barres(self, items, fmt=_nb, vmax=None, couleurs=None, repere=None):
        """items : [(libellé, valeur)] en barres horizontales. repere : {libellé: valeur} (trait d'objectif)."""
        lh, lab = 8, 52
        self.place(len(items) * lh + 10)
        y0, x0 = self.get_y() + 1, self.l_margin + lab
        w = self.W - lab - 18
        vmax = vmax or max([v for _, v in items] + [1])
        for i, (libelle, v) in enumerate(items):
            y = y0 + i * lh
            self.set_xy(self.l_margin, y + 1.2)
            self.set_font("Helvetica", "", 8.5)
            self.set_text_color(*ENCRE)
            texte = latin(libelle)
            while self.get_string_width(texte) > lab - 3 and len(texte) > 4:
                texte = texte[:-2]
            self.cell(lab - 3, 4.5, texte if texte == latin(libelle) else texte + ".")
            self.set_fill_color(*GRIS_CLAIR)
            self.rect(x0, y + 1, w, 5, style="F", round_corners=True, corner_radius=1)
            bw = w * (v or 0) / vmax if vmax else 0
            if bw > 0:
                self.set_fill_color(*((couleurs or {}).get(libelle) or VERT))
                self.rect(x0, y + 1, max(bw, 1), 5, style="F", round_corners=True, corner_radius=1)
            if repere and libelle in repere and repere[libelle] is not None:
                rx = x0 + w * repere[libelle] / vmax
                self.set_draw_color(*ENCRE)
                self.set_line_width(0.5)
                self.line(rx, y, rx, y + 7)
            self.set_xy(x0 + w + 2, y + 1.2)
            self.set_font("Helvetica", "B", 8.5)
            self.cell(16, 4.5, latin(fmt(v)))
        self.set_y(y0 + len(items) * lh + 4)

    def g_issues(self, series):
        items = [(i["issue"], i["n"]) for i in series["issues"]]
        total = sum(n for _, n in items) or 1
        self.place(26)
        y, x = self.get_y() + 1, self.l_margin
        for libelle, n in items:
            w = self.W * n / total
            if w > 0:
                self.set_fill_color(*COULEURS_ISSUES.get(libelle, GRIS))
                self.rect(x, y, w, 9, style="F")
                if w > 14:
                    self.set_xy(x, y + 2)
                    self.set_font("Helvetica", "B", 8)
                    self.set_text_color(255, 255, 255)
                    self.cell(w, 5, f"{round(100 * n / total)} %", align="C")
                x += w
        lx = self.l_margin
        for libelle, n in items:
            lx = self.carre_legende(lx, y + 12, COULEURS_ISSUES.get(libelle, GRIS), f"{libelle} ({n})")
        self.set_y(y + 22)

    def hauteur_graphique(self, g):
        """Hauteur approximative (légende comprise) pour ne jamais couper une figure entre deux pages."""
        cr = self.cr
        n = {"telephones": min(10, len(cr.get("telephones") or [])) + 1,
             "transferts": len((cr.get("transferts") or {}).get("principaux") or []),
             "sujets": min(8, len((cr.get("conversations") or {}).get("sujets") or [])),
             "langues": len((cr.get("conversations") or {}).get("langues") or [])}
        corps = {"volume": 74, "heures": 74, "issues": 28}.get(g["cle"]) or n.get(g["cle"], 3) * 8 + 10
        return corps + (24 if g.get("commentaire") else 16)

    def graphique(self, g):
        cr, se = self.cr, self.cr.get("series") or {}
        self.place(self.hauteur_graphique(g))
        self.legende_figure(g["titre"], g.get("commentaire"))
        if g["cle"] == "volume":
            self.g_volume(se)
        elif g["cle"] == "heures":
            self.g_heures(se)
        elif g["cle"] == "issues":
            self.g_issues(se)
        elif g["cle"] == "telephones":
            tels = cr["telephones"][:10]
            self.g_barres([(t["nom"], t["taux"] or 0) for t in tels], fmt=lambda v: f"{v} %", vmax=100,
                          couleurs={t["nom"]: ROUGE for t in tels if t.get("sous_objectif")},
                          repere={t["nom"]: t["objectif"] for t in tels})
            self.para("Le trait noir marque l'objectif de taux de décroché ; en rouge, les téléphones sous l'objectif.",
                      8, "I", GRIS, 4.4)
        elif g["cle"] == "transferts":
            self.g_barres([(f"{x['de']} > {x['vers']}", x["n"]) for x in cr["transferts"]["principaux"]])
        elif g["cle"] == "sujets":
            self.g_barres([(s["sujet"], s["n"]) for s in cr["conversations"]["sujets"][:8]])
        elif g["cle"] == "langues":
            self.g_barres([(x["langue"], x["part"] or 0) for x in cr["conversations"]["langues"]],
                          fmt=lambda v: f"{v} %", vmax=100)
        self.ln(4)


def _sommaire(pdf: RapportPDF, outline):
    pdf.set_xy(pdf.l_margin, 26)
    pdf.set_font("Helvetica", "B", 18)
    pdf.set_text_color(*VERT)
    pdf.cell(pdf.W, 12, "Sommaire", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    for i, s in enumerate(outline, 1):
        pdf.set_font("Helvetica", "", 11.5)
        pdf.set_text_color(*ENCRE)
        y = pdf.get_y()
        pdf.set_x(pdf.l_margin)
        pdf.cell(10, 9, f"{i}.")
        pdf.cell(pdf.W - 30, 9, s.name, link=pdf.add_link(page=s.page_number))
        pdf.set_text_color(*GRIS)
        pdf.cell(20, 9, str(s.page_number), align="R", new_x="LMARGIN", new_y="NEXT")
        pdf.set_draw_color(*LIGNE)
        pdf.set_line_width(0.2)
        pdf.line(pdf.l_margin, y + 9, pdf.l_margin + pdf.W, y + 9)


def couverture(pdf: RapportPDF, graphiques):
    cr = pdf.cr
    an = cr.get("analyse")
    pdf.add_page()
    pdf.set_auto_page_break(False)
    pdf.set_fill_color(*VERT)
    pdf.rect(0, 0, pdf.w, 112, style="F")
    pdf.logo(pdf.l_margin, 20, 13, fond=(255, 255, 255), trait=VERT)
    pdf.set_xy(pdf.l_margin + 17, 22.5)
    pdf.set_font("Helvetica", "B", 20)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(80, 8, "CallPlot")
    pdf.set_xy(pdf.l_margin, 52)
    pdf.set_font("Helvetica", "", 12)
    pdf.set_text_color(*VERT_CLAIR)
    pdf.cell(pdf.W, 7, latin("Analyse" if an else "Compte rendu d'activité téléphonique"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "B", 25)
    pdf.set_text_color(255, 255, 255)
    pdf.multi_cell(pdf.W, 11, latin(an["titre"] if an else cr["organisation"]), new_x="LMARGIN", new_y="NEXT")
    pdf.set_y(124)
    pdf.set_text_color(*ENCRE)
    for lib, val in (("Organisation", cr["organisation"]), ("Période", cr["periode"]),
                     ("Téléphones", ", ".join(cr["cibles"]) if cr.get("cibles") else "Tous"),
                     ("Généré le", cr["genere_le"])):
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(*GRIS)
        pdf.cell(32, 7, latin(lib))
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_text_color(*ENCRE)
        pdf.multi_cell(pdf.W - 32, 7, latin(val), new_x="LMARGIN", new_y="NEXT")
    if cr.get("demande"):
        pdf.ln(3)
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(*GRIS)
        pdf.cell(32, 6, "Votre demande")
        pdf.set_font("Helvetica", "I", 10)
        pdf.set_text_color(*ENCRE)
        pdf.multi_cell(pdf.W - 32, 5.5, latin(f"« {cr['demande']} »"), new_x="LMARGIN", new_y="NEXT")
        for pr in (cr.get("precisions") or [])[-3:]:
            pdf.ln(1)
            pdf.set_x(pdf.l_margin + 32)
            pdf.set_font("Helvetica", "", 9)
            pdf.set_text_color(*GRIS)
            pdf.multi_cell(pdf.W - 32, 5, latin(f"Précision : « {pr[:220]} »"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(8)
    pdf.tuiles(cr["tuiles"][:4])
    pdf.set_y(pdf.h - 30)
    pdf.set_draw_color(*LIGNE)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + pdf.W, pdf.get_y())
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*GRIS)
    pdf.multi_cell(pdf.W, 4.2, latin("Document généré automatiquement par CallPlot à partir des appels de votre standard. "
                                     "Les numéros des appelants ne sont jamais conservés ; les conversations sont "
                                     "résumées sans nom, numéro ni e-mail."), new_x="LMARGIN", new_y="NEXT")
    pdf.set_auto_page_break(True, margin=20)


def construire_pdf(cr: dict, graphiques: list[dict], url: str) -> bytes:
    if cr.get("synthese"):
        import pdf_synthese
        return pdf_synthese.construire(cr, graphiques, url)
    return construire_pdf_ancien(cr, graphiques, url)


def construire_pdf_ancien(cr: dict, graphiques: list[dict], url: str) -> bytes:
    """Mise en page d'avant décembre 2026 (couverture, sommaire, tous les graphiques) : documents déjà rangés."""
    pdf = RapportPDF(cr, url)
    couverture(pdf, graphiques)
    pdf.add_page()
    pdf.insert_toc_placeholder(_sommaire, pages=1)
    an = cr.get("analyse")

    pdf.titre_section("L'essentiel")
    if an:
        pdf.para(an["resume"], 11, "B", h=6)
        pdf.ln(3)
    elif cr.get("demande"):
        pdf.encadre("L'analyse demandée n'a pas pu être rédigée",
                    [f"{cr.get('analyse_erreur') or ''} Voici le compte rendu complet de la période."],
                    fond=(253, 243, 228), bord=ORANGE)
    pdf.sous_titre("Points d'attention")
    pdf.puces(cr["points"])

    if an and an["sections"]:
        pdf.titre_section("Analyse")
        for s in an["sections"]:
            pdf.sous_titre(s["titre"])
            if s["texte"]:
                pdf.para(s["texte"])
                pdf.ln(1)
            pdf.puces(s.get("points") or [])

    if an and an["recommandations"]:
        pdf.titre_section("Recommandations", besoin=40 + 9 * len(an["recommandations"]))
        pdf.encadre("Ce que nous vous conseillons", an["recommandations"])

    pdf.titre_section("Chiffres clés")
    pdf.tuiles(cr["tuiles"])

    if graphiques:
        pdf.titre_section("Graphiques", besoin=22 + pdf.hauteur_graphique(graphiques[0]))
        for g in graphiques:
            pdf.graphique(g)

    if cr["telephones"]:
        pdf.titre_section("Détail par téléphone", besoin=min(30 + 7 * len(cr["telephones"]), 120))
        pdf.tableau(["Téléphone ou groupe", "Reçus", "Décrochés", "Taux", "Objectif"],
                    [[t["nom"][:48], t["recus"], t["decroches"],
                      ((f"{t['taux']} %",) if t.get("sous_objectif") else f"{t['taux']} %") if t["taux"] is not None else "-",
                      f"{t['objectif']} %"] for t in cr["telephones"]], [.44, .14, .14, .14, .14])
        tr = cr["transferts"]
        pdf.sous_titre("Transferts")
        pdf.para(f"{tr['total']} transfert(s), dont {tr['aboutis']} % ont abouti à une personne." if tr["total"]
                 else "Aucun transfert sur la période.")
        if cr["creneaux"]:
            pdf.sous_titre("Créneaux avec le plus d'appels manqués")
            pdf.puces([f"{x['libelle']} : {x['n']} appel(s) manqué(s)" for x in cr["creneaux"]], ROUGE)

    cv = cr["conversations"]
    pdf.titre_section("Sujets d'appel et langues", besoin=min(36 + 7 * len(cv["sujets"]), 120))
    if not cv["active"]:
        pdf.para("L'analyse des conversations est désactivée (Réglages) : cette partie se remplira une fois activée.",
                 couleur=GRIS)
    elif not cv["analyses"]:
        pdf.para("Aucune conversation analysée sur la période.", couleur=GRIS)
    else:
        pdf.para(f"{cv['analyses']} conversation(s) analysée(s).")
        if cv["sujets"]:
            pdf.tableau(["Sujet", "Appels", "Évolution"],
                        [[s["sujet"][:70], s["n"], (f"{'+' if s['ev'] > 0 else ''}{s['ev']} %" if s["ev"] is not None
                                                     else "nouveau")] for s in cv["sujets"]], [.64, .16, .2])
        if cv["sans_reponse"]:
            pdf.sous_titre("Questions restées sans réponse")
            pdf.puces([f"{s['sujet']} ({s['n']})" for s in cv["sans_reponse"]], ORANGE)

    return bytes(pdf.output())
