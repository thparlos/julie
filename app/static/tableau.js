/* Tableau de bord CallPlot : lit /h/<id>/stats.json et dessine chaque carte avec ECharts.
   Couleurs : série #257de0, journée #84b9f3, nuit #0e3d7e, comparaison gris, grille #e7e7e7. */
(function () {
  "use strict";
  var zone = document.getElementById("cartes");
  if (!zone) return;
  var HOTEL = zone.dataset.hotel, ONGLET = zone.dataset.onglet;
  var form = document.getElementById("filtres"), etat = document.getElementById("etat");
  var C = { serie: "#257de0", jour: "#84b9f3", nuit: "#0e3d7e", comp: "#a3a3a3", grille: "#e7e7e7", axe: "#c2c2c2",
            texte: "#191919", texte2: "#666666", objectif: "#191919" };
  var CATEG = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
  var SEQ = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"];
  var graphes = [], minuteur = null;

  // ------------------------------------------------------------ outils
  function el(tag, attrs, enfants) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "texte") e.textContent = attrs[k]; else if (k === "classe") e.className = attrs[k]; else e.setAttribute(k, attrs[k]);
    });
    (enfants || []).forEach(function (c) { if (c) e.appendChild(c); });
    return e;
  }
  function duree(s) {
    if (s === null || s === undefined) return "—";
    s = Math.round(s);
    if (s < 60) return s + " s";
    var m = Math.floor(s / 60), r = s % 60;
    if (m < 60) return m + " min" + (r ? " " + String(r).padStart(2, "0") : "");
    return Math.floor(m / 60) + " h " + String(m % 60).padStart(2, "0");
  }
  function nombre(v) { return v === null || v === undefined ? "—" : Number(v).toLocaleString("fr-FR"); }
  function base(extra) {
    var o = {
      animation: false,
      textStyle: { fontFamily: "Inter, system-ui, sans-serif", color: C.texte2 },
      grid: { left: 8, right: 28, top: 16, bottom: 8, containLabel: true },
      tooltip: { trigger: "axis", axisPointer: { type: "line", lineStyle: { color: C.axe } }, confine: true },
    };
    Object.keys(extra).forEach(function (k) { o[k] = extra[k]; });
    return o;
  }
  function axeCat(data, extra) {
    var a = { type: "category", data: data, axisLine: { lineStyle: { color: C.axe } }, axisTick: { show: false },
              axisLabel: { color: C.texte2, hideOverlap: true } };
    Object.keys(extra || {}).forEach(function (k) { a[k] = extra[k]; });
    return a;
  }
  function axeVal(d) {
    var a = { type: "value", splitLine: { lineStyle: { color: C.grille } }, axisLabel: { color: C.texte2 } };
    if (d.pourcent) { a.max = 100; a.axisLabel.formatter = "{value} %"; }
    if (d.duree) a.axisLabel.formatter = function (v) { return duree(v); };
    else if (!d.pourcent) a.minInterval = 1;   // des appels se comptent en entiers
    return a;
  }
  function format(d) {
    return function (v) {
      if (v === null || v === undefined || v === "-") return "—";
      if (d.pourcent) return v + " %";
      if (d.duree) return duree(v);
      return nombre(v) + (d.unite && d.unite !== "%" ? " " + d.unite : "");
    };
  }
  function ligneObjectif(v) {
    if (!v) return undefined;
    return { silent: true, symbol: "none", lineStyle: { color: C.objectif, type: "dashed", width: 1.5 },
             label: { formatter: "Objectif " + v + " %", color: C.texte, position: "insideEndTop" }, data: [{ yAxis: v }] };
  }
  function legendeHtml(items) {
    return el("div", { classe: "legende" }, items.map(function (it) {
      var s = el("span", {}, [el("i", { style: "background:" + it[1] + (it[2] ? ";border:1px dashed #666" : "") })]);
      s.appendChild(document.createTextNode(it[0]));
      return s;
    }));
  }
  function dessiner(conteneur, option, hauteur) {
    var div = el("div", { classe: "graphe", style: hauteur ? "height:" + hauteur + "px" : "" });
    conteneur.appendChild(div);
    var g = echarts.init(div, null, { renderer: "svg" });
    g.setOption(option);
    graphes.push(g);
    return g;
  }

  // ------------------------------------------------------------ cartes
  var rendus = {
    tuiles: function (c, d) {
      var g = el("div", { classe: "tuiles" });
      d.tuiles.forEach(function (t) {
        var val = t.texte ? t.texte : t.valeur === null || t.valeur === undefined ? "—" : (t.format === "duree" ? duree(t.valeur) : nombre(t.valeur) + (t.unite || ""));
        var tu = el("div", { classe: "tuile" }, [el("div", { classe: "lib", texte: t.nom }), el("div", { classe: "valeur", texte: val })]);
        if (t.objectif && t.valeur !== null && t.valeur !== undefined) {
          var atteint = t.valeur >= t.objectif;
          tu.appendChild(el("div", { classe: "evol" }, [el("span", { classe: atteint ? "mieux" : "moins",
            texte: (atteint ? "✓ Objectif atteint" : "✗ Sous l'objectif") + " (" + t.objectif + " %)" })]));
        }
        if (t.ecart !== null && t.ecart !== undefined) {
          var mieux = t.ecart === 0 ? null : ((t.ecart > 0) !== !!t.inverse);
          var e = el("div", { classe: "evol" });
          e.appendChild(el("span", { classe: mieux === null ? "" : (mieux ? "mieux" : "moins"),
            texte: (t.ecart > 0 ? "▲ +" : t.ecart < 0 ? "▼ " : "= ") + t.ecart + " %" }));
          e.appendChild(document.createTextNode(" vs période précédente"));
          tu.appendChild(e);
        }
        g.appendChild(tu);
      });
      c.appendChild(g);
      c.classList.add("large");
    },
    ligne: function (c, d) {
      var series = d.series.map(function (s, i) {
        return { name: s.nom, type: "line", data: s.valeurs, connectNulls: false, showSymbol: d.axe.length <= 31, symbolSize: 8,
                 lineStyle: { width: 2, type: s.comparaison ? "dashed" : "solid" },
                 itemStyle: { color: s.comparaison ? C.comp : C.serie }, markLine: i === 0 ? ligneObjectif(d.objectif) : undefined };
      });
      if (d.series.length > 1) c.appendChild(legendeHtml(d.series.map(function (s) { return [s.nom, s.comparaison ? C.comp : C.serie, s.comparaison]; })));
      dessiner(c, base({ xAxis: axeCat(d.axe, { boundaryGap: false }), yAxis: axeVal(d), series: series,
                         tooltip: { trigger: "axis", confine: true, valueFormatter: format(d) } }));
    },
    heures: function (c, d) {
      var heures = []; for (var h = 0; h < 24; h++) heures.push(h + "h");
      var series = [{ name: "Période", type: "bar", barMaxWidth: 18,
        data: d.valeurs.map(function (v, h) { return { value: v, itemStyle: { color: d.nuit[h] ? C.nuit : C.jour, borderRadius: [4, 4, 0, 0] } }; }),
        markLine: ligneObjectif(d.objectif) }];
      var leg = [["Journée", C.jour], ["Nuit", C.nuit]];
      if (d.comparaison) {
        series.push({ name: "Période précédente", type: "line", data: d.comparaison, symbol: "none", lineStyle: { width: 2, type: "dashed", color: C.comp }, itemStyle: { color: C.comp } });
        leg.push(["Période précédente", C.comp, true]);
      }
      c.appendChild(legendeHtml(leg));
      dessiner(c, base({ xAxis: axeCat(heures), yAxis: axeVal(d), series: series,
                         tooltip: { trigger: "axis", confine: true, valueFormatter: format(d) } }));
    },
    chaleur: function (c, d) {
      var heures = []; for (var h = 0; h < 24; h++) heures.push(h + "h");
      c.classList.add("large");
      dessiner(c, base({
        grid: { left: 8, right: 16, top: 8, bottom: 48, containLabel: true },
        tooltip: { trigger: "item", confine: true, formatter: function (p) { return d.jours[p.value[1]] + " " + p.value[0] + "h : " + nombre(p.value[2]) + " appel(s)"; } },
        xAxis: axeCat(heures, { splitArea: { show: false } }), yAxis: axeCat(d.jours, { inverse: true }),
        visualMap: { min: 0, max: Math.max(1, d.max), calculable: false, orient: "horizontal", left: "center", bottom: 0,
                     itemHeight: 120, inRange: { color: ["#f5f9ff"].concat(SEQ) }, textStyle: { color: C.texte2 } },
        series: [{ type: "heatmap", data: d.valeurs, itemStyle: { borderColor: "#fff", borderWidth: 2, borderRadius: 3 } }]
      }), 300);
    },
    barres: function (c, d) {
      var n = d.series.length;
      var couleurs = d.ordonnees ? SEQ.slice(-n) : CATEG;
      if (d.ordonnees && n > SEQ.length) couleurs = SEQ;
      var rayon = d.horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0];
      var series = d.series.map(function (s, i) {
        return { name: s.nom, type: "bar", data: s.valeurs, barMaxWidth: 22, barGap: "15%",
                 itemStyle: { color: n === 1 ? C.serie : couleurs[i % couleurs.length], borderRadius: rayon } };
      });
      if (d.objectifs) {
        series.push({ name: "Objectif", type: "scatter", data: d.objectifs, symbol: "rect",
                      symbolSize: d.horizontal ? [3, 22] : [22, 3], itemStyle: { color: C.objectif }, z: 5 });
      }
      if (n > 1) c.appendChild(legendeHtml(d.series.map(function (s, i) { return [s.nom, couleurs[i % couleurs.length]]; })));
      else if (d.objectifs) c.appendChild(legendeHtml([[d.series[0].nom, C.serie], ["Objectif", C.objectif]]));
      var cat = axeCat(d.categories, d.horizontal ? { inverse: true, axisLabel: { color: C.texte2, width: 140, overflow: "truncate" } } : {});
      var val = axeVal(d);
      var fmt = format(d);
      var tip = { trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: "rgba(0,0,0,0.04)" } }, confine: true,
        formatter: function (ps) {
          var i = ps[0].dataIndex, l = [ps[0].axisValueLabel];
          ps.forEach(function (p) { l.push(p.marker + " " + p.seriesName + " : " + (p.seriesName === "Objectif" ? p.value + " %" : fmt(p.value))); });
          if (d.effectifs) l.push("Sur " + nombre(d.effectifs[i]) + " appel(s)");
          return l.join("<br>");
        } };
      var h = d.horizontal ? Math.max(160, 40 + d.categories.length * (n > 1 ? 18 * n + 8 : 30)) : 280;
      dessiner(c, base({ xAxis: d.horizontal ? val : cat, yAxis: d.horizontal ? cat : val, series: series, tooltip: tip }), h);
    },
    empile: function (c, d) {
      var total = d.parts.reduce(function (s, p) { return s + p.valeur; }, 0) || 1;
      var series = d.parts.map(function (p, i) {
        return { name: p.nom, type: "bar", stack: "t", data: [Math.round(1000 * p.valeur / total) / 10], barWidth: 28,
                 itemStyle: { color: CATEG[i % CATEG.length], borderColor: "#fff", borderWidth: 2, borderRadius: 4 },
                 label: { show: p.valeur / total >= 0.08, color: "#fff", formatter: "{c} %" } };
      });
      c.appendChild(legendeHtml(d.parts.map(function (p, i) { return [p.nom + " (" + nombre(p.valeur) + ")", CATEG[i % CATEG.length]]; })));
      dessiner(c, base({ grid: { left: 8, right: 8, top: 8, bottom: 8 }, xAxis: { type: "value", max: 100, show: false },
                         yAxis: { type: "category", data: [""], show: false }, series: series,
                         tooltip: { trigger: "item", confine: true, formatter: function (p) { return p.seriesName + " : " + p.value + " %"; } } }), 60);
    },
    empile_groupes: function (c, d) {
      var series = d.series.map(function (s, i) {
        return { name: s.nom, type: "bar", stack: "t", data: s.valeurs, barMaxWidth: 26,
                 itemStyle: { color: CATEG[i % CATEG.length], borderColor: "#fff", borderWidth: 2, borderRadius: 4 } };
      });
      c.appendChild(legendeHtml(d.series.map(function (s, i) { return [s.nom, CATEG[i % CATEG.length]]; })));
      dessiner(c, base({ xAxis: { type: "value", splitLine: { lineStyle: { color: C.grille } } },
                         yAxis: axeCat(d.categories, { inverse: true }), series: series,
                         tooltip: { trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: "rgba(0,0,0,0.04)" } }, confine: true } }),
               Math.max(160, 50 + d.categories.length * 36));
    },
    entonnoir: function (c, d) {
      var max = d.etapes[0].valeur || 1, w = el("div", { classe: "entonnoir" });
      d.etapes.forEach(function (e) {
        var p = Math.round(100 * e.valeur / max);
        w.appendChild(el("div", { classe: "barre" }, [el("span", { texte: e.nom }),
          el("div", { classe: "fond" }, [el("div", { classe: "plein", style: "width:" + p + "%" })]),
          el("strong", { texte: nombre(e.valeur) + " · " + p + " %" })]));
      });
      c.appendChild(w);
      c.appendChild(el("p", { classe: "discret", texte: "Fin des appels : " + d.fins.map(function (f) { return f.nom + " " + nombre(f.valeur); }).join(" · ") }));
    },
    flux: function (c, d) {
      var noeuds = {}, liens = d.liens.map(function (l) {
        noeuds["s:" + l.source] = l.source; noeuds["c:" + l.cible] = l.cible;
        return { source: "s:" + l.source, target: "c:" + l.cible, value: l.valeur, decroches: l.decroches };
      });
      c.classList.add("large");
      c.appendChild(legendeHtml([["À gauche : service qui transfère · à droite : service qui reçoit", C.serie]]));
      dessiner(c, base({
        tooltip: { trigger: "item", confine: true, formatter: function (p) {
          if (p.dataType === "edge") return noeuds[p.data.source] + " → " + noeuds[p.data.target] + " : " + p.data.value +
            " transfert(s), " + p.data.decroches + " décroché(s) (" + Math.round(100 * p.data.decroches / p.data.value) + " %)";
          return noeuds[p.name]; } },
        series: [{ type: "sankey", left: 8, right: 120, top: 8, bottom: 8, nodeWidth: 12, nodeGap: 14, draggable: false,
                   data: Object.keys(noeuds).map(function (k) { return { name: k, itemStyle: { color: k[0] === "s" ? C.serie : C.nuit, borderWidth: 0 } }; }),
                   links: liens, lineStyle: { color: "source", opacity: 0.25 },
                   label: { color: C.texte, formatter: function (p) { return noeuds[p.name]; } } }]
      }), Math.max(220, 40 + Object.keys(noeuds).length * 22));
    },
    liste: function (c, d) {
      c.classList.add("large");
      var t = el("table", {}, [el("thead", {}, [el("tr", {}, d.colonnes.map(function (h) { return el("th", { texte: h }); }))]),
        el("tbody", {}, d.lignes.map(function (l) { return el("tr", {}, l.map(function (v) { return el("td", { texte: v }); })); }))]);
      c.appendChild(el("div", { classe: "tableau" }, [t]));
      if (d.total > d.lignes.length) c.appendChild(el("p", { classe: "discret", texte: d.lignes.length + " plus récents sur " + d.total + "." }));
    }
  };

  // ------------------------------------------------------------ page
  function params() {
    var p = new URLSearchParams(new FormData(form));
    if (!form.comparer.checked) p.set("comparer", "non");
    if (p.get("periode") === "dates") {
      p.delete("periode");
      if (!p.get("du") || !p.get("au")) return null;
    } else { p.delete("du"); p.delete("au"); }
    ["type", "service", "numero"].forEach(function (k) { if (!p.get(k)) p.delete(k); });
    return p;
  }
  function remplirSelect(sel, valeurs) {
    var cur = sel.value;
    while (sel.options.length > 1) sel.remove(1);
    valeurs.forEach(function (v) { sel.add(new Option(v, v)); });
    sel.value = valeurs.indexOf(cur) >= 0 ? cur : "";
  }
  function afficher(res) {
    graphes.forEach(function (g) { g.dispose(); }); graphes = [];
    zone.innerHTML = "";
    var ctx = res.contexte;
    remplirSelect(form.service, ctx.services || []);
    remplirSelect(form.numero, ctx.numeros || []);
    var msg = ctx.periode + " · " + nombre(ctx.appels) + " appel(s) · calculé le " + res.calcule_le + " · actualisé toutes les 10 minutes";
    if (ctx.test) msg += ". Aucun appel entrant pour l'instant : les chiffres incluent les appels internes (PBX de test).";
    etat.textContent = msg;
    var IDS = zone.dataset.ids ? zone.dataset.ids.split(",") : null;
    var cartes = res.cartes.filter(function (c) { return IDS ? IDS.indexOf(c.id) >= 0 : c.onglet === ONGLET; });
    if (IDS) cartes.sort(function (a, b) { return IDS.indexOf(a.id) - IDS.indexOf(b.id); });
    var absentes = document.getElementById("absentes"), ul = absentes.querySelector("ul");
    ul.innerHTML = "";
    var nbAbs = 0;
    cartes.forEach(function (c) {
      if (!c.ok) {
        nbAbs++;
        var li = el("li", {}, [el("strong", { texte: c.titre })]);
        li.appendChild(document.createTextNode(" : " + c.manque));
        ul.appendChild(li);
        return;
      }
      var carte = el("section", { classe: "carte", "aria-label": c.titre }, [el("h2", { texte: c.titre })]);
      if (c.aide) carte.appendChild(el("p", { classe: "discret", texte: c.aide }));
      zone.appendChild(carte);
      try { rendus[c.type](carte, c.donnees); }
      catch (e) { carte.appendChild(el("p", { classe: "discret", texte: "Affichage impossible pour cette carte." })); console.error(c.id, e); }
    });
    if (!zone.children.length) {
      zone.appendChild(el("div", { classe: "carte vide large" }, [el("p", { classe: "discret",
        texte: (ONGLET === "conversationnel" || ONGLET === "multilingue")
          ? "Cet onglet se remplit avec l'analyse des conversations (transcription, sujets, synthèse anonymisée). Voir les cartes en attente ci-dessous."
          : "Pas encore assez de données pour cet onglet avec ces filtres." })]));
    }
    absentes.hidden = nbAbs === 0;
    document.getElementById("nb-absentes").textContent = "(" + nbAbs + " carte(s) en attente)";
    if (ONGLET === "conversationnel" || ONGLET === "multilingue") absentes.open = true;
  }
  function charger() {
    var p = params();
    if (!p) { etat.textContent = "Choisissez la date et l'heure de début et de fin."; return; }
    var q = new URLSearchParams(p); q.delete("onglet");
    // Code couleur du type d'appel (entrants, sortants, internes, tous), comme dans le journal
    var sens = { "": "entrant", "sortants": "sortant", "internes": "interne", "tous": "tous" }[p.get("type") || ""] || "entrant";
    zone.dataset.sens = sens; form.dataset.sens = sens;
    history.replaceState(null, "", "?" + p.toString());
    document.querySelectorAll(".onglets a").forEach(function (a) { var t = new URLSearchParams(p); t.set("onglet", a.dataset.onglet); a.href = "?" + t.toString(); });
    // La période choisie suit la personne d'une page de pilotage à l'autre (menu latéral)
    var garde = new URLSearchParams();
    ["periode", "du", "au", "type", "comparer"].forEach(function (k) { if (p.get(k)) garde.set(k, p.get(k)); });
    document.querySelectorAll("a[data-pilote]").forEach(function (a) { a.href = a.dataset.pilote + (garde.toString() ? "?" + garde.toString() : ""); });
    try { sessionStorage.setItem("callplot-periode", garde.toString()); } catch (e) {}
    // « Approfondir cette période » : ouvre Nouvelle analyse avec la même période (et le service choisi)
    var ap = document.getElementById("approfondir");
    if (ap) {
      var a = new URLSearchParams();
      if (p.get("du") && p.get("au")) { a.set("periode", "dates"); a.set("du", p.get("du")); a.set("au", p.get("au")); }
      else a.set("periode", p.get("periode") || "7j");
      if (p.get("service")) a.set("cible", p.get("service"));
      ap.href = "/h/" + HOTEL + "/rapports/analyse?" + a.toString();
    }
    etat.textContent = "Chargement des statistiques…";
    fetch("/h/" + HOTEL + "/stats.json?" + q.toString(), { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(afficher)
      .catch(function () { etat.textContent = "Les statistiques n'ont pas pu être chargées. Rechargez la page dans un instant."; });
    clearTimeout(minuteur);
    minuteur = setTimeout(charger, 10 * 60 * 1000);
  }
  // filtres repris de l'adresse
  var u = new URLSearchParams(location.search);
  if (!location.search) { try { var sv = sessionStorage.getItem("callplot-periode"); if (sv) u = new URLSearchParams(sv); } catch (e) {} }
  // anciennes dates sans heure (2026-12-12) : complétées pour le champ date et heure
  ["du", "au"].forEach(function (k) { var v = u.get(k); if (v && v.indexOf("T") < 0) u.set(k, v + (k === "du" ? "T00:00" : "T23:59")); });
  ["periode", "type", "du", "au"].forEach(function (k) { if (u.get(k) && form[k]) form[k].value = u.get(k); });
  if (u.get("du") && u.get("au")) form.periode.value = "dates";
  if (u.get("comparer") === "non") form.comparer.checked = false;
  ["service", "numero"].forEach(function (k) { if (u.get(k)) { form[k].add(new Option(u.get(k), u.get(k))); form[k].value = u.get(k); } });
  function basculerDates() { document.querySelectorAll(".filtres .dates").forEach(function (l) { l.hidden = form.periode.value !== "dates"; }); }
  basculerDates();
  form.addEventListener("change", function () { basculerDates(); charger(); });
  form.addEventListener("submit", function (e) { e.preventDefault(); charger(); });
  window.addEventListener("resize", function () { graphes.forEach(function (g) { g.resize(); }); });
  charger();
})();
