-- 0031 : extraction des demandes, dans la même passe que la synthèse, pendant que la transcription existe encore.
-- Première brique du suivi des demandes (spécification « Demandes à suivre », décembre 2026).
-- Ce que le modèle a lu dans un appel, rien de plus : chaque besoin exprimé par le client (réservation, devis…),
-- ce qui a été conclu, qui doit faire quoi et pour quand. Un champ que le client n'a pas dit reste vide (= inconnu).
-- Les demandes à suivre (ouverture, rapprochement accepté, état, décisions) viendront dans une migration suivante :
-- ici, seulement les faits extraits, versionnés, pour savoir ce que chaque appel a réellement pu fournir.
-- Pas de nom, pas de numéro : une référence (devis, réservation) n'est gardée que sous forme d'empreinte HMAC.
-- Lues et écrites seulement par julie_admin.

-- Un passage d'un appel dans l'extracteur. Distingue « rien à lire » de « rien trouvé ».
create table if not exists extractions (
  appel_id        bigint not null references appels(id) on delete cascade,
  hotel_id        uuid not null references hotels(id) on delete cascade,
  schema_version  text not null,
  moteur          text,
  statut          text not null check (statut in ('pas_de_conversation', 'synthese_sans_demande', 'demandes_extraites')),
  cree_le         timestamptz not null default now(),
  primary key (appel_id, schema_version)
);
create index if not exists extractions_hotel on extractions (hotel_id, cree_le);

-- Un besoin identifiable dans un appel. Un appel peut en contenir plusieurs.
create table if not exists demandes_extraites (
  id                  bigint generated always as identity primary key,
  appel_id            bigint not null references appels(id) on delete cascade,
  hotel_id            uuid not null references hotels(id) on delete cascade,
  schema_version      text not null,
  rang                int not null,                       -- ordre dans l'appel (1, 2…)
  -- proposition du modèle : nouvelle demande, suite d'une demande d'un appel précédent du même contact, ou incertain.
  -- Ce n'est qu'une proposition : l'acceptation (indice positif obligatoire) se fera par règle, plus tard.
  lien_type           text not null check (lien_type in ('nouvelle', 'suite_de', 'incertain')),
  lien_demande_id     bigint references demandes_extraites(id) on delete set null,
  lien_raison         text,
  objet               text not null check (objet in ('nouvelle_reservation', 'modification', 'annulation', 'devis',
                                                     'information', 'reclamation', 'indetermine')),
  prestation          text check (prestation in ('hebergement', 'seminaire', 'groupe', 'evenement', 'restaurant',
                                                 'spa', 'autre')),
  service             text,
  date_arrivee        date,
  date_depart         date,
  chambres            int check (chambres between 0 and 1000),
  nuits               int check (nuits between 0 and 365),
  participants        int check (participants between 0 and 10000),
  montant_annonce     numeric(12, 2),
  montant_unite       text check (montant_unite in ('total', 'par_nuit', 'par_chambre_nuit', 'par_personne')),
  reference_empreinte text,                               -- HMAC d'un numéro de devis ou de réservation cité
  conclusion          text not null check (conclusion in ('commande_confirmee', 'refusee_par_hotel', 'declinee_par_client',
                                                          'reponse_apportee', 'action_convenue', 'issue_inconnue')),
  client_relance      boolean not null default false,     -- le client dit attendre encore quelque chose de promis
  justification       text not null,                      -- reformulation fidèle et anonymisée, affichée comme telle
  etape               int,                                -- étape du parcours où la demande est exprimée
  cree_le             timestamptz not null default now(),
  unique (appel_id, schema_version, rang)
);
create index if not exists demandes_extraites_hotel on demandes_extraites (hotel_id, cree_le);

-- Ce qui a été convenu pour une demande : qui doit faire quoi, par quel canal, pour quand.
create table if not exists actions_extraites (
  id                  bigint generated always as identity primary key,
  demande_extraite_id bigint not null references demandes_extraites(id) on delete cascade,
  qui                 text check (qui in ('hotel', 'client', 'tiers')),            -- vide = on ne sait pas qui
  quoi                text not null check (quoi in ('rappeler', 'envoyer_devis', 'envoyer_information',
                                                    'verifier_disponibilite', 'transmettre', 'autre')),
  canal               text check (canal in ('telephone', 'email', 'sms')),
  echeance            date,
  echeance_heure      time,
  echeance_texte      text,                               -- les mots du client ou de l'hôtel (« d'ici mercredi »)
  service             text
);
create index if not exists actions_extraites_demande on actions_extraites (demande_extraite_id);

alter table extractions enable row level security;          -- aucune politique : lu seulement par le serveur
alter table demandes_extraites enable row level security;
alter table actions_extraites enable row level security;
revoke all on extractions, demandes_extraites, actions_extraites from julie_web;
