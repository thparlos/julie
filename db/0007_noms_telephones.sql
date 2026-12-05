-- 0007 : par défaut, chaque téléphone est affiché sous son nom dans le standard.
-- Les services pré-remplis selon l'activité qui ne servent à rien sont retirés,
-- puis chaque téléphone sans nom affiché reçoit son nom Yeastar (ou « Poste 1001 »).
delete from services s
 where not exists (select 1 from postes p where p.service_id = s.id)
   and not exists (select 1 from etapes e where e.service_id = s.id);

insert into services (hotel_id, nom)
select distinct hotel_id, coalesce(nullif(btrim(regexp_replace(nom_yeastar, '\s*<[^>]*>\s*$', '')), ''), 'Poste ' || numero)
  from postes where service_id is null and valable_au is null
on conflict (hotel_id, nom) do nothing;

update postes p set service_id = s.id from services s
 where p.service_id is null and p.valable_au is null and s.hotel_id = p.hotel_id
   and s.nom = coalesce(nullif(btrim(regexp_replace(p.nom_yeastar, '\s*<[^>]*>\s*$', '')), ''), 'Poste ' || p.numero);

update etapes e set service_id = p.service_id from postes p
 where e.poste_id = p.id and e.service_id is null and p.valable_au is null;

delete from stats_cache;
