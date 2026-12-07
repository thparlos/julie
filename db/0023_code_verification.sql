-- 0023 : confirmation de l'adresse e-mail par un code à 8 chiffres saisi sur le site.
-- L'ancien lien à usage unique était parfois « consommé » avant la personne par les filtres de messagerie
-- (Outlook Safe Links, antivirus, aperçus de liens) qui ouvrent les liens des e-mails pour les analyser :
-- la personne voyait alors « Lien expiré ». Un code ne peut être utilisé qu'en le tapant sur la page.
-- Un seul code en cours par compte ; seule son empreinte (HMAC) est gardée.

create table if not exists codes_verification (
  utilisateur_id uuid primary key references utilisateurs(id) on delete cascade,
  code_hash      text not null,
  cree_le        timestamptz not null default now(),
  expire_le      timestamptz not null,
  tentatives     int not null default 0,          -- essais faux sur ce code (5 au plus)
  suite          text not null default '/'        -- page ouverte après la confirmation
);
alter table codes_verification enable row level security;   -- lu seulement par julie_admin
revoke all on codes_verification from julie_web;

-- Connexion sans mot de passe : même principe, un code à 8 chiffres (valable 15 minutes) au lieu d'un lien.
create table if not exists codes_connexion (
  utilisateur_id uuid primary key references utilisateurs(id) on delete cascade,
  code_hash      text not null,
  cree_le        timestamptz not null default now(),
  expire_le      timestamptz not null,
  tentatives     int not null default 0,
  suite          text not null default '/'
);
alter table codes_connexion enable row level security;
revoke all on codes_connexion from julie_web;
