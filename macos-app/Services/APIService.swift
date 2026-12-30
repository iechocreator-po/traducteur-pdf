import Foundation

actor APIService {
    static let shared = APIService()
    private let base = URL(string: "http://localhost:8000/api")!
    /// Extraction et appels LLM synchrones (piège 13) : 60 s par défaut, c'est trop court.
    private static let delaiLong: TimeInterval = 90
    private let decoder: JSONDecoder = {
        let d = JSONDecoder()
        return d
    }()

    func health() async throws -> HealthResponse {
        try await get("health")
    }

    func modeles() async throws -> ModelesResponse {
        try await get("modeles")
    }

    func reglageCloud() async throws -> ReglageCloud {
        try await get("reglages/cloud")
    }

    func definirReglageCloud(autorise: Bool) async throws -> ReglageCloud {
        let data = try await postAny("reglages/cloud", body: ["autorise": autorise])
        return try decoder.decode(ReglageCloud.self, from: data)
    }

    /// `modele` : l'état de CE modèle (piège 5). Sans lui, le backend renvoie celui du premier modèle trouvé.
    func checkResume(cheminPdf: String? = nil, cheminMd: String? = nil, modele: String? = nil) async throws -> EtatJob? {
        var body: [String: String] = [:]
        if let md = cheminMd { body["chemin_md"] = md } else if let pdf = cheminPdf { body["chemin_pdf"] = pdf }
        if let modele, !modele.isEmpty { body["modele_ollama"] = modele }
        let data = try await post("check-resume", body: body)
        if data.isEmpty || data == Data("null".utf8) { return nil }
        return try decoder.decode(EtatJob.self, from: data)
    }

    func analyser(cheminPdf: String, modele: String, langueSource: Langue, langueCible: Langue) async throws -> ResultatAnalyse {
        let body: [String: String] = [
            "chemin_pdf": cheminPdf,
            "modele_ollama": modele,
            "langue_source": langueSource.rawValue,
            "langue_cible": langueCible.rawValue,
        ]
        let data = try await post("analyser", body: body)
        return try decoder.decode(ResultatAnalyse.self, from: data)
    }

    func extracteurs() async throws -> ExtracteursResponse {
        try await get("config/extracteurs")
    }

    func chapitres(cheminPdf: String? = nil, cheminMd: String? = nil, extracteur: String) async throws -> (chapitres: [Chapitre], source: String) {
        var body: [String: String] = ["extracteur_pdf": extracteur]
        if let md = cheminMd { body["chemin_md"] = md } else if let pdf = cheminPdf { body["chemin_pdf"] = pdf }
        let data = try await post("chapitres", body: body)
        let rep = try decoder.decode(ChapitresResponse.self, from: data)
        return (rep.chapitres, rep.source)
    }

    func convertir(cheminPdf: String, extracteur: String) async throws -> ResultatConversion {
        let body: [String: String] = [
            "chemin_pdf": cheminPdf,
            "extracteur_pdf": extracteur,
        ]
        let data = try await post("convert", body: body)
        return try decoder.decode(ResultatConversion.self, from: data)
    }

    func traduire(cheminPdf: String? = nil, cheminMd: String? = nil, modele: String, langueSource: Langue, langueCible: Langue, extracteur: String, resume: Bool, chapitresSelectionnes: [Int]? = nil) async throws -> String {
        var body: [String: Any] = [
            "modele_ollama": modele,
            "langue_source": langueSource.rawValue,
            "langue_cible": langueCible.rawValue,
            "extracteur_pdf": extracteur,
            "resume": resume,
        ]
        if let md = cheminMd { body["chemin_md"] = md } else if let pdf = cheminPdf { body["chemin_pdf"] = pdf }
        if let chapitres = chapitresSelectionnes, !chapitres.isEmpty {
            body["chapitres_selectionnes"] = chapitres
        }
        let data = try await postAny("translate", body: body)
        let rep = try decoder.decode(TranslateResponse.self, from: data)
        return rep.jobId
    }

    func planifier(
        cheminPdf: String? = nil,
        cheminMd: String? = nil,
        modele: String,
        langueSource: Langue,
        langueCible: Langue,
        extracteur: String,
        executer_a: Date,
        chapitresSelectionnes: [Int]? = nil
    ) async throws -> JobPlanifie {
        let fmt = ISO8601DateFormatter()
        var body: [String: Any] = [
            "modele_ollama": modele,
            "langue_source": langueSource.rawValue,
            "langue_cible": langueCible.rawValue,
            "extracteur_pdf": extracteur,
            "executer_a": fmt.string(from: executer_a),
        ]
        if let md = cheminMd { body["chemin_md"] = md } else if let pdf = cheminPdf { body["chemin_pdf"] = pdf }
        if let chapitres = chapitresSelectionnes, !chapitres.isEmpty {
            body["chapitres_selectionnes"] = chapitres
        }
        let data = try await postAny("schedule", body: body)
        return try decoder.decode(JobPlanifie.self, from: data)
    }

    func planifierBatch(
        chemins: [String],
        modele: String,
        langueSource: Langue,
        langueCible: Langue,
        extracteur: String,
        executerA: Date
    ) async throws -> [JobPlanifie] {
        let fmt = ISO8601DateFormatter()
        let body: [String: Any] = [
            "chemins": chemins,
            "modele_ollama": modele,
            "langue_source": langueSource.rawValue,
            "langue_cible": langueCible.rawValue,
            "extracteur_pdf": extracteur,
            "executer_a": fmt.string(from: executerA),
        ]
        let data = try await postAny("schedule/batch", body: body)
        if let rep = try? decoder.decode(JobsPlanifiesResponse.self, from: data) {
            return rep.jobs
        }
        // Le backend renvoie {"detail": …} en cas d'erreur (ex. fichier introuvable)
        if let err = try? decoder.decode(APIDetailErreur.self, from: data) {
            throw NSError(domain: "APIService", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: err.detail])
        }
        throw NSError(domain: "APIService", code: 2,
                      userInfo: [NSLocalizedDescriptionKey: "Réponse inattendue du backend."])
    }

    func jobsPlanifies() async throws -> [JobPlanifie] {
        let rep: JobsPlanifiesResponse = try await get("scheduled")
        return rep.jobs
    }

    func tousJobsPlanifies() async throws -> [JobPlanifie] {
        let rep: JobsPlanifiesResponse = try await get("scheduled/tous")
        return rep.jobs
    }

    func glossaire() async throws -> [String] {
        let rep: GlossaireResponse = try await get("glossaire")
        return rep.termes
    }

    func sauvegarderGlossaire(termes: [String]) async throws -> [String] {
        var req = URLRequest(url: base.appendingPathComponent("glossaire"))
        req.httpMethod = "PUT"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: ["termes": termes])
        let data = try await executer(req)
        let rep = try decoder.decode(GlossaireResponse.self, from: data)
        return rep.termes
    }

    // MARK: - Text-to-Speech

    func moteursTts() async throws -> [MoteurTTS] {
        let rep: MoteursTTSResponse = try await get("tts/moteurs")
        return rep.moteurs
    }

    /// Synthétise un court extrait et retourne les octets WAV (à jouer via AVAudioPlayer).
    /// `langue` : langue de lecture (voix clonée). Omise, le backend lit « en français » (même
    /// paramètre que le web).
    func ecouterExtrait(texte: String, moteur: String, voix: String, langue: String? = nil) async throws -> Data {
        var body: [String: Any] = ["texte": texte, "moteur": moteur, "voix": voix]
        if let langue, !langue.isEmpty { body["langue"] = langue }
        let data = try await postAny("tts/extrait", body: body)
        // Une réponse JSON signale une erreur ; un WAV commence par « RIFF »
        if data.starts(with: Array("RIFF".utf8)) {
            return data
        }
        if let err = try? decoder.decode(APIDetailErreur.self, from: data) {
            throw NSError(domain: "APIService", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: err.detail])
        }
        throw NSError(domain: "APIService", code: 2,
                      userInfo: [NSLocalizedDescriptionKey: "Réponse audio inattendue."])
    }

    /// `langue` : langue du DOCUMENT (sa langue cible), comme le web — omise, une voix clonée
    /// lisait un document anglais « en français » (audit frontend du 16/11/2026).
    func genererAudio(cheminMd: String, moteur: String, voix: String, langue: String? = nil) async throws -> TTSGenerationResponse {
        var body: [String: Any] = ["chemin_md": cheminMd, "moteur": moteur, "voix": voix]
        if let langue, !langue.isEmpty { body["langue"] = langue }
        let data = try await postAny("tts", body: body)
        if let rep = try? decoder.decode(TTSGenerationResponse.self, from: data) {
            return rep
        }
        if let err = try? decoder.decode(APIDetailErreur.self, from: data) {
            throw NSError(domain: "APIService", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: err.detail])
        }
        throw NSError(domain: "APIService", code: 2,
                      userInfo: [NSLocalizedDescriptionKey: "Réponse inattendue du backend."])
    }

    func statutAudio(cheminMd: String) async throws -> EtatAudio? {
        var components = URLComponents(url: base.appendingPathComponent("tts/statut"), resolvingAgainstBaseURL: false)!
        components.queryItems = [URLQueryItem(name: "chemin_md", value: cheminMd)]
        let data = try await executer(URLRequest(url: components.url!))
        if data.isEmpty || data == Data("null".utf8) { return nil }
        return try decoder.decode(EtatAudio.self, from: data)
    }

    /// Retire un document du registre de la Bibliothèque.
    ///
    /// ⚠️ Ne touche PAS aux fichiers sur disque (`_traduit.md`, `.state.json`,
    /// cache, images) — c'est un nettoyage de liste, réversible en relançant une
    /// traduction. Le libellé côté interface doit le dire, sinon l'utilisateur
    /// croit détruire son travail.
    func supprimerDocument(cheminSortie: String) async throws {
        var req = URLRequest(url: base.appendingPathComponent("bibliotheque"))
        req.httpMethod = "DELETE"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(
            withJSONObject: ["chemin_sortie": cheminSortie]
        )
        try await executer(req)
    }

    func annulerJobPlanifie(id: String) async throws {
        var req = URLRequest(url: base.appendingPathComponent("scheduled/\(id)"))
        req.httpMethod = "DELETE"
        try await executer(req)
    }

    // MARK: - Bibliothèque & fiche d'étude (refonte Workflow)

    func bibliotheque() async throws -> [DocumentBiblio] {
        let rep: BibliothequeResponse = try await get("bibliotheque")
        return rep.documents
    }

    func chapitreContenu(cheminMd: String, index: Int) async throws -> ChapitreContenu {
        let data = try await postAny("chapitres/contenu", body: [
            "chemin_md": cheminMd, "index": index,
        ])
        if let rep = try? decoder.decode(ChapitreContenu.self, from: data) {
            return rep
        }
        if let err = try? decoder.decode(APIDetailErreur.self, from: data) {
            throw NSError(domain: "APIService", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: err.detail])
        }
        throw NSError(domain: "APIService", code: 2,
                      userInfo: [NSLocalizedDescriptionKey: "Réponse inattendue du backend."])
    }

    /// Enfile la génération points clés + questions d'un ou plusieurs chapitres.
    ///
    /// ⚠️ `nbPoints`/`nbQuestions` valent 0 par défaut, et c'est VOLONTAIRE :
    /// le backend interprète 0 comme AUTOMATIQUE et dérive le nombre de la
    /// longueur du chapitre (3/5/8/12 points). Les valeurs 5 et 3 étaient
    /// codées en dur ici, si bien qu'un chapitre de livre de 55 000 caractères
    /// restait à 5 points sur macOS — exactement le « trop simpliste » que le
    /// dimensionnement automatique a corrigé côté web.
    ///
    /// `strategie` vide = défaut du backend (« sections »). La passer permet de
    /// produire les deux fiches d'un même chapitre et de les comparer.
    func genererEtude(cheminMd: String, chapitres: [Int], modele: String,
                      langueFiche: String, strategie: String = "",
                      nbPoints: Int = 0, nbQuestions: Int = 0, regenerer: Bool = false) async throws {
        var corps: [String: Any] = [
            "chemin_md": cheminMd,
            "chapitres_selectionnes": chapitres,
            "modele_ollama": modele,
            "langue_fiche": langueFiche,
            "nb_points": nbPoints,
            "nb_questions": nbQuestions,
            // Sans ce drapeau, le backend garde l'existant et n'enfile rien (piège 2).
            "regenerer": regenerer,
        ]
        if !strategie.isEmpty { corps["strategie"] = strategie }
        let data = try await postAny("etude", body: corps)
        if let err = try? decoder.decode(APIDetailErreur.self, from: data) {
            throw NSError(domain: "APIService", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: err.detail])
        }
    }

    /// État de la fiche pour ce document.
    ///
    /// ⚠️ Sans `modele` ET `strategie`, la route retombe sur « la fiche la plus
    /// récente », quels que soient son modèle et sa stratégie. Dès qu'un
    /// document en a deux — le cas normal depuis que les stratégies coexistent —
    /// on en affichait donc une AU HASARD. Même défaut que celui corrigé côté
    /// web, et que la feature 338 avait corrigé côté traduction.
    func etudeStatut(
        cheminSource: String, modele: String = "", strategie: String = ""
    ) async throws -> EtatJobEtude? {
        var components = URLComponents(url: base.appendingPathComponent("etude/statut"), resolvingAgainstBaseURL: false)!
        var items = [URLQueryItem(name: "chemin_source", value: cheminSource)]
        if !modele.isEmpty { items.append(URLQueryItem(name: "modele", value: modele)) }
        if !strategie.isEmpty { items.append(URLQueryItem(name: "strategie", value: strategie)) }
        components.queryItems = items
        let data = try await executer(URLRequest(url: components.url!))
        if data.isEmpty || data == Data("null".utf8) { return nil }
        return try decoder.decode(EtatJobEtude.self, from: data)
    }

    // MARK: - Illustrer un récit (épopée E16, flag illustration_recit)

    /// Enfile l'extraction des scènes des chapitres TRADUITS donnés. 422 (message lisible) si l'un n'est pas entièrement traduit.
    func extraireScenes(cheminMd: String, chapitres: [Int]) async throws {
        _ = try await postAny("illustration", body: [
            "chemin_md": cheminMd,
            "chapitres_selectionnes": chapitres,
        ])
    }

    func illustrationStatut(cheminMd: String) async throws -> EtatJobIllustration? {
        var components = URLComponents(url: base.appendingPathComponent("illustration/statut"), resolvingAgainstBaseURL: false)!
        components.queryItems = [URLQueryItem(name: "chemin_md", value: cheminMd)]
        let data = try await executer(URLRequest(url: components.url!))
        if data.isEmpty || data == Data("null".utf8) { return nil }
        return try decoder.decode(EtatJobIllustration.self, from: data)
    }

    /// Un prompt Midjourney par scène, composé par le backend (style et apparences de la fiche du document inclus).
    func promptsIllustration(cheminMd: String) async throws -> [PromptIllustration] {
        let data = try await postAny("illustration/prompts", body: ["chemin_md": cheminMd])
        return try decoder.decode(PromptsIllustrationReponse.self, from: data).prompts
    }

    func featureFlags() async throws -> [String: Bool] {
        let data = try await executer(URLRequest(url: base.appendingPathComponent("feature-flags")))
        return (try? decoder.decode([String: Bool].self, from: data)) ?? [:]
    }

    /// Capture d'intérêt pour une fonctionnalité en développement (teasers).
    func manifesterInteret(fonctionnalite: String, email: String) async throws {
        let data = try await postAny("interet", body: [
            "fonctionnalite": fonctionnalite, "email": email,
        ])
        if let err = try? decoder.decode(APIDetailErreur.self, from: data) {
            throw NSError(domain: "APIService", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: err.detail])
        }
    }

    func pauseJob(jobId: String) async throws {
        var req = URLRequest(url: base.appendingPathComponent("job/\(jobId)/pause"))
        req.httpMethod = "POST"
        try await executer(req)
    }

    // MARK: - Helpers

    /// LE point de passage réseau unique (correctif F4).
    ///
    /// Chaque appel s'écrivait auparavant `let (data, _) = try await
    /// URLSession.shared.data(...)` : le code de statut HTTP était jeté, à chaque
    /// fois. Conséquences vérifiées dans l'audit du 27/7 — le 503 du preflight
    /// Ollama, avec sa consigne exacte de redémarrage, arrivait comme une erreur
    /// de décodage générique ; et `pauseJob`/`annulerJob` jetaient la réponse
    /// entière, donc un 404 était avalé et le bouton paraissait fonctionner alors
    /// que rien ne s'était passé.
    ///
    /// ⚠️ Ne JAMAIS rappeler `URLSession.shared.data` ailleurs dans ce fichier :
    /// c'est exactement la dérive que ce helper supprime.
    @discardableResult
    private func executer(_ req: URLRequest) async throws -> Data {
        let (data, reponse) = try await URLSession.shared.data(for: req)

        guard let http = reponse as? HTTPURLResponse else { return data }
        guard (200..<300).contains(http.statusCode) else {
            throw Self.erreur(depuis: data, statut: http.statusCode)
        }
        return data
    }

    /// Traduit un corps d'erreur du backend en `APIErreur` exploitable.
    private static func erreur(depuis data: Data, statut: Int) -> APIErreur {
        let decodeur = JSONDecoder()
        if let corps = try? decodeur.decode(APIReponseErreur.self, from: data),
           let typee = corps.erreur {
            return APIErreur(
                statut: statut,
                code: typee.code,
                message: typee.message,
                remediation: typee.remediation
            )
        }
        // Erreur non typée (route pas encore migrée, ou 404 de FastAPI) : on garde
        // au moins le `detail`, et surtout le code de statut.
        let detail = (try? decodeur.decode(APIDetailErreur.self, from: data))?.detail
        return APIErreur(
            statut: statut,
            code: "http_\(statut)",
            message: detail ?? "Le backend a répondu \(statut).",
            remediation: nil
        )
    }

    private func get<T: Decodable>(_ path: String) async throws -> T {
        let data = try await executer(URLRequest(url: base.appendingPathComponent(path)))
        return try decoder.decode(T.self, from: data)
    }

    private func post(_ path: String, body: [String: String]) async throws -> Data {
        var req = URLRequest(url: base.appendingPathComponent(path))
        req.httpMethod = "POST"
        req.timeoutInterval = Self.delaiLong
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(body)
        return try await executer(req)
    }

    private func postAny(_ path: String, body: [String: Any]) async throws -> Data {
        var req = URLRequest(url: base.appendingPathComponent(path))
        req.httpMethod = "POST"
        req.timeoutInterval = Self.delaiLong
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
        return try await executer(req)
    }
}
