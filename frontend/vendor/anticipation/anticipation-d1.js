// Module « anticipation » : votes et propositions dans Cloudflare D1 (ou tout objet qui imite son API :
// prepare().bind().all()/first()/run()). Tables : schema.sql. La colonne `user_id` reçoit l'identifiant du compte
// fourni par le produit ; le produit peut y ajouter sa clé étrangère vers sa table de comptes.
export function stockageD1(db) {
  return {
    async mesVotes(compte) {
      const { results } = await db.prepare('SELECT card_id FROM anticipation_votes WHERE user_id = ?').bind(compte).all();
      return results.map((r) => r.card_id);
    },
    // Total par carte, tous comptes confondus. Aucun nom de compte n'en sort.
    async totaux() {
      const { results } = await db.prepare('SELECT card_id, COUNT(*) AS n FROM anticipation_votes GROUP BY card_id').all();
      return Object.fromEntries(results.map((r) => [r.card_id, r.n]));
    },
    async voter(compte, cardId) {
      await db.prepare('INSERT OR IGNORE INTO anticipation_votes (user_id, card_id) VALUES (?, ?)').bind(compte, cardId).run();
    },
    async retirer(compte, cardId) {
      await db.prepare('DELETE FROM anticipation_votes WHERE user_id = ? AND card_id = ?').bind(compte, cardId).run();
    },
    async propositionsDuJour(compte) {
      const r = await db.prepare(
        "SELECT COUNT(*) AS n FROM anticipation_proposals WHERE user_id = ? AND created_at >= datetime('now', '-1 day')",
      ).bind(compte).first();
      return r?.n ?? 0;
    },
    async ajouterProposition(compte, { titre, onglet, description }) {
      const r = await db.prepare('INSERT INTO anticipation_proposals (user_id, titre, onglet, description) VALUES (?, ?, ?, ?)')
        .bind(compte, titre, onglet, description).run();
      return r.meta?.last_row_id ?? null;
    },
    async propositions(compte) {
      const { results } = await db.prepare(
        'SELECT id, titre, onglet, statut, created_at FROM anticipation_proposals WHERE user_id = ? ORDER BY id DESC LIMIT 50',
      ).bind(compte).all();
      return results;
    },
  };
}
