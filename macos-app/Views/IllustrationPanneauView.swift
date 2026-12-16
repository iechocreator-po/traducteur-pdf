import SwiftUI
import AppKit

/// Panneau « Illustrer » de la Bibliothèque (épopée E16) : extrait les scènes illustrables du chapitre affiché
/// (job en file côté backend) puis montre un prompt Midjourney par scène, à copier. Rien n'est envoyé à Midjourney.
///
/// Port volontairement partiel du web (js/bibliotheque-illustration.js) : ni fiche visuelle, ni images importées, ni
/// moteurs d'image (ComfyUI, API cloud) — ils se règlent et se lancent depuis l'interface web.
struct IllustrationPanneauView: View {
    let cheminMd: String
    let chapitreActif: Chapitre?

    @State private var etat: EtatJobIllustration? = nil
    @State private var prompts: [String: String] = [:]
    @State private var statut: String? = nil
    @State private var enCours = false
    @State private var copie: String? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Divider().padding(.vertical, 6)
            Text("ILLUSTRER")
                .font(.system(size: 10, weight: .bold))
                .foregroundStyle(.secondary)
            Text("Les scènes du chapitre traduit affiché, puis un prompt Midjourney par scène à copier.")
                .font(.caption)
                .foregroundStyle(.tertiary)

            Button("Extraire les scènes du chapitre affiché") {
                Task { await extraire() }
            }
            .buttonStyle(.bordered)
            .tint(DS.accent)
            .disabled(chapitreActif == nil || enCours)
            .frame(maxWidth: .infinity)

            if let statut {
                Text(statut).font(.caption).foregroundStyle(.secondary)
            }

            ForEach((etat?.chapitres ?? []).filter { !$0.scenes.isEmpty }) { chap in
                Text("Chapitre \(chap.index) — \(chap.titre)")
                    .font(.system(size: 11, weight: .bold))
                    .foregroundStyle(.secondary)
                    .padding(.top, 6)
                ForEach(chap.scenes) { scene in
                    carte(scene)
                }
            }
        }
        .task { await rafraichir() }
    }

    private func carte(_ scene: SceneIllustrable) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("\(scene.id) · \(scene.titre)")
                .font(.system(size: 12, weight: .semibold))
            Text([scene.lieu, scene.personnages.joined(separator: ", "), scene.ambiance].filter { !$0.isEmpty }.joined(separator: " · "))
                .font(.caption)
                .foregroundStyle(.secondary)
            Text(prompts[scene.id] ?? "—")
                .font(.system(size: 11, design: .monospaced))
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(6)
                .background(.background, in: RoundedRectangle(cornerRadius: DS.radiusSm))
            Button(copie == scene.id ? "✓ Copié" : "Copier le prompt") {
                guard let texte = prompts[scene.id] else { return }
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(texte, forType: .string)
                copie = scene.id
            }
            .buttonStyle(.bordered)
            .disabled(prompts[scene.id] == nil)
        }
        .padding(10)
        .background(.background.secondary, in: RoundedRectangle(cornerRadius: DS.radiusSm))
    }

    /// Lit l'état et les prompts déjà là (une extraction faite plus tôt, ou depuis le web).
    private func rafraichir() async {
        etat = try? await APIService.shared.illustrationStatut(cheminMd: cheminMd)
        guard let etat, etat.chapitres.contains(where: { !$0.scenes.isEmpty }) else { return }
        let liste = (try? await APIService.shared.promptsIllustration(cheminMd: cheminMd)) ?? []
        prompts = Dictionary(liste.map { ($0.id, $0.prompt) }, uniquingKeysWith: { _, dernier in dernier })
        if etat.estFini { statut = texte(etat) }
    }

    private func texte(_ e: EtatJobIllustration) -> String {
        switch e.statut {
        case "termine":
            let n = e.chapitres.reduce(0) { $0 + $1.scenes.count }
            return "✓ Extraction terminée : \(n) scène(s) au total."
        case "erreur": return "⚠ \(e.erreurs.last ?? "L'extraction a échoué.")"
        case "annule": return "Extraction annulée."
        case "en_pause": return "Extraction en pause : relance-la pour reprendre."
        default: return "Extraction : section \(e.etapesCompletees)/\(e.totalEtapes)…"
        }
    }

    private func extraire() async {
        guard let chap = chapitreActif else { return }
        enCours = true
        defer { enCours = false }
        statut = "Envoi…"
        do {
            try await APIService.shared.extraireScenes(cheminMd: cheminMd, chapitres: [chap.index])
            while true {
                try await Task.sleep(nanoseconds: 2_000_000_000)
                guard let e = try await APIService.shared.illustrationStatut(cheminMd: cheminMd) else { break }
                etat = e
                statut = texte(e)
                if e.estFini { break }
            }
            await rafraichir()
        } catch {
            statut = "⚠ \(error.localizedDescription)"
        }
    }
}
