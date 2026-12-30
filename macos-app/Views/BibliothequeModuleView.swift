import SwiftUI
import Combine
import AVFoundation
import AppKit

// ============================================================================
// Module B — « Bibliothèque » : lecture des documents traduits, chapitre par
// chapitre, avec lecture audio (WAV lu directement depuis le disque via
// AVAudioPlayer) et panneau IA « points clés + quiz » servi par le backend
// Étude. La sélection moteur/voix TTS vient du Laboratoire (@AppStorage).
// ============================================================================

/// Ligne de contenu d'un chapitre après parsing Markdown minimal.
struct LigneContenu: Identifiable {
    let id = UUID()
    let estTitre: Bool
    let texte: String
}

@MainActor
final class BibliothequeViewModel: ObservableObject {
    @Published var docs: [DocumentBiblio] = []
    @Published var docActif: DocumentBiblio? = nil
    @Published var chapitres: [Chapitre] = []
    @Published var chapActif: Chapitre? = nil
    @Published var lignesContenu: [LigneContenu] = []
    @Published var messageLecture: String? = nil

    // Panneau IA
    @Published var fiches: [Int: FicheChapitre] = [:]
    @Published var iaEnCours = false
    @Published var iaStatut: String? = nil
    /// Stratégie de fiche demandée — reflet de l'@AppStorage de la vue.
    /// Traverse `genererEtude` ET `etudeStatut` : sans elle au statut, la route
    /// retombe sur « la plus récente » et affiche la fiche de l'autre stratégie.
    @Published var strategie: String = "sections"

    // Audio
    @Published var cheminWav: String? = nil
    @Published var audioEnLecture = false
    @Published var audioPosition: Double = 0
    @Published var audioDuree: Double = 0
    @Published var audioStatut: String? = nil
    @Published var audioGenerationEnCours = false

    private var lecteur: AVAudioPlayer? = nil
    private var timerAudio: Task<Void, Never>? = nil
    private var pollFiche: Task<Void, Never>? = nil
    private var pollAudio: Task<Void, Never>? = nil

    // MARK: - Documents

    func chargerDocs() async {
        docs = (try? await APIService.shared.bibliotheque()) ?? []
        // Rafraîchit le document actif (sa progression peut avoir changé)
        if let actif = docActif {
            docActif = docs.first { $0.cheminSortie == actif.cheminSortie } ?? actif
        }
    }

    /// Le suivi abandonné rend la main : sinon les boutons restent grisés sur le document suivant.
    func arreterPollFiche() {
        pollFiche?.cancel()
        pollFiche = nil
        iaEnCours = false
        iaStatut = nil
    }

    func selectionner(doc: DocumentBiblio) async {
        guard doc.estTermine else { return }
        docActif = doc
        chapActif = nil
        lignesContenu = []
        fiches = [:]
        arreterPollFiche()
        arreterAudio()

        let res = try? await APIService.shared.chapitres(cheminMd: doc.cheminSortie, extracteur: "pymupdf4llm")
        guard docActif?.cheminSortie == doc.cheminSortie else { return }
        chapitres = res?.chapitres ?? []
        if let premier = chapitres.first {
            await selectionner(chapitre: premier)
        } else {
            messageLecture = "Ce document ne contient aucun titre de chapitre — utilise la lecture audio ou ouvre le fichier :\n\(doc.cheminSortie)"
        }

        await chargerFicheExistante()
        await rafraichirAudio()
    }

    func selectionner(chapitre: Chapitre) async {
        guard let doc = docActif else { return }
        chapActif = chapitre
        messageLecture = nil
        do {
            let contenu = try await APIService.shared.chapitreContenu(cheminMd: doc.cheminSortie, index: chapitre.index)
            lignesContenu = Self.parserMarkdown(contenu.contenu)
        } catch {
            lignesContenu = []
            messageLecture = "Impossible de charger le chapitre : \(error.localizedDescription)"
        }
    }

    /// Parsing Markdown minimal : titres et paragraphes (le premier titre est
    /// sauté, il est déjà affiché en en-tête de la zone de lecture).
    static func parserMarkdown(_ markdown: String) -> [LigneContenu] {
        var lignes: [LigneContenu] = []
        var paragraphe: [String] = []
        var premierTitreSaute = false

        func viderParagraphe() {
            guard !paragraphe.isEmpty else { return }
            lignes.append(LigneContenu(estTitre: false, texte: paragraphe.joined(separator: " ")))
            paragraphe = []
        }

        for brute in markdown.components(separatedBy: "\n") {
            let ligne = brute.trimmingCharacters(in: .whitespaces)
            if ligne.hasPrefix("#") {
                if !premierTitreSaute {
                    premierTitreSaute = true
                    continue
                }
                viderParagraphe()
                let titre = ligne.drop(while: { $0 == "#" }).trimmingCharacters(in: .whitespaces)
                lignes.append(LigneContenu(estTitre: true, texte: titre))
            } else if ligne.isEmpty {
                viderParagraphe()
            } else {
                paragraphe.append(ligne)
            }
        }
        viderParagraphe()
        return lignes
    }

    // MARK: - Panneau IA (points clés + quiz)

    func chargerFicheExistante() async {
        guard let doc = docActif else { return }
        let demandee = strategie
        if let etat = try? await APIService.shared.etudeStatut(
            cheminSource: doc.cheminSortie, modele: doc.modele, strategie: demandee) {
            guard docActif?.cheminSortie == doc.cheminSortie, strategie == demandee else { return }
            for chap in etat.chapitres where chap.etape == "termine" {
                fiches[chap.index] = chap
            }
            if etat.statut == "en_cours" || etat.statut == "en_attente" {
                demarrerPollFiche()
            }
        }
    }

    func genererFiche(env: AppEnvironment) async {
        guard let doc = docActif, let chap = chapActif, !iaEnCours else { return }
        let regenerer = fiches[chap.index] != nil
        let demandee = strategie
        iaEnCours = true    // avant tout `await` : un double clic ne lance qu'une fiche
        guard await env.santeOk() else {
            iaEnCours = false
            return
        }
        do {
            // ⚠️ Les options suivent le DOCUMENT, jamais les menus courants.
            // Avec `env.modeleChoisi`, changer le menu faisait diverger les
            // options et le backend Étude effaçait silencieusement les fiches
            // déjà générées (`study_runner.memes_options`). Le web avait déjà
            // été corrigé ainsi ; macOS portait encore le défaut.
            // nb_points/nb_questions omis = 0 = dimensionnement automatique.
            try await APIService.shared.genererEtude(
                cheminMd: doc.cheminSortie,
                chapitres: [chap.index],
                modele: doc.modele,
                langueFiche: doc.langueCible,
                strategie: demandee,
                regenerer: regenerer)
            // Document ou stratégie changés pendant l'envoi : ce suivi n'est plus le sien.
            guard docActif?.cheminSortie == doc.cheminSortie, strategie == demandee else { return }
            iaStatut = "⏳ Génération en cours…"
            demarrerPollFiche()
        } catch {
            guard docActif?.cheminSortie == doc.cheminSortie else { return }
            iaEnCours = false
            iaStatut = "❌ \(error.localizedDescription)"
        }
    }

    private func demarrerPollFiche() {
        iaEnCours = true
        pollFiche?.cancel()
        pollFiche = Task { [weak self] in
            while !Task.isCancelled {
                guard let self, let doc = self.docActif else { break }
                guard let etat = try? await APIService.shared.etudeStatut(
                    cheminSource: doc.cheminSortie, modele: doc.modele,
                    strategie: self.strategie) else {
                    try? await Task.sleep(for: .seconds(2))
                    continue
                }
                if Task.isCancelled { break }   // réponse arrivée après un changement de document
                for chap in etat.chapitres where chap.etape == "termine" {
                    self.fiches[chap.index] = chap
                }
                if ["termine", "erreur", "annule"].contains(etat.statut) {
                    self.iaEnCours = false
                    self.iaStatut = etat.statut == "termine" ? nil : "❌ \(etat.erreurs.last ?? "Erreur")"
                    break
                }
                if let enCours = etat.chapitres.first(where: { ["points", "questions"].contains($0.etape) }) {
                    self.iaStatut = enCours.etape == "points" ? "⏳ Points clés en cours…" : "⏳ Questions en cours…"
                } else {
                    self.iaStatut = "⏳ En file d'attente…"
                }
                try? await Task.sleep(for: .seconds(2))
            }
        }
    }

    // MARK: - Audio

    func rafraichirAudio() async {
        pollAudio?.cancel()
        arreterAudio()
        cheminWav = nil
        audioStatut = nil
        audioGenerationEnCours = false
        guard let doc = docActif else { return }
        if let etat = try? await APIService.shared.statutAudio(cheminMd: doc.cheminSortie) {
            if etat.statut == "termine", FileManager.default.fileExists(atPath: etat.cheminSortie) {
                cheminWav = etat.cheminSortie
            } else if etat.statut == "en_cours" || etat.statut == "en_attente" {
                audioGenerationEnCours = true
                demarrerPollAudio()
            }
        }
    }

    func genererAudio(env: AppEnvironment, moteur: String, voix: String) async {
        guard let doc = docActif else { return }
        guard !moteur.isEmpty, !voix.isEmpty else {
            audioStatut = "Choisis d'abord un moteur et une voix dans le Laboratoire."
            return
        }
        do {
            _ = try await APIService.shared.genererAudio(cheminMd: doc.cheminSortie, moteur: moteur, voix: voix,
                                                         langue: doc.langueCible)
            audioGenerationEnCours = true
            demarrerPollAudio()
        } catch {
            audioStatut = "❌ \(error.localizedDescription)"
        }
    }

    private func demarrerPollAudio() {
        pollAudio?.cancel()
        pollAudio = Task { [weak self] in
            while !Task.isCancelled {
                guard let self, let doc = self.docActif else { break }
                if let etat = try? await APIService.shared.statutAudio(cheminMd: doc.cheminSortie) {
                    let pct = etat.totalSections > 0
                        ? Int(Double(etat.sectionsCompletees) / Double(etat.totalSections) * 100) : 0
                    switch etat.statut {
                    case "en_attente":
                        self.audioStatut = "⏳ En file d'attente…"
                    case "en_cours":
                        self.audioStatut = "🔊 Génération — \(pct)%"
                    case "termine":
                        self.audioStatut = nil
                        self.audioGenerationEnCours = false
                        self.cheminWav = etat.cheminSortie
                        return
                    default:
                        self.audioStatut = etat.statut == "erreur" ? "❌ \(etat.erreur ?? "Erreur")" : "✕ Annulé"
                        self.audioGenerationEnCours = false
                        return
                    }
                }
                try? await Task.sleep(for: .seconds(2))
            }
        }
    }

    func basculerLecture() {
        if let lecteur {
            if lecteur.isPlaying {
                lecteur.pause()
                audioEnLecture = false
            } else {
                lecteur.play()
                audioEnLecture = true
                demarrerTimerAudio()
            }
            return
        }
        guard let chemin = cheminWav else { return }
        do {
            let l = try AVAudioPlayer(contentsOf: URL(fileURLWithPath: chemin))
            lecteur = l
            audioDuree = l.duration
            l.play()
            audioEnLecture = true
            demarrerTimerAudio()
        } catch {
            audioStatut = "❌ Lecture impossible : \(error.localizedDescription)"
        }
    }

    func chercherPosition(_ secondes: Double) {
        lecteur?.currentTime = secondes
        audioPosition = secondes
    }

    func revelerAudioDansFinder() {
        guard let chemin = cheminWav else { return }
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: chemin)])
    }

    private func demarrerTimerAudio() {
        timerAudio?.cancel()
        timerAudio = Task { [weak self] in
            while !Task.isCancelled {
                guard let self, let lecteur = self.lecteur else { break }
                self.audioPosition = lecteur.currentTime
                self.audioEnLecture = lecteur.isPlaying
                if !lecteur.isPlaying && lecteur.currentTime == 0 { break }  // fin de lecture
                try? await Task.sleep(for: .milliseconds(400))
            }
        }
    }

    private func arreterAudio() {
        timerAudio?.cancel()
        lecteur?.stop()
        lecteur = nil
        audioEnLecture = false
        audioPosition = 0
        audioDuree = 0
    }
}

// MARK: - Vue

struct BibliothequeModuleView: View {
    @EnvironmentObject private var env: AppEnvironment
    @StateObject private var vm = BibliothequeViewModel()
    /// Persistée comme les réglages TTS : on compare deux stratégies sur
    /// plusieurs documents, le choix ne doit pas se réinitialiser à chaque
    /// ouverture. Même défaut et mêmes libellés que le sélecteur web.
    @AppStorage("etudeStrategie") private var etudeStrategie: String = "sections"
    @AppStorage("ttsMoteur") private var ttsMoteur: String = ""
    @AppStorage("ttsVoix") private var ttsVoix: String = ""

    var body: some View {
        HStack(spacing: 0) {
            sidebar
                .frame(width: 230)
            Divider()
            zoneLecture
                .frame(maxWidth: .infinity)
            Divider()
            panneauIA
                .frame(width: 300)
        }
        .task {
            vm.strategie = etudeStrategie
            await vm.chargerDocs()
        }
        .onChange(of: etudeStrategie) { _, nouvelle in
            // Changer de stratégie doit RECHARGER la fiche, pas seulement
            // viser la prochaine génération : chaque stratégie a la sienne.
            vm.strategie = nouvelle
            vm.fiches = [:]
            vm.arreterPollFiche()
            Task { await vm.chargerFicheExistante() }
        }
    }

    // MARK: - Sidebar

    private var sidebar: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                VStack(alignment: .leading, spacing: 4) {
                    titreSection("Document")
                    if vm.docs.isEmpty {
                        Text("Aucun document traduit pour l'instant.")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .padding(.horizontal, 8)
                    }
                    ForEach(vm.docs) { doc in
                        boutonDoc(doc)
                    }
                }
                if !vm.chapitres.isEmpty {
                    VStack(alignment: .leading, spacing: 2) {
                        titreSection("Chapitres")
                        ForEach(vm.chapitres) { chap in
                            boutonChapitre(chap)
                        }
                    }
                }
            }
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(.background.secondary)
    }

    private func titreSection(_ texte: String) -> some View {
        Text(texte.uppercased())
            .font(.system(size: 10, weight: .bold))
            .foregroundStyle(.secondary)
            .padding(.horizontal, 8)
            .padding(.bottom, 4)
    }

    private func boutonDoc(_ doc: DocumentBiblio) -> some View {
        let actif = vm.docActif?.cheminSortie == doc.cheminSortie
        return Button {
            Task { await vm.selectionner(doc: doc) }
        } label: {
            HStack(spacing: 7) {
                Text(estMarkdown(doc.cheminSource) ? "MD" : "PDF")
                    .font(.system(size: 8.5, weight: .heavy))
                    .padding(.horizontal, 5)
                    .padding(.vertical, 2)
                    .background(DS.accent.opacity(0.14), in: RoundedRectangle(cornerRadius: 4))
                    .foregroundStyle(DS.accent)
                Text(doc.nom)
                    .font(.system(size: 11.5, weight: .semibold))
                    .lineLimit(1)
                    .truncationMode(.middle)
                Spacer(minLength: 0)
                if !doc.estTermine {
                    Text(doc.statut == "en_cours" ? "\(doc.sectionsCompletees)/\(doc.totalSections)" : doc.statut)
                        .font(.system(size: 9, weight: .bold))
                        .padding(.horizontal, 5)
                        .padding(.vertical, 2)
                        .background(DS.amber.opacity(0.15), in: RoundedRectangle(cornerRadius: 4))
                        .foregroundStyle(DS.amber)
                }
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 6)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(actif ? DS.accent.opacity(0.14) : .clear, in: RoundedRectangle(cornerRadius: DS.radiusSm))
            .foregroundStyle(actif ? DS.accent : .secondary)
        }
        .buttonStyle(.plain)
        .help(doc.estTermine ? doc.cheminSortie : "Encore en traduction — lisible une fois terminé")
    }

    /// Même arborescence que le web (commun.js › preparerLigneChapitre) : 14 pt de retrait par niveau, parties en gras.
    private func boutonChapitre(_ chap: Chapitre) -> some View {
        let actif = vm.chapActif?.index == chap.index
        let pos = vm.chapitres.firstIndex { $0.index == chap.index } ?? 0
        let estPartie = pos + 1 < vm.chapitres.count && vm.chapitres[pos + 1].niveau > chap.niveau
        return Button {
            Task { await vm.selectionner(chapitre: chap) }
        } label: {
            Text(chap.titreAffiche)
                .font(.system(size: 11.5, weight: estPartie ? .semibold : .regular))
                .lineLimit(1)
                .padding(.horizontal, 8)
                .padding(.vertical, 5)
                .padding(.leading, CGFloat(max(chap.niveau - 1, 0) * 14))
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(actif ? DS.accent.opacity(0.14) : .clear, in: RoundedRectangle(cornerRadius: DS.radiusSm))
                .foregroundStyle(actif ? DS.accent : .secondary)
        }
        .buttonStyle(.plain)
        .help(chap.titreTraduit == nil ? chap.titre : "\(chap.titreAffiche)\n(source : \(chap.titre))")
    }

    // MARK: - Zone de lecture

    private var zoneLecture: some View {
        VStack(spacing: 0) {
            if let doc = vm.docActif {
                HStack(spacing: 10) {
                    Text(estMarkdown(doc.cheminSource) ? "MD" : "PDF")
                        .font(.system(size: 10, weight: .heavy))
                        .padding(.horizontal, 7)
                        .padding(.vertical, 4)
                        .background(DS.accent.opacity(0.14), in: RoundedRectangle(cornerRadius: 6))
                        .foregroundStyle(DS.accent)
                    Text(doc.nom)
                        .font(.system(size: 14, weight: .bold))
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Spacer()
                    Button {
                        Task { await vm.chargerDocs() }
                    } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                    .buttonStyle(.borderless)
                    .help("Rafraîchir la bibliothèque")
                }
                .padding(.horizontal, 28)
                .padding(.vertical, 14)

                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        if let chap = vm.chapActif {
                            Text(chap.titre)
                                .font(.system(size: 21, weight: .heavy))
                        }
                        if let message = vm.messageLecture {
                            Text(message)
                                .font(.callout)
                                .foregroundStyle(.secondary)
                        }
                        ForEach(vm.lignesContenu) { ligne in
                            if ligne.estTitre {
                                Text(ligne.texte)
                                    .font(.system(size: 15, weight: .bold))
                                    .padding(.top, 6)
                            } else {
                                Text(ligne.texte)
                                    .font(.system(size: 13.5))
                                    .lineSpacing(5)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                    .frame(maxWidth: 640, alignment: .leading)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 28)
                    .padding(.bottom, 24)
                }

                Divider()
                barreAudio
            } else {
                Spacer()
                VStack(spacing: 6) {
                    Text("Sélectionne un document dans la colonne de gauche.")
                        .foregroundStyle(.secondary)
                    Text("Les documents apparaissent ici une fois traduits dans « Nouveau document ».")
                        .font(.caption)
                        .foregroundStyle(.tertiary)
                }
                .frame(maxWidth: .infinity)
                Spacer()
            }
        }
    }

    // MARK: - Barre audio

    private var barreAudio: some View {
        HStack(spacing: 14) {
            Button {
                vm.basculerLecture()
            } label: {
                Image(systemName: vm.audioEnLecture ? "pause.fill" : "play.fill")
                    .font(.system(size: 12, weight: .bold))
                    .foregroundStyle(.white)
                    .frame(width: 32, height: 32)
                    .background(Circle().fill(vm.cheminWav != nil ? DS.accent : DS.text3))
            }
            .buttonStyle(.plain)
            .disabled(vm.cheminWav == nil)

            Slider(
                value: Binding(
                    get: { vm.audioPosition },
                    set: { vm.chercherPosition($0) }
                ),
                in: 0...max(vm.audioDuree, 1)
            )
            .controlSize(.small)
            .disabled(vm.cheminWav == nil)

            Text(vm.audioDuree > 0
                 ? "\(formaterDureeDouble(vm.audioPosition)) / \(formaterDureeDouble(vm.audioDuree))"
                 : "—")
                .font(.system(size: 10.5, weight: .semibold))
                .foregroundStyle(.secondary)
                .frame(width: 84)

            if vm.cheminWav != nil {
                Button("⬇ Révéler l'audio") { vm.revelerAudioDansFinder() }
                    .buttonStyle(.borderless)
                    .font(.caption)
            } else if !vm.audioGenerationEnCours {
                Button("🔊 Générer l'audio") {
                    Task { await vm.genererAudio(env: env, moteur: ttsMoteur, voix: ttsVoix) }
                }
                .buttonStyle(.borderless)
                .font(.caption)
            }

            if let statut = vm.audioStatut {
                Text(statut)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 10)
        .background(.bar)
    }

    // MARK: - Panneau IA

    private var panneauIA: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                Text("RÉSUMÉ & QUIZ")
                    .font(.system(size: 10, weight: .bold))
                    .foregroundStyle(.secondary)
                Text("Générés par l'IA locale pour le chapitre affiché.")
                    .font(.caption)
                    .foregroundStyle(.tertiary)

                let fiche = vm.chapActif.flatMap { vm.fiches[$0.index] }

                Picker("Stratégie", selection: $etudeStrategie) {
                    Text("Par sections (recommandée)").tag("sections")
                    Text("Condensation (historique)").tag("condensation")
                }
                .pickerStyle(.menu)
                .disabled(vm.iaEnCours)

                // Plus de « 5 » dans le libellé : le nombre est désormais
                // dérivé de la longueur du chapitre par le backend.
                Button(fiche != nil ? "↻ Régénérer points clés + quiz" : "Générer les points clés + quiz") {
                    Task { await vm.genererFiche(env: env) }
                }
                .buttonStyle(.bordered)
                .tint(DS.accent)
                .disabled(vm.chapActif == nil || vm.iaEnCours)
                .frame(maxWidth: .infinity)

                if let statut = vm.iaStatut {
                    Text(statut)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                if let fiche {
                    Text("POINTS CLÉS")
                        .font(.system(size: 10, weight: .bold))
                        .foregroundStyle(.secondary)
                        .padding(.top, 8)
                    ForEach(fiche.points, id: \.self) { point in
                        HStack(alignment: .top, spacing: 8) {
                            Circle()
                                .fill(DS.accent)
                                .frame(width: 5, height: 5)
                                .padding(.top, 5)
                            Text(point)
                                .font(.system(size: 12))
                                .foregroundStyle(.secondary)
                        }
                    }

                    Text("QUIZ")
                        .font(.system(size: 10, weight: .bold))
                        .foregroundStyle(.secondary)
                        .padding(.top, 8)
                    ForEach(Array(fiche.questions.enumerated()), id: \.offset) { i, q in
                        VStack(alignment: .leading, spacing: 6) {
                            Text("Q\(i + 1). \(q.question)")
                                .font(.system(size: 12, weight: .bold))
                            DisclosureGroup("Voir la réponse") {
                                Text(q.reponse)
                                    .font(.system(size: 12))
                                    .foregroundStyle(.secondary)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .padding(.top, 4)
                            }
                            .font(.system(size: 11, weight: .semibold))
                            .tint(DS.accent)
                        }
                        .padding(10)
                        .background(.background.secondary, in: RoundedRectangle(cornerRadius: DS.radiusSm))
                    }
                }

                // Épopée E16 : scènes et prompts Midjourney (flag illustration_recit).
                if env.flags["illustration_recit"] == true, let doc = vm.docActif {
                    IllustrationPanneauView(cheminMd: doc.cheminSortie, chapitreActif: vm.chapActif)
                        .id(doc.cheminSortie)
                }
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(.background.secondary)
    }
}
