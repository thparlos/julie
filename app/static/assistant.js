/* Assistant CallPlot : bulle de discussion en bas à droite des pages d'une organisation.
   La personne écrit sa demande ; l'assistant répond, propose des boutons vers les pages, ou une action
   (programmer un envoi, lancer une analyse…) qui n'est faite qu'après un clic sur « Confirmer ».
   La conversation est gardée dans l'onglet (sessionStorage), par organisation. */
(function () {
  var racine = document.getElementById('assistant');
  if (!racine) return;
  var hid = racine.dataset.hid, cle = 'callplot-assistant-' + hid;
  var etat = { ouvert: false, messages: [] };
  try { etat = JSON.parse(sessionStorage.getItem(cle)) || etat; } catch (e) {}
  var SUGGESTIONS = (racine.dataset.suggestions || '').split('|').filter(Boolean);

  function el(tag, cls, texte) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (texte != null) e.textContent = texte;
    return e;
  }
  function memoriser() {
    try { sessionStorage.setItem(cle, JSON.stringify({ ouvert: etat.ouvert, messages: etat.messages.slice(-40) })); } catch (e) {}
  }

  // Bouton flottant et panneau
  var bouton = el('button', 'asst-bulle');
  bouton.type = 'button';
  bouton.setAttribute('aria-label', 'Ouvrir l’assistant CallPlot');
  bouton.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>';
  var panneau = el('section', 'asst-panneau');
  panneau.setAttribute('role', 'dialog');
  panneau.setAttribute('aria-label', 'Assistant CallPlot');
  var tete = el('div', 'asst-tete');
  var titre = el('div', 'asst-titre');
  titre.appendChild(el('strong', null, 'Assistant CallPlot'));
  titre.appendChild(el('span', null, 'Dites ce que vous voulez obtenir'));
  var effacer = el('button', 'asst-icone', '↺'); effacer.type = 'button'; effacer.title = 'Nouvelle conversation';
  effacer.setAttribute('aria-label', 'Nouvelle conversation');
  var fermer = el('button', 'asst-icone', '×'); fermer.type = 'button'; fermer.setAttribute('aria-label', 'Fermer');
  tete.appendChild(titre); tete.appendChild(effacer); tete.appendChild(fermer);
  var fil = el('div', 'asst-fil'); fil.setAttribute('aria-live', 'polite');
  var form = el('form', 'asst-saisie');
  var zone = el('textarea'); zone.rows = 1; zone.maxLength = 2000;
  zone.placeholder = 'Ex. : un CR par e-mail chaque lundi';
  zone.setAttribute('aria-label', 'Votre demande');
  var envoyer = el('button', 'btn petit', 'Envoyer'); envoyer.type = 'submit';
  form.appendChild(zone); form.appendChild(envoyer);
  panneau.appendChild(tete); panneau.appendChild(fil); panneau.appendChild(form);
  racine.appendChild(panneau); racine.appendChild(bouton);

  function ouvrir(o) {
    etat.ouvert = o; racine.classList.toggle('ouvert', o); memoriser();
    bouton.setAttribute('aria-expanded', o ? 'true' : 'false');
    if (o) { rendre(); setTimeout(function () { zone.focus(); }, 30); }
  }
  bouton.addEventListener('click', function () { ouvrir(!etat.ouvert); });
  fermer.addEventListener('click', function () { ouvrir(false); bouton.focus(); });
  effacer.addEventListener('click', function () { etat.messages = []; memoriser(); rendre(); zone.focus(); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && etat.ouvert) ouvrir(false); });

  function carteProposition(m, p) {
    var c = el('div', 'asst-prop' + (p.danger ? ' danger' : ''));
    c.appendChild(el('strong', null, p.titre));
    var dl = el('dl');
    (p.details || []).forEach(function (d) { dl.appendChild(el('dt', null, d.nom)); dl.appendChild(el('dd', null, d.valeur)); });
    c.appendChild(dl);
    if (p.resultat) {
      var r = el('div', 'asst-resultat ' + (p.resultat.ok ? 'ok' : 'ko'), p.resultat.texte);
      c.appendChild(r);
      if (p.resultat.lien) { var a = el('a', 'btn2 petit', p.resultat.lien.titre); a.href = p.resultat.lien.url; c.appendChild(a); }
      return c;
    }
    if (p.annule) { c.appendChild(el('div', 'asst-resultat', 'Annulé.')); return c; }
    var lg = el('div', 'asst-actions');
    var ok = el('button', p.danger ? 'btn btn-danger petit' : 'btn petit', p.bouton || 'Confirmer'); ok.type = 'button';
    var non = el('button', 'btn3 petit', 'Annuler'); non.type = 'button';
    ok.addEventListener('click', function () {
      ok.disabled = non.disabled = true;
      ok.textContent = p.action === 'lancer_analyse' || p.action === 'envoyer_compte_rendu' ? 'Rédaction en cours (jusqu’à une minute)…' : 'Un instant…';
      appeler('/h/' + hid + '/assistant/confirmer', { jeton: p.jeton }).then(function (r) {
        p.resultat = { ok: !!r.ok, texte: r.texte || 'Erreur.', lien: r.lien };
      }).catch(function () {
        p.resultat = { ok: false, texte: 'Le serveur ne répond pas. Réessayez dans un instant.' };
      }).then(function () {
        if (p.resultat.ok) delete p.jeton;
        memoriser(); rendre();
      });
    });
    non.addEventListener('click', function () { p.annule = true; delete p.jeton; memoriser(); rendre(); });
    lg.appendChild(ok); lg.appendChild(non); c.appendChild(lg);
    return c;
  }

  function rendre() {
    fil.innerHTML = '';
    if (!etat.messages.length) {
      var acc = el('div', 'asst-msg assistant');
      acc.appendChild(el('p', null, 'Bonjour ! Je peux programmer un compte rendu par e-mail, lancer une analyse, '
        + 'vous donner vos chiffres ou vous emmener sur la bonne page. Que voulez-vous obtenir ?'));
      fil.appendChild(acc);
      var sug = el('div', 'asst-suggestions');
      SUGGESTIONS.forEach(function (s) {
        var b = el('button', 'puce-ex', s); b.type = 'button';
        b.addEventListener('click', function () { demander(s); });
        sug.appendChild(b);
      });
      fil.appendChild(sug);
    }
    etat.messages.forEach(function (m) {
      var b = el('div', 'asst-msg ' + m.role + (m.erreur ? ' erreur' : ''));
      b.appendChild(el('p', null, m.content));
      if (m.liens && m.liens.length) {
        var l = el('div', 'asst-liens');
        m.liens.forEach(function (x) { var a = el('a', 'btn2 petit', x.titre + ' →'); a.href = x.url; l.appendChild(a); });
        b.appendChild(l);
      }
      (m.propositions || []).forEach(function (p) { b.appendChild(carteProposition(m, p)); });
      fil.appendChild(b);
    });
    if (etat.attente) fil.appendChild(el('div', 'asst-msg assistant attente-ia', 'L’assistant réfléchit…'));
    fil.scrollTop = fil.scrollHeight;
  }

  function appeler(url, corps) {
    return fetch(url, { method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' }, body: JSON.stringify(corps)
    }).then(function (r) {
      return r.json().catch(function () { return { ok: false, texte: 'Réponse inattendue du serveur (' + r.status + ').' }; });
    });
  }

  function demander(texte) {
    texte = (texte || '').trim();
    if (!texte || etat.attente) return;
    etat.messages.push({ role: 'user', content: texte });
    etat.attente = true; zone.value = ''; envoyer.disabled = true; rendre();
    // les données lues par l'assistant (chiffres…) repartent avec ses réponses : il garde le fil d'un message à l'autre
    var historique = etat.messages.map(function (m) {
      return m.memo && m.memo.length ? { role: m.role, content: m.content, memo: m.memo } : { role: m.role, content: m.content };
    }).slice(-12);
    appeler('/h/' + hid + '/assistant', { messages: historique }).then(function (r) {
      etat.messages.push({ role: 'assistant', content: r.texte || 'Je n’ai pas de réponse.', liens: r.liens || [],
                           propositions: r.propositions || [], memo: r.memo || [] });
    }).catch(function () {
      etat.messages.push({ role: 'assistant', content: 'Le serveur ne répond pas. Réessayez dans un instant.', erreur: true });
    }).then(function () {
      etat.attente = false; envoyer.disabled = false; memoriser(); rendre(); zone.focus();
    });
  }

  form.addEventListener('submit', function (e) { e.preventDefault(); demander(zone.value); });
  zone.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); demander(zone.value); }
  });
  zone.addEventListener('input', function () { zone.style.height = 'auto'; zone.style.height = Math.min(zone.scrollHeight, 120) + 'px'; });
  etat.attente = false;
  if (etat.ouvert) ouvrir(true);
})();
