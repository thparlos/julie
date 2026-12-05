-- 0016 : vérification de l'adresse e-mail obligatoire.
-- Les comptes qui existent au moment de la mise en place sont considérés comme vérifiés (une seule fois :
-- les migrations sont rejouées à chaque déploiement).
create table if not exists etapes_migration (nom text primary key, le timestamptz not null default now());
revoke all on etapes_migration from julie_web;

do $$
begin
  if not exists (select 1 from etapes_migration where nom = '0016_comptes_existants_verifies') then
    update utilisateurs set email_verifie_le = now() where email_verifie_le is null;
    insert into etapes_migration (nom) values ('0016_comptes_existants_verifies');
  end if;
end $$;
