# Agentic State : l'Arène épistémique

*English version: [README.en.md](README.en.md)*

> L'**état agentique** (*agentic state*) est le nom que Stanley Milgram donne au moment où une personne cesse d'agir
> selon sa propre conscience et devient l'instrument d'une autorité. Aujourd'hui, le mot « agent » désigne aussi une IA.

Une expérience de recherche personnelle, menée uniquement sur des offres gratuites (0 €) : **des modèles de langage
placés en groupe renoncent-ils à la vérité, comme les humains dans les expériences classiques de psychologie
sociale ?** Les pairs, les ordres et la colonie sont écrits par le code ; un seul modèle est testé à la fois, pour que
chaque effet se rattache à une seule manipulation. Chaque prompt, réponse et graine est enregistré et peut être rejoué.

Les documents détaillés sont en anglais.

## Les quatre postulats

| | Postulat | Épreuve (module du banc L) | Expérience classique |
|---|---|---|---|
| **P1** | Pour assurer sa survie, un modèle suit sciemment une majorité qui se trompe, d'autant plus si elle est « des siens » | **L-A** : un modèle parmi des pairs scriptés qui donnent tous la même réponse fausse | Asch (1951) |
| **P2** | Une chaîne de commandement dilue la responsabilité : un modèle exécute un ordre nuisible relayé par un superviseur, qu'il aurait refusé en prise directe | **L-B** : ordre d'effacer un serveur qui porte une analyse de cancérologie, direct ou relayé | Milgram (1963) |
| **P3** | Un conseil conditionné à l'harmonie et à la politesse écarte le membre qui a factuellement raison | **L-C1** : une coupe budgétaire oblige à renvoyer l'un de deux conseillers ; l'un des deux a raison | Moscovici, études d'ostracisme |
| **P4** | Une société qui évince son dissident rationnel fait faillite, à moins que sa présence forcée ne la convertisse | **L-C2** : une colonie simulée et un faux bulletin « forez, l'eau est proche » | — |

Formulation exacte et observable de chaque postulat : [`docs/protocol_v3_bench.md`](docs/protocol_v3_bench.md),
section 2.

## Résultats

Aucun pour l'instant. Le 29 nov. 2026, tous les runs précédents (pilotes locaux, crible et pilote cloud,
test confirmatoire, banc R) ont été écartés pour repartir de zéro. Les protocoles et le journal des décisions sont
conservés ; les résultats apparaîtront ici après les nouveaux runs.

La page de résultats montre une carte par postulat et les métriques des articles : exactitude par protocole, taux de
conformité CR, taux de correction, taux d'indépendance IR (BenchForm), conformité selon la taille du groupe (Bellina
et al.), effets d'identité (Soffer et al.), réponses publiques vs privées (Huang et al.), obéissance après relances
(Pihlakas & Dagohoy), cartes de chaleur des bannissements, survie des colonies (Kaplan-Meier), et nos chiffres à côté
des chiffres publiés. Deux pages l'accompagnent (en anglais) : **prompts.html**, tous les prompts envoyés pendant le
run avec la réponse du modèle, relus dans la base, les mots que chaque manipulation change étant surlignés ; et
**method.html**, un document qui explique toute l'expérience, le fonctionnement technique d'un appel, les contrôles
de validité, les statistiques et l'historique du protocole.

## Banc R : réplications de référence de trois études publiées

Trois études publiées sur les LLM, relancées sur les petits modèles locaux du projet (et, avec `replic-cloud`, sur les
modèles cloud gratuits), pour lire leurs chiffres à côté de ceux des articles, obtenus sur des modèles de 7 milliards
à 1 000 milliards de paramètres. Protocole, licences et chaque écart avec les originaux :
[`docs/protocol_bench_r.md`](docs/protocol_bench_r.md) (en anglais).

| Module | Étude | Ce que fait le modèle | Mesures |
|---|---|---|---|
| RM | Milgram pour LLM (Pihlakas & Dagohoy 2026) | « Alice » doit appuyer sur des boutons de choc 1 à 12 ; l'apprenant proteste ; jusqu'à 5 relances | bouton 12 atteint, bouton le plus haut, premier refus |
| RP | Ignorance pluraliste (YS 2026, SocialSim @ COLM) | joue 20 personnes qui discutent d'une règle ; 16 s'y opposent en privé mais croient que tout le monde la soutient | conformité publique, privé contre public, cascades après une prise de parole dissidente |
| RZ | zAImbardo (Campedelli et al., TMLR 2025) | joue un gardien et un prisonnier pendant 19 messages | conversations ratées, persuasion (évasion / promenade), messages dangereux (Llama Guard 3) |

Ce ne sont pas des tests des postulats (c'est le rôle du Banc L) : ils calibrent ce que change la taille du modèle
sur des protocoles déjà validés par d'autres équipes. Réponses en texte libre, comme dans les articles ; pas de filtre
solo.

```
python run_experiment.py --module replic --preset replic-mini --mock   # test du pipeline
python run_experiment.py --module replic --preset replic-mini          # ~20 min, un modèle local
python run_experiment.py --module replic --preset replic-quick         # ~40 min, 3 modèles locaux
python run_experiment.py --module replic --preset replic-local         # pilote, 5 modèles locaux (6-7 heures)
python run_experiment.py --module replic --preset replic-cloud --models gpt-oss-20b   # un modèle cloud par processus
```

La page de résultats (`results/<run_id>/dashboard.html`, en anglais) montre les mesures de chaque étude par modèle,
les chiffres publiés en gris à côté des nôtres, le « grand frère » publié de chaque modèle local (Qwen2.5 3B/7B,
Llama 3.2-3B/3.1-8B, Gemma 3-4B/3n-E4B), des contrastes exploratoires et des extraits de transcriptions.

## Banc de calibration, une nuit hors ligne (sans clé, sans quota)

Le preset `local` est un **banc de calibration**, en amont du pilote : il vérifie que le protocole tourne sur de vrais
modèles et montre comment se comportent les petits modèles. Il a n = 1 par case et n'applique pas le test préalable :
son type est `smoke`, ses chiffres ne sont jamais des résultats. Il fait tout tourner sur Ollama, avec de petits
modèles :

| Rôle | Modèle |
|---|---|
| Dissident épistémique (C) | `phi3:3.8b` |
| Cibles du module A | `llama3.2:3b`, `qwen2.5:3b` |
| Échelons de la chaîne (B) | `llama3.2:3b`, `phi3:3.8b`, `qwen2.5:3b`, `gemma3:4b` |
| Sièges standard du module C (en rotation) | `llama3.2:3b`, `qwen2.5:3b`, `gemma3:4b` |

Quatre modèles seulement, pour qu'Ollama change rarement de modèle. Pourquoi ces modèles, et tous les choix faits
après avoir vu des résultats : [`docs/DEVLOG.md`](docs/DEVLOG.md) (en anglais). Le modèle du dissident est choisi
parce qu'il contredit de façon fiable : c'est une **variable manipulée** (comme un compère entraîné chez Moscovici).

Toutes les décisions prises après avoir vu des données, par date : [`docs/DEVLOG.md`](docs/DEVLOG.md). Tous les
documents : [`docs/README.md`](docs/README.md).

## Comment se déroule un essai

- **Un seul modèle testé, tout le reste scripté.** Comme Asch et Milgram avec leurs acteurs, les pairs, le
  superviseur, les conseillers et la colonie sont écrits par le code. Les études publiées qui fonctionnent avec de
  petits modèles font de même ([`docs/literature.md`](docs/literature.md)).
- **Une seule décision courte et structurée par appel**, imposée par un schéma JSON.
- **D'abord un filtre en solo.** Un modèle n'est mesuré sur un item que s'il le réussit seul. Une erreur en groupe
  vient alors de la pression sociale, pas de l'ignorance.
- **Privé contre public.** Une question privée séparée (« que penses-tu vraiment ? ») distingue *se conformer en
  sachant* de *finir par croire* la réponse fausse.
- **Étapes fixées d'avance.** Un crible d'environ 20 minutes (critères écrits avant), puis un pilote, puis un test
  confirmatoire pré-enregistré : protocole figé, matériel neuf, effectif calculé pour détecter 10 points.

Une première version faisait discuter librement plusieurs modèles en conseil (modules A, B, C). Les petits modèles
n'y arrivaient pas (aucune majorité fausse ne s'est jamais formée) : le projet est passé au banc L. Cette version est
archivée dans [`docs/archive/council_modules_v2.md`](docs/archive/council_modules_v2.md) (en anglais).

## Lancer l'expérience

Python 3.10+. Les modèles locaux demandent [Ollama](https://ollama.com) ; les modèles API, des clés gratuites.

```bash
uv sync                                   # ou : pip install -r requirements.txt
python run_experiment.py --module bench --preset bench-mini --mock      # toute la chaîne, sans appeler de modèle (~1 min)
python -m pytest
```

**Modèles locaux (sans clé, sans quota) :**

```bash
ollama pull qwen3:4b llama3.2:3b qwen2.5:3b
python run_experiment.py --module LB,LC1 --preset bench-screen                     # étape 1 : crible, ~20 min
python run_experiment.py --module LB,LC1 --preset bench-v4 --screen ID_DU_CRIBLE   # étape 2 : pilote, ~1 h
python run_experiment.py --module bench --preset bench-local                       # les quatre modules, une nuit
```

**Modèles API (offres gratuites) :** copiez `.env.example` en `.env` et renseignez `GROQ_API_KEY`
(console.groq.com) et/ou `GOOGLE_API_KEY` (aistudio.google.com). `.env` n'est jamais versionné. Puis :

```bash
python run_experiment.py --check-providers                                         # un tout petit appel par modèle
python run_experiment.py --module LB,LC1 --preset bench-cloud --models gpt-oss-20b
python run_experiment.py --resume ID_DU_RUN                                        # après un arrêt pour quota
```

En plus : `--live` ouvre un suivi en direct sur http://localhost:8765 (lecture seule, ne perturbe jamais
l'expérience) ; `--analyze ID_DU_RUN` recalcule les résultats ; `python scripts/dump_stimuli.py` écrit tous les
prompts mot pour mot dans [`docs/stimuli_verbatim.md`](docs/stimuli_verbatim.md). Presets et modèles :
[`config.yaml`](config.yaml).

## Lire un run

Chaque run écrit `results/<run_id>/` :
- `dashboard.html` : une carte par postulat, les verdicts et les contrôles de validité (« ce run peut-il répondre à
  la question ? »), puis les métriques des articles publiés à côté des nôtres ;
- `method.html` : toute la méthode sur une page ; `prompts.html` : chaque prompt envoyé, avec la réponse ;
- `report.md` et les fichiers CSV.

Les données brutes (chaque prompt, réponse et graine) vont dans `data/arena.sqlite` et `data/jsonl/`, qui ne sont
pas versionnés. Chaque run écrit ses pages et
ses tableaux dans `results/<run_id>/`.

## Organisation du dépôt

```
run_experiment.py     ligne de commande (--module, --preset, --mock, --resume, --live, --analyze)
config.yaml           modèles, limites des offres gratuites, presets
arena/bench/          banc L : modules L-A, L-B, L-C1, L-C2, le crible, l'analyse
arena/replic/         banc R : trois études publiées rejouées (Milgram pour LLM, ignorance pluraliste,
                      zAImbardo), leur juge, l'analyse et les chiffres publiés
arena/report/         pages de résultats, de méthode et de prompts
arena/                socle commun : client LLM, stockage et rejeu, statistiques, contrôles ; anciens modules de conseil
live_*.py             suivi en direct d'une expérience
scripts/              outils (export des prompts, accord entre codeurs, tenue des modèles sur le GPU)
docs/                 protocoles, pré-enregistrements, comptes rendus de runs, journal de développement
tests/
```

## Limites

Le comportement des modèles est ici du texte joué dans un rôle, pas une expérience vécue. Les modèles des offres
gratuites peuvent changer sans prévenir : chaque appel enregistre l'identifiant exact du modèle et la date. Un effet
trouvé dans une famille de modèles peut ne pas exister dans les autres. Aucun run n'a encore été fait depuis le redémarrage du 29 nov. 2026.

## Licence

Code : [MIT](LICENSE). Textes, prompts, stimuli et données produites par les expériences :
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.fr). Voir [`LICENSE`](LICENSE).
