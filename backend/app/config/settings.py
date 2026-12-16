"""
Paramètres techniques de l'application.
Modifie ces valeurs pour ajuster le comportement sans toucher à la logique métier.
"""

# ── Ollama ────────────────────────────────────────────────────────────────────

# Timeout (secondes) par appel au modèle Ollama.
# Augmenter si les chapitres denses timeout sur CPU.
OLLAMA_TIMEOUT = 600

# Modèles de traduction recommandés, affichés en tête du choix du modèle (web et macOS, via GET /api/modeles).
# Le PREMIER installé est présélectionné. Mesuré le 1/12/2026 sur « Models of the Mind », chapitre 9 entier
# (44 morceaux, 8 394 mots, anglais → français) : qwen3.8:27b 6 min 50 s, gemma4:12b 4 min 27 s ; les deux gardent
# les 7 notes et les 4 titres (qwen2.5 en perdait 4 et 1, llama3.1 3 et 1) ; qwen3.8 traduit les 49 « graph » par
# « graphe », gemma4 en rend 6 par « graphique ». Les autres modèles installés restent proposés, en dessous.
MODELES_RECOMMANDES = [
    {"nom": "qwen3.8:27b", "usage": "qualite", "libelle": "Qualité (plus lent)"},
    {"nom": "gemma4:12b", "usage": "rapidite", "libelle": "Rapidité (1,5× plus vite)"},
]

# Modèle utilisé par défaut si aucun n'est spécifié par l'utilisateur.
OLLAMA_MODELE_DEFAUT = MODELES_RECOMMANDES[0]["nom"]

# Taille de la fenêtre de contexte (tokens) demandée à Ollama par appel.
# Les morceaux traduits font ~500 tokens : 4096 laisse 8× de marge. On FORCE
# cette valeur au lieu de laisser le défaut d'Ollama, car depuis Ollama 0.32 le
# défaut dérivé du modèle (32768 pour llama3.1) alloue des buffers d'inférence
# énormes qui, sous pression mémoire (modèle chargé + backend + navigateur),
# font caler llama-server (chargé mais bloqué à ~3 % CPU, jamais de calcul).
# Diagnostic 2026-07-23 : contexte 32768 sous ~11 % de RAM libre = job figé ;
# num_ctx=4096 = traduction en ~20 s. Augmenter seulement si un morceau dépasse.
OLLAMA_NUM_CTX = 4096

# Plafond de jetons GÉNÉRÉS par appel (num_predict). Un morceau de
# CHAPITRE_SOUS_CHUNK_TAILLE_MAX (1500 car.) produit en pratique 200-950 jetons
# de traduction — 2048 laisse une marge large tout en bornant le pire cas.
# SANS ce plafond, un modèle qui entre en boucle de répétition (n'émet jamais
# de jeton de fin) génère INDÉFINIMENT : llama-server (`--context-shift` actif
# par défaut) déplace la fenêtre de contexte au lieu de s'arrêter, au lieu de
# stopper à num_ctx. Mesuré le 23/8/2026 (server.log d'Ollama) : un seul
# morceau a généré 28 985 jetons avant d'être coupé de force — près de 10 min
# de calcul pour un morceau qui en prend normalement 5-10 s. C'est la cause
# du ralentissement massif observé ce jour-là (32 morceaux réels en 23 min au
# lieu de ~3-4 min), pas un bug du code de traduction lui-même.
OLLAMA_NUM_PREDICT_MAX = 2048
# Plafonds de génération des fiches d'étude (etude.py), fixés le 10/10/2026 APRÈS MESURE sur
# « Chapter 9 » (50 518 caractères), qwen2.5 et llama3.1, les deux stratégies, 5 générations complètes :
#   - appels JSON (points, consolidation, questions) : 519 à 717 jetons au maximum ;
#   - notes de condensation (texte libre, 7 morceaux) : 331 à 1 595 jetons.
# Marges : JSON 2 048 (≈ 2,9× le maximum observé, comme OLLAMA_NUM_PREDICT_MAX de la traduction) ;
# condensation 4 096 (≈ 2,6× : la longueur des notes dépend du morceau, 1 595 sur le plus dense).
# Un plafond trop bas tronquerait une fiche correcte ; sans plafond, une boucle de répétition
# coûtait ~10 min de calcul (incident du 23/8, voir CLAUDE.md). tests/test_etude.py vérifie que
# ces valeurs restent au-dessus des maxima mesurés.
OLLAMA_NUM_PREDICT_ETUDE: int | None = 2048
OLLAMA_NUM_PREDICT_CONDENSATION: int | None = 4096

# Plafond de génération de l'extraction de scènes (illustration.py, épopée E16). MESURÉ le 15/12/2026 avec qwen3.8:27b sur
# trois sections de 8 000 caractères d'un vrai chapitre traduit (Cycle I, section 3) : 413, 390 et 551 jetons de sortie
# (2 à 3 scènes chacune). 1 536 ≈ 2,8× le maximum : de la marge pour un passage riche (3 scènes très détaillées) sans
# laisser une boucle de répétition tourner indéfiniment. tests/test_illustration.py garde le plafond au-dessus.
OLLAMA_NUM_PREDICT_ILLUSTRATION: int | None = 1536
MAX_ILLUSTRATION_MESURE = 551

# ── Retry des appels Ollama ───────────────────────────────────────────────────
# Une panne d'Ollama (arrêt, redémarrage, Mac réveillé après une mise en veille)
# ne doit jamais faire perdre des sections : on réessaie avec un backoff
# exponentiel, puis on abandonne PROPREMENT le job (statut erreur) plutôt que de
# brûler les sections restantes avec des placeholders.
#
# Le budget est en horloge MURALE, pas en nombre de tentatives : une
# ConnectionError échoue en 1 ms (~30 tentatives dans le budget) alors qu'un
# Timeout coûte OLLAMA_TIMEOUT secondes (~3 tentatives). Seul le temps a du sens.
#
# 30 min suffisent même pour une veille de 8 h : quand le Mac dort, le process
# Python dort aussi (time.sleep ne s'écoule pas). Le budget ne couvre pas la
# veille, il couvre les minutes ÉVEILLÉES où Ollama n'est pas encore revenu.
OLLAMA_RETRY_DELAI_INITIAL = 2.0
OLLAMA_RETRY_FACTEUR = 2.0
OLLAMA_RETRY_DELAI_MAX = 60.0
OLLAMA_RETRY_BUDGET_SECONDES = 1800
OLLAMA_RETRY_JITTER = 0.2

# ── Découpage du texte ────────────────────────────────────────────────────────

# Taille max (caractères) d'un chunk en mode traduction complète (tous les chunks).
CHUNK_TAILLE_MAX = 3000

# Taille max (caractères) des sous-chunks lors de la traduction par chapitres.
# Plus petit = appels Ollama plus courts = moins de risque de timeout.
CHAPITRE_SOUS_CHUNK_TAILLE_MAX = 1500

# ── Fiche d'étude ─────────────────────────────────────────────────────────────

# Taille max (caractères) d'un chapitre envoyé tel quel au modèle pour générer
# points et questions. Au-delà, le chapitre est d'abord condensé en notes
# (le contexte par défaut d'Ollama est ~4096 tokens ≈ 16 000 caractères).
ETUDE_CONTEXTE_MAX = 10000

# Taille (caractères) des morceaux condensés un par un pour les longs chapitres.
ETUDE_CONDENSE_CHUNK = 8000

# ── Contrôle qualité ──────────────────────────────────────────────────────────

# Ratio longueur traduit/source en dessous duquel une traduction est suspecte
# (le modèle a probablement résumé au lieu de traduire). Une tentative de plus
# est faite, puis un avertissement est ajouté au job si le ratio reste bas.
RATIO_TRADUCTION_SUSPECT = 0.5

# Ratio longueur traduit/source AU-DESSUS duquel une traduction est suspecte
# dans l'autre sens (le modèle a bouclé en répétition au lieu de traduire).
# Anglais → français grossit normalement de 10-30 % (ratio ~1.1-1.3) ; 3.0 est
# donc déjà très généreux. Sans ce garde-fou symétrique, un morceau tronqué par
# OLLAMA_NUM_PREDICT_MAX après une boucle de répétition (mesuré le 23/8/2026:
# 28 985 jetons générés pour ~500 attendus) passe le contrôle qualité SANS
# déclencher de nouvelle tentative — le ratio est très supérieur à 1, jamais
# vérifié avant ce garde. Du charabia répété aurait donc pu finir dans le
# document traduit sans le moindre avertissement.
RATIO_TRADUCTION_MAX = 3.0

# Longueur minimale (caractères) du texte source pour appliquer le contrôle :
# les très petits chunks (titres, lignes isolées) peuvent légitimement raccourcir.
CONTROLE_QUALITE_LONGUEUR_MIN = 200

# ── Upload de documents ───────────────────────────────────────────────────────

# Taille max (octets) d'un fichier uploadé via POST /api/upload. Un PDF scanné
# peut être volumineux, mais on borne pour éviter qu'un client ne remplisse le
# disque. Le contrôle se fait au fil de l'écriture (pas de lecture en RAM).
TAILLE_MAX_UPLOAD_OCTETS = 200 * 1024 * 1024

# Nombre de jours après lequel un dossier d'upload ABANDONNÉ (aucune traduction
# produite, non référencé en Bibliothèque) est purgé au démarrage du backend.
UPLOADS_RETENTION_JOURS = 30
