-- Module « anticipation » : votes et propositions. Les cartes ne sont PAS en base : elles vivent dans le cards.json du
-- produit (versionné avec son code) ; seuls les choix des comptes sont ici.
-- `user_id` = identifiant du compte du produit. Un produit à comptes peut ajouter `REFERENCES users(id)` dans sa copie
-- de ce schéma, et doit effacer ces lignes quand il supprime un compte.

-- Un vote = un compte + une carte (clé primaire : pas de double vote).
CREATE TABLE IF NOT EXISTS anticipation_votes (
  user_id INTEGER NOT NULL,
  card_id TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (user_id, card_id)
);

CREATE TABLE IF NOT EXISTS anticipation_proposals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  titre TEXT NOT NULL,
  onglet TEXT NOT NULL,
  description TEXT NOT NULL,
  statut TEXT NOT NULL DEFAULT 'nouvelle',
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_anticipation_proposals_user ON anticipation_proposals (user_id, id);
