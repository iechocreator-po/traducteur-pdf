import Foundation

nonisolated struct HealthResponse: Codable {
    let statut: String
    let ollamaAccessible: String

    enum CodingKeys: String, CodingKey {
        case statut
        case ollamaAccessible = "ollama_accessible"
    }
}

nonisolated struct ModelesResponse: Codable {
    let modeles: [String]
    /// Ceux de `modeles` qui envoient le texte hors du poste (listés seulement avec consentement).
    let cloud: [String]?
    /// Modèles recommandés installés, dans l'ordre (backend : settings.MODELES_RECOMMANDES).
    let recommandes: [ModeleRecommande]?
    /// Modèle à présélectionner.
    let defaut: String?
}

nonisolated struct ModeleRecommande: Codable, Hashable {
    let nom: String
    let usage: String     // "qualite" | "rapidite"
    let libelle: String
}

/// Consentement aux modèles Ollama « cloud » (GET/POST /api/reglages/cloud). Vérifié par le backend à chaque envoi.
nonisolated struct ReglageCloud: Codable {
    let autorise: Bool
    let date: String?
    let modelesCloud: [String]

    enum CodingKeys: String, CodingKey {
        case autorise, date
        case modelesCloud = "modeles_cloud"
    }
}

nonisolated struct EtatJob: Codable {
    let jobId: String
    let cheminPdf: String
    let cheminSortie: String
    let langueSource: String
    let langueCible: String
    let modeleOllama: String
    let statut: String
    let derniereSectionCompletee: Int
    let totalSections: Int
    let totalPages: Int
    let totalMots: Int
    let motsTraduits: Int
    let tempsEcouleSecondes: Double
    let estimationTempsTotalSecondes: Double?
    let erreurs: [String]
    let avertissements: [String]
    let journal: [String]
    let chapitresTraduits: [Int]

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        jobId = try c.decode(String.self, forKey: .jobId)
        cheminPdf = try c.decode(String.self, forKey: .cheminPdf)
        cheminSortie = try c.decode(String.self, forKey: .cheminSortie)
        langueSource = try c.decode(String.self, forKey: .langueSource)
        langueCible = try c.decode(String.self, forKey: .langueCible)
        modeleOllama = try c.decode(String.self, forKey: .modeleOllama)
        statut = try c.decode(String.self, forKey: .statut)
        derniereSectionCompletee = try c.decode(Int.self, forKey: .derniereSectionCompletee)
        totalSections = try c.decode(Int.self, forKey: .totalSections)
        totalPages = try c.decode(Int.self, forKey: .totalPages)
        totalMots = try c.decode(Int.self, forKey: .totalMots)
        motsTraduits = try c.decode(Int.self, forKey: .motsTraduits)
        tempsEcouleSecondes = try c.decode(Double.self, forKey: .tempsEcouleSecondes)
        estimationTempsTotalSecondes = try c.decodeIfPresent(Double.self, forKey: .estimationTempsTotalSecondes)
        erreurs = try c.decode([String].self, forKey: .erreurs)
        avertissements = (try? c.decode([String].self, forKey: .avertissements)) ?? []
        journal = try c.decode([String].self, forKey: .journal)
        chapitresTraduits = (try? c.decode([Int].self, forKey: .chapitresTraduits)) ?? []
    }

    enum CodingKeys: String, CodingKey {
        case jobId = "job_id"
        case cheminPdf = "chemin_pdf"
        case cheminSortie = "chemin_sortie"
        case langueSource = "langue_source"
        case langueCible = "langue_cible"
        case modeleOllama = "modele_ollama"
        case statut
        case derniereSectionCompletee = "derniere_section_completee"
        case totalSections = "total_sections"
        case totalPages = "total_pages"
        case totalMots = "total_mots"
        case motsTraduits = "mots_traduits"
        case tempsEcouleSecondes = "temps_ecoule_secondes"
        case estimationTempsTotalSecondes = "estimation_temps_total_secondes"
        case erreurs
        case avertissements
        case journal
        case chapitresTraduits = "chapitres_traduits"
    }

    var pagesTraduites: Int {
        guard totalSections > 0, totalPages > 0 else { return 0 }
        let ratio = Double(derniereSectionCompletee) / Double(totalSections)
        return min(totalPages, Int((Double(totalPages) * ratio).rounded()))
    }
}

nonisolated struct TranslateResponse: Codable {
    let jobId: String
    enum CodingKeys: String, CodingKey { case jobId = "job_id" }
}

nonisolated struct ResultatAnalyse: Codable {
    let nbPagesAnalysees: Int
    let texteExtractible: Bool
    let langueDetectee: String?
    let avertissements: [String]
    let recommandation: String
    let estimationNbChunks: Int
    let estimationTempsSecondes: Int
    let nbChapitres: Int

    enum CodingKeys: String, CodingKey {
        case nbPagesAnalysees = "nb_pages_analysees"
        case texteExtractible = "texte_extractible"
        case langueDetectee = "langue_detectee"
        case avertissements
        case recommandation
        case estimationNbChunks = "estimation_nb_chunks"
        case estimationTempsSecondes = "estimation_temps_secondes"
        case nbChapitres = "nb_chapitres"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        nbPagesAnalysees = try c.decode(Int.self, forKey: .nbPagesAnalysees)
        texteExtractible = try c.decode(Bool.self, forKey: .texteExtractible)
        langueDetectee = try c.decodeIfPresent(String.self, forKey: .langueDetectee)
        avertissements = try c.decode([String].self, forKey: .avertissements)
        recommandation = try c.decode(String.self, forKey: .recommandation)
        estimationNbChunks = try c.decode(Int.self, forKey: .estimationNbChunks)
        estimationTempsSecondes = try c.decode(Int.self, forKey: .estimationTempsSecondes)
        nbChapitres = (try? c.decode(Int.self, forKey: .nbChapitres)) ?? 0
    }
}

nonisolated struct ExtracteurConfig: Codable, Identifiable {
    let id: String
    let nom: String
    let disponible: Bool
}

nonisolated struct ExtracteursResponse: Codable {
    let extracteurs: [ExtracteurConfig]
    let defaut: String
}

nonisolated struct ResultatConversion: Codable {
    let cheminSortie: String
    let nbCaracteres: Int

    enum CodingKeys: String, CodingKey {
        case cheminSortie = "chemin_sortie"
        case nbCaracteres = "nb_caracteres"
    }
}

nonisolated struct JobPlanifie: Codable, Identifiable {
    let id: String
    let cheminPdf: String
    let langueSource: String
    let langueCible: String
    let modeleOllama: String
    let extracteurPdf: String
    let executer_a: String
    let creeA: String
    let statut: String

    enum CodingKeys: String, CodingKey {
        case id
        case cheminPdf = "chemin_pdf"
        case langueSource = "langue_source"
        case langueCible = "langue_cible"
        case modeleOllama = "modele_ollama"
        case extracteurPdf = "extracteur_pdf"
        case executer_a
        case creeA = "cree_a"
        case statut
    }

    var dateExecution: Date? {
        ISO8601DateFormatter().date(from: executer_a)
    }
}

nonisolated struct JobsPlanifiesResponse: Codable {
    let jobs: [JobPlanifie]
}

nonisolated struct GlossaireResponse: Codable {
    let termes: [String]
}

nonisolated struct MoteurTTS: Codable, Identifiable {
    let id: String
    let nom: String
    let disponible: Bool
    let voix: [String]
    let aide: String?
}

nonisolated struct MoteursTTSResponse: Codable {
    let moteurs: [MoteurTTS]
}

nonisolated struct TTSGenerationResponse: Codable {
    let jobId: String
    let cheminSortie: String

    enum CodingKeys: String, CodingKey {
        case jobId = "job_id"
        case cheminSortie = "chemin_sortie"
    }
}

nonisolated struct EtatAudio: Codable {
    let jobId: String
    let cheminSortie: String
    let moteur: String
    let voix: String
    let statut: String
    let sectionsCompletees: Int
    let totalSections: Int
    let erreur: String?

    enum CodingKeys: String, CodingKey {
        case jobId = "job_id"
        case cheminSortie = "chemin_sortie"
        case moteur
        case voix
        case statut
        case sectionsCompletees = "sections_completees"
        case totalSections = "total_sections"
        case erreur
    }
}

nonisolated struct APIDetailErreur: Codable {
    let detail: String
}

/// Erreur typée renvoyée par le backend (principe cible ⑦).
///
/// Le backend répond `{"detail": "...", "erreur": {"code", "message", "remediation"}}`.
/// `detail` reste là pour compatibilité ; `erreur` est le champ structuré.
nonisolated struct APIErreurCorps: Codable {
    let code: String
    let message: String
    let remediation: String?
}

nonisolated struct APIReponseErreur: Codable {
    let detail: String?
    let erreur: APIErreurCorps?
}

/// Erreur d'API exploitable côté interface.
///
/// Corrige F4 : `APIService` jetait systématiquement le code de statut HTTP
/// (`let (data, _) = ...`), donc le **503 du preflight Ollama et sa consigne de
/// redémarrage arrivaient comme une erreur de décodage JSON générique**. Le garde
/// le plus utile du backend était invisible sur ce client.
nonisolated struct APIErreur: LocalizedError {
    let statut: Int
    let code: String
    let message: String
    let remediation: String?

    var errorDescription: String? {
        guard let remediation, !remediation.isEmpty else { return message }
        return "\(message)\n\n\(remediation)"
    }

    /// `true` quand Ollama est injoignable ou figé — l'interface peut alors
    /// proposer directement la marche à suivre plutôt qu'un message générique.
    var estOllamaIndisponible: Bool { code == "ollama_indisponible" }
}

// MARK: - Bibliothèque (refonte Workflow)

nonisolated struct DocumentBiblio: Codable, Identifiable {
    let cheminSource: String
    let cheminSortie: String
    let nom: String
    let modele: String
    let langueSource: String
    let langueCible: String
    let statut: String
    let sectionsCompletees: Int
    let totalSections: Int
    /// job_id du run courant — permet de mettre en pause depuis la liste.
    /// Absent quand le document n'a plus d'état sur disque (traduction d'avant
    /// le registre), d'où l'optionnel.
    let jobId: String?
    /// Qualité observée à l'analyse, mémorisée dans le registre (feature 320).
    let qualite: String?
    /// Horodatage de départ du run. ⚠️ `tempsEcouleSecondes` est FIGÉ pendant la
    /// boucle du moteur (réécrit seulement aux points de sortie) : seul
    /// `tempsDebut` permet un compteur qui avance. Backend et app tournent sur
    /// la même machine, donc les horloges coïncident.
    let tempsDebut: Double?
    let tempsEcouleSecondes: Double?
    let estimationTempsTotalSecondes: Double?

    var id: String { cheminSortie }
    var estTermine: Bool { statut == "termine" }

    /// Un job qu'on peut relancer : ni terminé, ni en cours de traitement.
    var estReprenable: Bool {
        ["en_pause", "erreur", "annule"].contains(statut)
    }

    var estActif: Bool {
        ["en_cours", "en_attente"].contains(statut)
    }

    var progression: Double {
        totalSections > 0 ? Double(sectionsCompletees) / Double(totalSections) : 0
    }

    enum CodingKeys: String, CodingKey {
        case cheminSource = "chemin_source"
        case cheminSortie = "chemin_sortie"
        case nom, modele, statut, qualite
        case jobId = "job_id"
        case tempsDebut = "temps_debut"
        case tempsEcouleSecondes = "temps_ecoule_secondes"
        case estimationTempsTotalSecondes = "estimation_temps_total_secondes"
        case langueSource = "langue_source"
        case langueCible = "langue_cible"
        case sectionsCompletees = "sections_completees"
        case totalSections = "total_sections"
    }
}

nonisolated struct BibliothequeResponse: Codable {
    let documents: [DocumentBiblio]
}

nonisolated struct ChapitreContenu: Codable {
    let index: Int
    let titre: String
    let niveau: Int
    let contenu: String
}

// MARK: - Fiche d'étude (points clés + quiz)

nonisolated struct QuestionEtude: Codable, Hashable {
    let question: String
    let reponse: String
}

nonisolated struct FicheChapitre: Codable, Identifiable {
    let index: Int
    let titre: String
    let etape: String   // en_attente | points | questions | termine | erreur
    let points: [String]
    let questions: [QuestionEtude]

    var id: Int { index }
}

nonisolated struct EtatJobEtude: Codable {
    let jobId: String
    let cheminSource: String
    let cheminSortie: String
    let statut: String
    let chapitres: [FicheChapitre]
    let etapesCompletees: Int
    let totalEtapes: Int
    let erreurs: [String]

    enum CodingKeys: String, CodingKey {
        case jobId = "job_id"
        case cheminSource = "chemin_source"
        case cheminSortie = "chemin_sortie"
        case statut, chapitres, erreurs
        case etapesCompletees = "etapes_completees"
        case totalEtapes = "total_etapes"
    }
}

nonisolated struct Chapitre: Codable, Identifiable {
    let index: Int
    let titre: String
    let niveau: Int
    let page: Int?
    /// Titre traduit d'un document traduit (backend, sans emphase Markdown) ; absent pour une source.
    let titreTraduit: String?
    var id: Int { index }
    /// Titre montré dans les listes, comme le web (`titreAffiche`) : traduit s'il existe, sinon source.
    var titreAffiche: String { titreTraduit ?? titre }
    // `contenu`, `ligne_debut`, `ligne_fin` ignorés (backend uniquement)
    enum CodingKeys: String, CodingKey {
        case index, titre, niveau, page
        case titreTraduit = "titre_traduit"
    }
}

nonisolated struct ChapitresResponse: Codable {
    let chapitres: [Chapitre]
    let source: String  // "signets_pdf" | "titres_markdown"
}

enum Langue: String, CaseIterable, Identifiable {
    case anglais, francais = "français", espagnol

    var id: String { rawValue }
    var label: String {
        switch self {
        case .anglais: return "Anglais"
        case .francais: return "Français"
        case .espagnol: return "Espagnol"
        }
    }
}
