-- 0024 : récupération des enregistrements découplée de l'analyse.
-- Le standard Yeastar garde un nombre limité de minutes d'enregistrement ; plein, il efface les plus anciens.
-- CallPlot récupère donc chaque enregistrement dans les minutes qui suivent l'appel et le garde, chiffré, dans
-- un tampon privé le temps de l'analyser (plafond journalier compris). Au plus JULIE_TAMPON_HEURES (48 h par
-- défaut) : passé ce délai, le fichier est supprimé sans être analysé (statut « expire »). Dès que l'appel est
-- analysé, en échec définitif ou abandonné, son audio est supprimé du tampon.

-- Nouveaux statuts : « recupere » (audio dans le tampon, analyse à venir) et « expire » (non analysé à temps).
alter table traitements_audio drop constraint if exists traitements_audio_statut_check;
alter table traitements_audio add constraint traitements_audio_statut_check
  check (statut in ('attendu', 'recupere', 'en_cours', 'traite', 'absent', 'erreur', 'expire'));
alter table traitements_audio add column if not exists recupere_le timestamptz;

create table if not exists tampon_audio (
  id            bigint generated always as identity primary key,
  traitement_id bigint not null references traitements_audio(id) on delete cascade,
  hotel_id      uuid not null references hotels(id) on delete cascade,
  record_id     text not null,                 -- identifiant de l'enregistrement chez Yeastar
  heure         text,                          -- champ « time » de Yeastar (ordre des parties d'un appel)
  duree_s       int,
  mime          text not null,
  taille        int not null,                  -- octets audio en clair
  contenu       bytea not null,                -- AES-256-GCM, clé dérivée de JULIE_CHIFFREMENT (hors base)
  cree_le       timestamptz not null default now(),
  unique (traitement_id, record_id)
);
create index if not exists tampon_audio_cree on tampon_audio (cree_le);
alter table tampon_audio enable row level security;     -- aucune politique : illisible par le site
revoke all on tampon_audio from julie_web;

-- Remplissage des enregistrements sur le standard (mesuré une fois par heure).
alter table pbx_connexions add column if not exists enreg_quota_min int not null default 500;
alter table pbx_connexions add column if not exists enreg_minutes int;
alter table pbx_connexions add column if not exists enreg_fichiers int;
alter table pbx_connexions add column if not exists enreg_couverture_h numeric(8, 1);   -- heures gardées par le standard
alter table pbx_connexions add column if not exists enreg_maj_le timestamptz;
