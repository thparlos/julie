-- 0032 : suivi des demandes (spécification « Demandes à suivre », décembre 2026), deuxième brique.
-- 0031 garde ce que le modèle a lu dans chaque appel. Ici : la demande suivie dans le temps, ses liens avec les appels,
-- ce qu'il faut faire, les faits datés (jamais modifiés) et les décisions du moteur de règles, figées avec leurs critères.
-- Pas de colonne d'état sur la demande : l'état est recalculé à partir des événements, et chaque changement d'état
-- laisse une ligne dans « decisions ». Pas de nom, pas de numéro, pas de transcription : des références et des faits.
-- Les heures sont en heure locale de l'organisation, comme appels.debut.
-- Lues et écrites seulement par julie_admin.

-- Un besoin identifiable, suivi jusqu'à sa résolution.
create table if not exists demandes (
  id                  bigint generated always as identity primary key,
  hotel_id            uuid not null references hotels(id) on delete cascade,
  contact_empreinte   text,                               -- empreinte du correspondant ; vide si inexploitable
  objet               text not null,
  prestation          text,
  service             text,
  date_arrivee        date,
  date_depart         date,
  chambres            int,
  nuits               int,
  participants        int,
  montant_annonce     numeric(12, 2),
  montant_unite       text,
  montant_estime      numeric(12, 2),                     -- calculé hors du modèle (étape suivante)
  montant_confirme    numeric(12, 2),                     -- déclaré par l'équipe
  reference_empreinte text,
  conclusion_origine  text,                               -- conclusion de l'appel qui a ouvert la demande
  justification       text,                               -- reformulation anonymisée de l'appel d'origine
  appel_origine_id    bigint references appels(id) on delete set null,
  rang_origine        int,
  schema_version      text,
  creee_par           text not null default 'extraction' check (creee_par in ('extraction', 'equipe')),
  ouverte_le          timestamp not null,
  cree_le             timestamptz not null default now()
);
create index if not exists demandes_hotel on demandes (hotel_id, ouverte_le);
create index if not exists demandes_contact on demandes (hotel_id, contact_empreinte);

-- Le lien entre une demande et un appel. « propose » : à trancher par l'équipe ; « refuse » : écarté.
create table if not exists demande_appels (
  demande_id          bigint not null references demandes(id) on delete cascade,
  appel_id            bigint not null references appels(id) on delete cascade,
  rang                int,                                -- rang de la demande extraite dans cet appel
  etape               int,
  role                text not null check (role in ('origine', 'suite', 'confirmation')),
  certitude           text not null check (certitude in ('certain', 'propose', 'refuse')),
  source              text not null check (source in ('regle', 'extraction', 'equipe')),
  justification       text,                               -- indices du rapprochement, ou raison du doute
  cree_le             timestamptz not null default now(),
  primary key (demande_id, appel_id)
);
create index if not exists demande_appels_appel on demande_appels (appel_id);

-- Une chose à faire pour une demande.
create table if not exists actions (
  id                  bigint generated always as identity primary key,
  demande_id          bigint not null references demandes(id) on delete cascade,
  qui                 text not null check (qui in ('hotel', 'client', 'tiers', 'inconnu')),
  quoi                text not null,
  canal               text not null check (canal in ('telephone', 'email', 'sms', 'inconnu')),
  echeance            date,
  echeance_heure      time,
  precision           text not null check (precision in ('heure', 'jour', 'aucune')),
  echeance_texte      text,
  appel_id            bigint references appels(id) on delete set null,
  source              text not null check (source in ('extraction', 'regle', 'equipe')),
  cree_le             timestamp not null                  -- heure locale de l'appel qui l'a fait naître
);
create index if not exists actions_demande on actions (demande_id);

-- Un fait daté, jamais modifié ni effacé. « cle » rend un réimport sans effet (vide pour les réponses de l'équipe).
create table if not exists evenements_suivi (
  id                  bigint generated always as identity primary key,
  demande_id          bigint not null references demandes(id) on delete cascade,
  action_id           bigint references actions(id) on delete set null,
  type                text not null check (type in ('ouverte', 'lien_ajoute', 'lien_refuse', 'tentative_sortante',
                        'contact_sortant', 'contact_entrant', 'synthese_ajoutee', 'echeance_atteinte',
                        'confirmation_observee', 'refus_observe', 'action_declaree_faite', 'correction_equipe')),
  survenu_le          timestamp not null,
  source              text not null check (source in ('yeastar', 'extraction', 'equipe', 'systeme')),
  appel_id            bigint references appels(id) on delete set null,
  utilisateur_id      uuid,
  detail              jsonb not null default '{}',
  cle                 text unique,
  cree_le             timestamptz not null default now()
);
create index if not exists evenements_suivi_demande on evenements_suivi (demande_id, survenu_le);

-- Un changement d'état d'une demande, figé : ce que CallPlot savait à cet instant, pour rejouer et juger.
create table if not exists decisions (
  id                  bigint generated always as identity primary key,
  demande_id          bigint not null references demandes(id) on delete cascade,
  decide_le           timestamp not null,
  etat_avant          text,
  etat_apres          text not null check (etat_apres in ('a_traiter', 'a_verifier', 'en_attente_client',
                                                         'close_reservee', 'close_sans_suite')),
  regle               text not null,
  regle_version       int not null,
  phrase              text not null,                      -- phrase de la règle, en français
  question            text,                               -- question posée à l'équipe (« à vérifier »)
  criteres            jsonb not null,                     -- valeur, provenance, limite, rôle, rempli
  evenements          jsonb not null,                     -- références des événements et appels connus
  attribution         text check (attribution in ('confirmee_apres_rappel', 'resolue_sans_rappel')),
  moteur_version      text not null,
  schema_version      text,
  modele              text,
  cree_le             timestamptz not null default now()
);
create index if not exists decisions_demande on decisions (demande_id, id);

-- Le retour de l'équipe sur une fiche : deux réponses indépendantes, rattachées à la décision qui a créé la fiche.
create table if not exists retours (
  id                  bigint generated always as identity primary key,
  decision_id         bigint not null references decisions(id) on delete cascade,
  demande_id          bigint not null references demandes(id) on delete cascade,
  utilisateur_id      uuid,
  pertinence          text check (pertinence in ('oui', 'non', 'impossible')),
  critere             text,                               -- ligne du tableau désignée comme fausse
  correction          text check (correction in ('mauvais_motif', 'deja_traitee', 'transfert_repris',
                                                 'mauvais_rapprochement', 'client_devait_rappeler', 'autre')),
  suite               text check (suite in ('tentative', 'client_joint', 'reservee', 'abandonnee',
                                            'reservee_ailleurs', 'reservee_par_le_client', 'autre')),
  montant             numeric(12, 2),
  commentaire         text,
  cree_le             timestamptz not null default now()
);
create index if not exists retours_decision on retours (decision_id);

-- Appels déjà passés dans le suivi : une nouvelle analyse du même appel ne rouvre ni ne duplique rien.
create table if not exists suivi_integrations (
  appel_id            bigint primary key references appels(id) on delete cascade,
  schema_version      text not null,
  integre_le          timestamptz not null default now()
);

-- L'état du moment : la dernière décision de chaque demande.
create or replace view v_demandes_etat as
  select distinct on (d.demande_id) d.demande_id, d.etat_apres as etat, d.regle, d.regle_version, d.decide_le,
         d.question, d.id as decision_id
    from decisions d
   order by d.demande_id, d.id desc;

alter table demandes enable row level security;            -- aucune politique : lu seulement par le serveur
alter table demande_appels enable row level security;
alter table actions enable row level security;
alter table evenements_suivi enable row level security;
alter table decisions enable row level security;
alter table retours enable row level security;
alter table suivi_integrations enable row level security;
revoke all on demandes, demande_appels, actions, evenements_suivi, decisions, retours, suivi_integrations,
              v_demandes_etat from julie_web;
