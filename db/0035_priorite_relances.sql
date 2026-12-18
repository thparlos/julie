-- 0035 : priorité des demandes à suivre et relances du client.
-- Deux nouveaux faits : « relance_client » (le même contact rappelle l'hôtel sans que l'appel soit rattaché à la
-- demande : appel non décroché, ou décroché sans contenu analysé) et « action_a_faire_confirmee » (l'équipe confirme
-- qu'une action promise hors téléphone reste à faire).
-- Chaque décision fige aussi une priorité (haute, suivre, courant) et les faits qui l'ont produite.
alter table evenements_suivi drop constraint if exists evenements_suivi_type_check;
alter table evenements_suivi add constraint evenements_suivi_type_check check (type in (
  'ouverte', 'lien_ajoute', 'lien_refuse', 'tentative_sortante', 'contact_sortant', 'contact_entrant',
  'synthese_ajoutee', 'echeance_atteinte', 'confirmation_observee', 'refus_observe', 'action_declaree_faite',
  'correction_equipe', 'relance_client', 'action_a_faire_confirmee'));

alter table decisions add column if not exists priorite text check (priorite in ('haute', 'suivre', 'courant'));
alter table decisions add column if not exists priorite_libelle text;
alter table decisions add column if not exists priorite_faits jsonb;

-- Vue distincte de v_demandes_etat : 0032 redéfinit celle-ci à chaque déploiement avec ses colonnes d'origine.
create or replace view v_demandes_suivi as
  select distinct on (d.demande_id) d.demande_id, d.etat_apres as etat, d.regle, d.regle_version, d.decide_le,
         d.question, d.id as decision_id, d.priorite, d.priorite_libelle
    from decisions d
   order by d.demande_id, d.id desc;
revoke all on v_demandes_suivi from julie_web;
