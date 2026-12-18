-- 0036 : « doublon d'une autre fiche » parmi les motifs de correction du retour de l'équipe.
alter table retours drop constraint if exists retours_correction_check;
alter table retours add constraint retours_correction_check check (correction in (
  'mauvais_motif', 'deja_traitee', 'transfert_repris', 'mauvais_rapprochement', 'client_devait_rappeler', 'doublon',
  'autre'));
