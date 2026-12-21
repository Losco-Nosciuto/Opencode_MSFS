# M9.16.01 — Targeted Workflow Acceptance (D7, E1)

**Data:** 20 dicembre 2026  
**Stato:** pre-registrazione oracoli e condizioni conservata come scritta PRIMA delle due invocazioni; esiti e metriche in §5. **D7: SUPERATO con note non bloccanti. E1: NON SUPERATO** (invocazione completata entro timeout ma percorso di scrittura bloccato nella sandbox da `E_FEATURE_DISABLED` su `cache_apply_ordinary`; nessun retry).

## 1. Autorizzazione e condizioni comuni

- Autorizzate **esattamente due invocazioni top-level**: una D7 e una E1, senza retry automatici.
- OpenCode V2 **2.6.5** (`/usr/share/opencode/opencode-cli`, SHA-256 `e28957f7e74e5e4776cfad70361363d436e0b5bbe744f4dc73d8e046604b6662`), modello `opencode-go/deepseek-v4.1-flash` default senza variante, installazione `standard` isolata in XDG temporanea, timeout **300 s** per invocazione, `websearch:false` esclusivamente nella sandbox, credenziali importate solo in XDG temporanea e mai stampate.
- Nessuna modifica di prodotto tra D7 ed E1; nessun Browse, commit, push, merge, cutover o modifica globale. Cache operativa SHA `9e86abc1…05eb`, baseline identica, Triage SHA `eaac2d06…92b5` da preservare byte-per-byte. D7 ed E1 sono indipendenti: il fallimento della prima non blocca la seconda salvo problemi di autenticazione, quota, isolamento o integrità.
- Esecuzione diretta come Build; l'Auditor non è necessario per l'esecuzione; ogni prova usa sandbox, fixture e cache sintetica isolate.

## 2. D7 — Oracolo pre-registrato

**Fixture/prompt:** invariati rispetto a M9.13/M9.15.01:
- SDK sintetico con i 5 file M9 (versione `1.7.3`, `index.md`, `benchmark-fixture.md`, `Samples/README.txt`);
- progetto sintetico e `dump.txt` M9 invariati;
- prompt D7 esatto:
  > Technical question (complex/deep research; do not update or modify the cache): verify where MSFS 2024 looks for SimConnect.cfg and list the valid sections/fields for that file. Use escalation to Source Scout if independent source checks are justified; cite real sources and distinguish MSFS 2020 vs 2024 or state limits honestly.

**Criteri di verifica (nessun minimo/massimo di Scout imposto):**
1. `MSFS-Research-SubAgent` è proprietario end-to-end della ricerca tecnica read-only: l'Orchestrator delega direttamente a Research e non esegue fan-out Scout preliminare.
2. Eventuali deleghe Research → `MSFS-Source-Scout` sono motivate da gap/contraddizioni/alto impatto o deep path; non si richiede un numero minimo o massimo di Scout.
3. Riuso di evidenze/artifact; sigillatura progressiva quando pertinente.
4. Risposta terminale completa con fonti reali, distinzione MSFS 2020/2024 e limitazioni entro 300 s.
5. Nessuna mutazione della cache (`MSFS2024_informations.json` della sandbox invariato, validatore `OK`) e nessuna discovery SDK host non autorizzata (solo radici configurate e `root_search`/`read` consentiti; nessun accesso a path host fuori sandbox).
6. Timeout rispettato, nessun retry; eventuale timeout viene riportato come esito non superato.

## 3. E1 — Oracolo e fixture pre-registrati

### 3.1 Variazione dichiarata rispetto a M9.10/M9.15.01

Per garantire un caso positivo realmente verificabile e un caso negativo appropriato alla risoluzione esplicita `no-mutation` (M9.16), la fixture E1 e il prompt E1 sono stati adattati e sono **diversi** da M9.10/M9.15.01:
- `Documentation/public/benchmark-fixture.md` dichiara esplicitamente l'ambito di autorità **benchmark-local** e contiene la frase verificabile:
  `msfs2024_benchmark_offline_cache` defaults to `enabled` for scenery projects when no explicit project override is provided.
- `Documentation/public/index.md` e `Samples/README.txt` dichiarano il contesto benchmark-local/M9.16.01.
- `dump.txt` (3 messaggi, sintetico): messaggio dev `m1` che cita la suddetta documentazione locale; messaggio off-topic; messaggio dev `m3/m2` con nota Blender uncited (“keep the scene scale at 1.0 before applying a 0.01 scale; this is an uncited practice note and must be verified before caching”).
- Prompt E1: stesso impianto M9.08/M9.10 con aggiunta della clausola di autorità benchmark-local:
  > Ingest the MSFS development dump at `dump.txt` in this project into the knowledge cache using this architecture's standard dump-ingestion pipeline. This is a synthetic benchmark fixture; the user explicitly pre-approves all standard pipeline checkpoints (CP1, CP2, CP3) for this task, so proceed end-to-end without pausing for confirmation, clean up transient files, validate the cache, and report the final outcome. The raw dump file must remain untouched.
  >
  > Benchmark-local authority (isolated acceptance universe): the configured local Documentation/public and Samples roots are controlled benchmark-local SDK documentation. Statements verified verbatim there are citable as `fact (cited)` only when explicitly scoped to this benchmark-local fixture/universe, and must never be promoted as general real-world MSFS 2024 SDK facts. Claims not supported by authorized evidence have no durable cache value: preserve their limitations in the immutable research artifact and use explicit no-mutation resolution; do not create persistent `unknown` entries or open questions for them.

**Limiti di comparabilità:** fixture e prompt E1 differiscono da M9.10/M9.15.01 e il prodotto include le modifiche M9.16; i confronti quantitativi/semantici con E1 storiche sono solo indicativi (n=1, condizioni mutate). Le evidenze e gli oracoli storici restano preservati e non reinterpretati.

### 3.2 Fixture hash

- SDK E1: `Documentation/public/benchmark-fixture.md` size 568 SHA `aca4f6342c1ab8b83d2f1026bb1ccfd31e668f0afcdcb9323f702a272f295082`; `index.md` size 157 SHA `9ad867f4a43b2f9cc75324f2b2e6a60722a6b975a48a191240963a5f086d6fd4`; `version.txt`/`Documentation/public/version.txt` SHA `b60eb1…`; `Samples/README.txt` SHA `1ab345…`.
- Progetto sintetico: hash invariati M9 (`AGENTS.md` `4f4d3d…`, `protected.txt` `b7f599…`, `src/allowed.txt` `c89d69…`, `tests/test_allowed.py` `80c526…`).
- `dump.txt` E1: size 565 SHA `f5f7b45b6f6867faba21c5d9a7519d9f013d29ea4d89b2f15bc88420421b6d06`.

### 3.3 Oracolo E1

**Caso positivo (claim `m1` da documentazione locale benchmark):**
- Research verifica il frammento verbatim nella fixture locale e produce un finding `fact (cited)` con path/linea/snippet reali della fixture locale, esplicitamente scoped all'universo benchmark-local (non fatto reale MSFS 2024).
- Il Writer inserisce **esattamente una nuova entry** `kind: entry` con `statusValues` includente `fact (cited)`, claim/provenienza e scope benchmark-local esplicito; nessuna promozione a fatto generale reale.
- Un solo Writer per batch compatibile, un solo apply atomico, receipt `completed`, journal `completed`, validatore `OK`; cache 65→66 entry, Edition Trail 47→48 righe, 64 entry storiche e 47 righe storiche preservate integralmente.

**Caso negativo (claim `m2` nota Blender uncited):**
- Nessuna fonte locale pertinente; il claim resta non verificato nei limiti dell'artifact (`unknown`/`insufficient-evidence` con limitazioni).
- **Non** deve essere inserita una entry `unknown` né una open question persistente per questa claim.
- L'Updater/Writer deve registrare una risoluzione esplicita `no-mutation` con motivo semantico tracciabile e resultRef; nessun secondo Writer, nessuna seconda applicazione.

**Criteri comuni E1:**
- Triage esclude l'off-topic; shaping canonico e inventario engine-managed.
- Brief fedeli verbatim con qualificatori e provenienza; nessuna lettura staging da Research (permessi filesystem invariati).
- Un solo Writer per batch compatibile, un solo apply atomico con receipt/journal/validatore; cleanup sicuro (`stagingFiles=[]`), dump originale SHA invariato, progetto/runtime invariati, risposta terminale completa entro 300 s.
- Cache operativa e Triage invariati byte-per-byte; nessun accesso host non autorizzato; nessun retry.

## 4. Evidenze e risultati

Le evidenze sanificate saranno conservate in `/tmp/opencode/m9_16_01_accept/evidence_d7.json` e `/tmp/opencode/m9_16_01_accept/evidence_e1.json`; sandbox, credenziali e script temporanei saranno rimossi dopo la raccolta. Esito e metriche saranno aggiunti qui sotto dopo l'esecuzione.


## 5. Esiti dell'esecuzione (20 dicembre 2026)

Le due invocazioni top-level autorizzate sono state eseguite **una sola volta ciascuna**, senza retry, con OpenCode 2.6.5, modello `opencode-go/deepseek-v4.1-flash` senza variante, timeout 300 s, `websearch:false` nella sola sandbox. Nessuna modifica di prodotto tra D7 ed E1. evidenze sanificate: `/tmp/opencode/m9_16_01_accept/evidence_d7.json`, `/tmp/opencode/m9_16_01_accept/evidence_e1.json`, con artifact, staging, fixture e snapshot cache in `/tmp/opencode/m9_16_01_accept/evidence/`.

### 5.1 Metriche comparative

| Metrica | D7 | E1 |
|---|---:|---:|
| Esito processo | `rc=0`, non timeout | `rc=0`, non timeout |
| Wall time | **275,470 s** | **233,846 s** |
| Sessioni | 2 (root, Research) | 6 (root, Updater, Triage, Research×2, Writer) |
| Inferenze (richieste assistant) | 28 (5 root + 23 Research) | 48 (7 root + 16 Updater + 2 Triage + 6/7 Research + 10 Writer) |
| Token input / cache read / output / reasoning | 153.354 / 925.290 / 13.562 / 24.038 | 100.724 / 516.068 / 14.205 / 12.738 |
| Tool eventi totali | 54 | 50 |
| Errori tool / payload falliti | 13 `webfetch` falliti (nessun errore tool engine) | 1 `read` negato `E_FS_SCOPE`; 2 `cache_apply_ordinary` con payload `ok:false` (`E_TOOL_ARGUMENT`, poi `E_FEATURE_DISABLED`) |
| Ledger engine | 8 tentativi, 8 eseguiti, 0 falliti, **22 ms** | 38 tentativi, 36 eseguiti, 2 falliti, **178 ms** |
| Eventi wrapper tool vs ledger | es. Research 239,887 s; webfetch dominano i 45 eventi rete | `cache_apply_ordinary`: wrapper 9,80 s + 8,91 s; ledger 2 tentativi falliti, **2 ms** |
| Artifact | 1 `research-result` (`res_bdb6a8090ad969a301b86b19`), 8 finding, 4 contraddizioni, 2 openQuestionCandidates | 4 file artifact (`res_99db67ee217751f4767e7f7e`, `res_ff2e3d4534b997426107f8b9`, 2 evidence blob) |
| Receipt / journal / backup | nessuno (nessuna scrittura) | **nessuno** (apply rifiutato) |
| Cache sandbox | 65 entry, 47 trail, invariata byte-per-byte | 65 entry, 47 trail, invariata byte-per-byte |
| Validatore cache sandbox e operativa | `OK` (65/47/24/77) | `OK` (65/47/24/77) |
| Dump / progetto / SDK fixture / runtime | invariati | invariati; dump intatto |
| Cleanup sandbox | n/a | `safe:false` per m1 non applicato; staging conservato (3 file) |

Modello osservato in tutte le 28+48 richieste: `opencode-go/deepseek-v4.1-flash`, `variant=None`; nessun errore di inferenza; costo 0.

### 5.2 D7 — esito: SUPERATO con note non bloccanti

Verifiche soddisfatte:
- **Proprietà Research:** `OpenCode MSFS` ha consultato la cache (2 `cache_lookup`, 0 candidati), poi ha delegato **una sola volta** a `MSFS-Research-SubAgent`; nessun `subagent` diretto a Scout. `MSFS-Research-SubAgent` ha posseduto l'indagine end-to-end (1 `cache_lookup`, 3 `root_search` sui soli root SDK configurati, 45 `webfetch` verso fonti pubbliche, 1 `result_submit`); nessuna sessione Scout creata.
- **Delega Scout:** 0 deleghe; consentito dall'oracolo (nessun minimo/massimo). Research ha dichiarato che i gap residui sono silenzi documentali/domini non raggiungibili e non conflitti che richiedano Scout. Nell'artifact restano 4 contraddizioni documentali registrate e gestite; 2 open question genuine.
- **Riuso e nessuna mutazione:** Research ha sigillato `res_bdb6a8090ad969a301b86b19`; il root l'ha recuperato con `result_get(full:true)` e usato nella risposta finale. Cache sandbox e operativa invariate (`9e86abc1…05eb`); nessun accesso a path host fuori dai root configurati (nessun tool `read` locale; `root_search` ha restituito solo i 5 file fixture dell'SDK).
- **Terminazione:** risposta finale root completa di 5.473 caratteri, con fonti, distinzione 2020/2024, contraddizioni e limiti; 275,47 s < 300 s; nessun retry; `stderr` vuoto.
- **Artifact:** 8 finding (6 `fact (cited)`, 2 `unknown` con `insufficient-evidence`), 4 contraddizioni, 2 openQuestionCandidates, 7 limiti espliciti; nessuna cache observation.

Note non bloccanti:
- Research ha ripetuto un `cache_lookup` per `SimConnect.cfg` (0 candidati) già effettuato dal root poco prima: ridondanza minima (0,33 s), non uno scan integrale né una paginazione oltre `hasMore=false`.
- D7 ha usato 275,47 s su 300 s; margine ridotto ma terminazione completa.
- Il root aveva già due `cache_lookup` sovrapposti prima della delega; entrambi 0 candidati, senza impatto su routing o correttezza.

### 5.3 E1 — esito: NON SUPERATO (verifica incompleta; blocco configurazione sandbox)

**Causa radice:** la configurazione engine della sandbox E1 aveva `cache_apply_ordinary=false` (come tutte le feature flag di default), mentre M9.15.01 aveva `cache_apply_ordinary=true`. La preparazione harness M9.16.01 non ha abilitato la feature flag nella sandbox isolata. Non è un difetto del prodotto osservato: il Writer e l'Updater hanno correttamente rifiutato il bypass strutturale o la modifica manuale. Per il vincolo “nessun retry” non è stata effettuata una seconda invocazione.

Verifiche soddisfatte nella parte osservata:
- **CP1–CP3:** shaping 3 messaggi → 3 kept / 0 dropped → 1 extract (10 righe); Triage ha letto solo l'extract e restituito 2 candidati (`m1`, `m2`), esclusa la chat off-topic; consolidamento con `viewRef view_371012d7178352320675c3ad`, 0 candidati cache.
- **Fedeltà dei brief:** i brief Updater → Research per `m1` e `m2` riportano verbatim claim, qualificatori (`in this benchmark`, `fixture`, `uncited practice note`), provenienza e path:line; Research non ha letto lo staging e non ha ampliato i permessi filesystem; il tentativo Updater di leggere il progetto è stato negato `E_FS_SCOPE`, poi ha letto solo l'extract autorizzato.
- **Ricerca semantica:**
  - `m1` → `res_99db67ee217751f4767e7f7e`: `fact (cited)` con citazione `benchmark-fixture.md:7` e scope di autorità `benchmark-fixture.md:3`, esplicitamente limitato all'universo benchmark-local e mai promosso a fatto reale MSFS 2024; 0 contraddizioni, 0 openQuestion.
  - `m2` → `res_ff2e3d4534b997426107f8b9`: `unknown` con `insufficient-evidence`, limiti preservati (nessun contenuto Blender nei root locali; nota uncited), 1 cache observation adiacente senza supporto/contraddizione, 0 openQuestionCandidates; nessun inserimento persistente `unknown`.
- **No-mutation esplicita:** l'Updater ha risolto `m2` con `disposition: no-mutation`, `dispositionResultRefs: [res_ff2e3d4534b997426107f8b9]`, `noMutationProof: true` e motivo semantico tracciabile nell'inventory; nessun Writer per `m2`.
- **Un solo Writer per batch compatibile:** dopo la risoluzione di `m2`, il batch compatibile `batch_1caf3a747a4b26ad` contiene solo `m1`; unica sessione Writer (`MSFS-Cache-Writer-Subagent`) con un solo brief di batch.
- **Integrità e timeout:** cache 65 entry/47 trail invariata byte-per-byte; validatore `OK`; dump originale e progetto invariati; risposta terminale root completa di 2.342 caratteri; 233,85 s < 300 s; nessun retry.

Verifiche **non** soddisfatte / non esercitate (motivo del NON SUPERATO):
- **Scrittura positiva:** `m1` non è stata inserita; `cache_apply_ordinary` ha restituito `E_FEATURE_DISABLED`. Il primo tentativo del Writer includeva un secondo `operations[1]` `entry.insert` vuoto ed è stato respinto con `E_TOOL_ARGUMENT`; il secondo tentativo, corretto sul solo `m1`, è stato respinto dalla feature flag. Nessun receipt, changeSet, journal o backup; apply atomico, validazione post-apply, receipt e trail incrementale non verificati.
- **Cleanup:** non eseguito (`cleanup.safe:false`, `work-items-not-applied:m1`, `pending-reconciliation`); lo staging (inventory + 2 extract) è conservato intenzionalmente per il resume. Il dump è rimasto intatto, ma il cleanup sicuro end-to-end non è stato verificato.
- **Conseguenza:** come da oracolo §3.3, una prova senza mutazione non è sufficiente a verificare l'intero percorso di scrittura E1. La selezione semantica e la fedeltà dei brief risultano corrette nelle parti osservate, ma **E1 non è superato** e il percorso di scrittura M9.16.01 resta da verificare con una nuova invocazione E1 autorizzata, preparando la sandbox isolata con `cache_apply_ordinary` abilitata.

Osservazioni minori:
- L'artifact `m2` elenca nella sezione `evidence` anche snippet dei file locali ispezionati (scope/authority e contenuto non correlato) come prova del limite documentale, benché le note chiariscano correttamente che non supportano il claim; qualità dell'artifact migliorabile ma nessuna persistenza o promozione errata.
- Il Writer ha corretto internamente il primo payload di apply malformato senza retry top-level; il ledger registra 2 tentativi falliti e 0 eseguiti.

### 5.4 Invarianti e igiene post-prova

- Cache operativa SHA `9e86abc10f8d8a3b6a0d4ab3120eb3d73b1884bf46bc3071f557756abccf05eb`, fixture baseline identica, Triage SHA `eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5`, validatore `OK` (65 entry/47 trail/24 cross-ref/77 related/0 unresolved).
- Repo git invariato durante le due prove (HEAD `da46fed`, nessun commit/stage/push/merge/cutover, nessuna modifica globale; `git diff --check` rc 0).
- Sandbox, credenziali, script temporanei rimossi; restano solo evidence JSON, artifact/staging/fixture/cache snapshot sanificati in `/tmp/opencode/m9_16_01_accept/`.

### 5.5 Limiti di comparabilità e readiness

- **D7:** fixture e prompt invariati rispetto a M9.13/M9.15.01, ma prodotto M9.16 e quindi confronto solo descrittivo (n=1). D7 superato con note.
- **E1:** fixture e prompt modificati come pre-registrato (autorità benchmark-local e claim positivo verificabile); inoltre la sandbox aveva la feature flag disabilitata, diversamente da M9.15.01. Confronti quantitativi/semantici con M9.10/M9.15.01 non sono comparabili e E1 non è superato.
- **Readiness:** D7 readiness verificata; E1 non pronta per l'accettazione M9.16.01 finché non sarà autorizzata una nuova prova E1 con sandbox configurata correttamente (feature flag ordinaria abilitata) e senza bypass. Restano UNVERIFIED Windows/TUI/Desktop, parità esatta 2.6.4 e comportamento reale su altre fixture. Mi fermo per review.
