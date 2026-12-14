// Module « anticipation » : votes et propositions EN MÉMOIRE (tests, produit d'exemple, démo). Rien ne survit à un
// redémarrage : à ne pas utiliser pour de vrais comptes. Même contrat que anticipation-d1.js.
export function stockageMemoire({ maintenant = () => Date.now() } = {}) {
  const votes = new Map();      // compte → Set(cardId)
  const propositions = [];      // { id, compte, titre, onglet, description, statut, cree_a }
  const de = (compte) => { const k = String(compte); if (!votes.has(k)) votes.set(k, new Set()); return votes.get(k); };
  return {
    async mesVotes(compte) { return [...de(compte)]; },
    async totaux() {
      const t = {};
      for (const s of votes.values()) for (const id of s) t[id] = (t[id] || 0) + 1;
      return t;
    },
    async voter(compte, cardId) { de(compte).add(cardId); },
    async retirer(compte, cardId) { de(compte).delete(cardId); },
    async propositionsDuJour(compte) {
      const depuis = maintenant() - 24 * 3600 * 1000;
      return propositions.filter((p) => p.compte === String(compte) && p.cree_a >= depuis).length;
    },
    async ajouterProposition(compte, { titre, onglet, description }) {
      const id = propositions.length + 1;
      propositions.push({ id, compte: String(compte), titre, onglet, description, statut: 'nouvelle', cree_a: maintenant() });
      return id;
    },
    async propositions(compte) {
      return propositions.filter((p) => p.compte === String(compte)).reverse().slice(0, 50)
        .map(({ id, titre, onglet, statut, cree_a }) => ({ id, titre, onglet, statut, created_at: new Date(cree_a).toISOString() }));
    },
  };
}
