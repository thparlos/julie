-- 0030 : un numéro court n'est ajouté aux téléphones que s'il existe dans le standard.
-- numeros_standard : numéros des postes, files, groupes et menus lus dans le standard (null : pas encore lu).
-- Les numéros ajoutés à tort (codes, numéros abrégés…) sont retirés à la prochaine lecture du standard.
alter table pbx_connexions add column if not exists numeros_standard text[];
update pbx_connexions set config_maj_le = null;          -- relire le standard au prochain passage
