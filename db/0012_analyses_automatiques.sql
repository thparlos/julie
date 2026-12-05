-- 0012 : analyses automatiques. Un envoi programmé peut être le compte rendu complet ou une analyse
-- personnalisée (demande écrite), chaque jour, chaque semaine, chaque mois ou une seule fois, à l'heure choisie,
-- sur une période et des téléphones choisis. Le coût IA de chaque document est gardé.
alter table comptes_rendus_programmes add column if not exists modele text not null default 'complet';
alter table comptes_rendus_programmes add column if not exists demande text;
alter table comptes_rendus_programmes add column if not exists jour int;
alter table comptes_rendus_programmes add column if not exists heure int not null default 7;
alter table comptes_rendus_programmes add column if not exists minute int not null default 0;
alter table comptes_rendus_programmes add column if not exists couverture text not null default 'auto';
alter table comptes_rendus_programmes add column if not exists cibles text[] not null default '{}';
alter table comptes_rendus_programmes drop constraint if exists comptes_rendus_programmes_frequence_check;
alter table comptes_rendus_programmes add constraint comptes_rendus_programmes_frequence_check
  check (frequence in ('hebdo', 'mensuel', 'quotidien', 'unique'));
alter table documents add column if not exists cout_euros numeric(10, 5) not null default 0;
