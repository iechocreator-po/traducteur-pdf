import Foundation

// Épopée E16 « Illustrer un récit traduit » — miroir des schémas Pydantic (backend/app/models/schemas.py).
// Le port macOS couvre l'extraction des scènes et la lecture/copie des prompts Midjourney ; la fiche visuelle, les
// images et les moteurs d'image restent sur le web (voir CLAUDE.md et la carte E16).

nonisolated struct SceneIllustrable: Codable, Identifiable {
    let id: String
    let titre: String
    let lieu: String
    let personnages: [String]
    let action: String
    let ambiance: String
    let descriptionVisuelle: String

    enum CodingKeys: String, CodingKey {
        case id, titre, lieu, personnages, action, ambiance
        case descriptionVisuelle = "description_visuelle"
    }
}

nonisolated struct IllustrationChapitre: Codable, Identifiable {
    let index: Int
    let titre: String
    let etape: String
    let scenes: [SceneIllustrable]
    let analyse: Bool

    var id: Int { index }
}

nonisolated struct EtatJobIllustration: Codable {
    let jobId: String
    let statut: String
    let chapitres: [IllustrationChapitre]
    let etapesCompletees: Int
    let totalEtapes: Int
    let erreurs: [String]

    enum CodingKeys: String, CodingKey {
        case jobId = "job_id"
        case statut, chapitres, erreurs
        case etapesCompletees = "etapes_completees"
        case totalEtapes = "total_etapes"
    }

    /// Statuts après lesquels le job n'avancera plus sans action de l'utilisateur.
    var estFini: Bool { ["termine", "erreur", "annule", "en_pause"].contains(statut) }
}

nonisolated struct PromptIllustration: Codable, Identifiable {
    let id: String
    let chapitre: Int
    let titreChapitre: String
    let titre: String
    let prompt: String

    enum CodingKeys: String, CodingKey {
        case id, chapitre, titre, prompt
        case titreChapitre = "titre_chapitre"
    }
}

nonisolated struct PromptsIllustrationReponse: Codable {
    let prompts: [PromptIllustration]
}
