-- 0004 : analyse des conversations (transcription, synthèse anonymisée, sujets, langues)
-- L'audio n'est jamais écrit sur disque : il est téléchargé en mémoire, transcrit, puis oublié.
-- La transcription brute n'est pas gardée non plus : seules la synthèse et les sujets restent.

-- Activation par hôtel (désactivée par défaut : l'analyse a un coût)
alter table hotels add column if not exists transcription boolean not null default false;
alter table hotels add column if not exists transcription_depuis timestamptz;

-- Suivi du traitement : volume audio et coût estimé, pour le plafond journalier et la facture
alter table traitements_audio add column if not exists cree_le timestamptz not null default now();
alter table traitements_audio add column if not exists secondes_audio int;
alter table traitements_audio add column if not exists fichiers int;
alter table traitements_audio add column if not exists jetons_entree int;
alter table traitements_audio add column if not exists jetons_sortie int;
alter table traitements_audio add column if not exists cout_euros numeric(10, 5);
create index if not exists traitements_statut on traitements_audio (statut, hotel_id);
create index if not exists traitements_maj on traitements_audio (maj_le);

-- Toutes les langues entendues pendant l'appel (code ISO 639-1), la principale étant syntheses.langue
alter table syntheses add column if not exists langues text[] not null default '{}';

-- Une question à laquelle l'appel n'a pas apporté de réponse
alter table sujets add column if not exists repondu boolean;
alter table sujets_catalogue add column if not exists cree_le timestamptz not null default now();
