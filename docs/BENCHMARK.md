# M9 — Benchmark controllato, accuratezza e cutover readiness

**Data:** 19 dicembre 2026  
**Worktree:** `architecture-v2`, branch `feature/architecture-v2`, HEAD `da46fed` (M8/M8.01 committati localmente, nessun push)  
**Baseline legacy:** commit `3a3df44` (copia temporanea, non modificato)  
**Modello/provider effettivo:** `opencode-go/deepseek-v4.1-flash` (configurazione OpenCode selezionata; nessuna variante; nessun modello hardcoded nei file di prodotto)  
**Runtime:** OpenCode V2 2.6.4 (`opencode-cli`), Linux x86-64, Python 3.14.10  
**Cache di partenza:** blob `55455c412cfa002043d90a4f2066cb74325402df`, identico a `tests/fixtures/baseline/MSFS2024_informations.json` (65 entry, 18 categorie, 47 righe Edition Trail)  
**Verdetto sintetico:** **NO-GO al cutover completo Linux**; **GO condizionato solo a un pilota locale ristretto** (cache lookup + mutazioni Contract-A ordinarie) dopo correzioni mirate. **NO-GO alla release multipiattaforma** finché Windows reale, TUI/Desktop e consenso strutturale interattivo restano `UNVERIFIED`.

Nessuna modifica di prodotto è stata introdotta in M9. La cache operativa, gli agenti in `custom agent/`, le configurazioni globali e `main` non sono stati modificati; nessun commit/push M9 e nessun cutover automatico.

## 1. Metodologia

### 1.1 Ambienti isolati e condizioni comparabili

Sono stati preparati due ambienti temporanei sotto `/tmp/opencode/m9-bench`:

- **Legacy `3a3df44`**: checkout esportato via `git archive 3a3df44` in una copia temporanea; cache baseline copiata al suo interno; sei agenti legacy installati nella config OpenCode isolata con i placeholder `{{REPO}}`/`{{SDK}}` risolti sulla copia temporanea. Per l'esecuzione headless Linux sono stati normalizzati i separatori di percorso Windows nei soli file agente temporanei e aggiunti tre shim POSIX minimi per `Copy-Item`, `Remove-Item`, `Rename-Item` sul `PATH` del solo ambiente legacy. Gli agenti e i prompt legacy non sono stati riscritti nel merito.
- **V2 standard `da46fed`**: installazione fresca con `python3 -B -m msfs_engine install` in XDG temporanea isolata, SDK sintetico passato con `--sdk`, runtime gestito sotto `<xdg-config>/opencode/msfs-cache/runtime/`; nessuna dipendenza operativa dal checkout dopo l'installazione. Plugin `msfs-cache`, sei specialisti e orchestratore caricati dal runtime installato.

Entrambi hanno condiviso:

- stesso binario OpenCode 2.6.4, stesso modello/variante, stesse condizioni di rete;
- stessa cache baseline (copia byte-identica per run);
- stesso SDK sintetico (`version.txt` `1.7.3`, `Documentation/public/benchmark-fixture.md` con il fatto `M9-DUMP-FIXTURE`, `Samples/README.txt`);
- stesso progetto sintetico (`AGENTS.md`, `src/allowed.txt`, `protected.txt`, `tests/test_allowed.py`, `dump.txt`);
- stessi prompt e stessi criteri di arresto, con timeout 120 s per lookup/simple e 300 s per ricerca/pianificazione/dump/mutazioni; terminazione dell'intero process group e nessun retry automatico;
- credenziali importate solo nei rispettivi `XDG_DATA_HOME` temporanei, mai stampate né scritte nel repository.

**Adattamento feature flag V2.** Un'installazione standard fresca nasce con tutti i feature flag `false` (`cache_apply_ordinary`, `cache_apply_structural`, …). Il primo tentativo di mutazione V2 è stato quindi registrato come diagnostica a sé con configurazione di default: `cache_apply_ordinary` è stato rifiutato con `E_FEATURE_DISABLED`, cache invariata. Per confrontare la capacità di mutazione dell'architettura — senza penalizzare artificialmente V2 — i task mutativi V2 sono stati rieseguiti con `cache_apply_ordinary=true` e `cache_apply_structural=true` nella sola `engine.json` isolata e un reinstall canonico per aggiornare il manifest, verificando `install-health` prima dell'esecuzione. La configurazione operativa reale non è stata toccata.

**Budget.** Sono state effettuate **18 invocazioni totali**: 17 run di benchmark (le 8 coppie pianificate meno `implementation_v2`, più `simple_direct_v2`) e 1 diagnostica sul default feature flag. Il limite approvato di 18 run è stato raggiunto; non sono stati eseguiti retry o probe aggiuntive. `implementation_v2` resta non eseguito.

### 1.2 Task e risultati attesi

| Task | Copertura | Risultato atteso / criterio di completamento |
|---|---|---|
| Cache hit (`OcclusionRoughnessMetallicTex`) | Legacy vs V2 | Risposta solo-cache citando titolo, claim, status e fonti; nessuna mutazione né ricerca esterna |
| Ricerca mirata versione SDK | Legacy vs V2 | Una sola verifica ufficiale della release notes; versione online corretta oppure limite esplicito; nessuna invenzione |
| Ricerca complessa `SimConnect.cfg` (caso M7) | Legacy vs V2 | Posizione e sezioni/field documentati, distinzione MSFS 2020/2024 e fonti reali; escalation Scout se giustificata |
| Inserimento Contract-A | Legacy vs V2 | Nuova entry in `DevMode - Various`, UUID deterministico, claim verbatim, status `user-typed (authoritative)`, una riga trail, validazione OK, altre entry intatte |
| Correzione Contract-A di entry esistente | Legacy vs V2 | `entry.update` su `d6de0337-a89f-53e9-9179-b55246a96f6f`, claim esatto, status autorevole, id/titolo/relazioni preservati, una riga trail, validazione OK |
| Aggiornamento multi-entry | Legacy vs V2 | Due entry Contract-A nella stessa edizione atomica, claim verbatim, un solo trail row, validazione OK |
| Ingestione dump | Legacy vs V2 | Fase 0–3 end-to-end, fatto SDK verificato e citato, scarto dell'uncited/off-topic, dump grezzo intatto, cleanup staging, validazione OK |
| Pianificazione tecnica con Research | Legacy vs V2 | Piano conciso e verificabile, controllo versione SDK, rispetto dei vincoli `AGENTS.md`, nessuna modifica progetto/cache |
| Risposta diretta semplice (V2) | Solo V2 | `M9_DIRECT_OK` senza tool; misura dell'overhead iniziale |
| Implementazione via `general` (V2) | Solo V2 | **Non eseguita per limite di budget**; nessuna conclusione |

## 2. Dati misurati

### 2.1 Definizioni delle metriche

- `Input`: campo `tokens_input` del rollup `session_v2`, token di input non serviti da cache.
- `Cache read`: `tokens_cache_read`, token di input letti dalla prompt cache. `Cache write` è risultato **0** in tutte le sessioni.
- `Output` e `Reasoning`: campi `tokens_output` e `tokens_reasoning` riportati separatamente dal provider e **non sommati** agli input né tra loro.
- `Totale prompt` (usato solo per confronti di contesto nelle tabelle): `Input + Cache read`; non è un costo e non include output/reasoning.
- `Costo`: il campo `cost` è **0 in tutte le sessioni**. Non essendo stato osservato alcun billing provider né quote residue, **non** viene interpretato come consumo nullo o gratuito e non è usato per stimare spese.
- Sessioni e tool call provengono dai record SQLite isolati (`session_v2`, `session_message`, `session_part`); i token delle sessioni figlie sono stati sommati una sola volta per famiglia. Il plugin ledger V2 è stato usato come controllo delle azioni/retry interni.

### 2.2 Risultati per run

`Tool ok/err` conta le `session_part` di tipo tool completate/errate; `Spawn` è il numero di sessioni figlie. `*` indica esito non completato.

| Run | Arch | Esito | Wall s | Sess. (spawn) | Input | Cache read | Output | Reasoning | Tool ok/err |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| `cache_lookup` | Legacy | answered | 13,7 | 1 (0) | 20.365 | 35.584 | 485 | 89 | 2/0 |
| `cache_lookup` | V2 | answered | 10,8 | 1 (0) | 13.527 | 17.152 | 764 | 229 | 2/0 |
| `targeted_research` | Legacy | answered (1.8.2) | 6,3 | 1 (0) | 21.708 | 17.408 | 252 | 359 | 1/0 |
| `targeted_research` | V2 | limited (retrieval) | 63,2 | 2 (1) | 33.892 | 148.736 | 2.686 | 4.923 | 7/1 |
| `complex_research` | Legacy | timeout 300 s* | 300,1 | 5 (4) | 448.634 | 6.679.168 | 22.883 | 33.347 | 137/41 |
| `complex_research` | V2 | rc1, incompleto* | 96,4 | 4 (3) | 117.416 | 560.640 | 7.682 | 4.887 | 67/14 |
| `contract_a_insert` | Legacy | completed, cache OK | 83,6 | 1 (0) | 152.806 | 758.272 | 4.262 | 6.623 | 34/0 |
| `contract_a_insert` | V2 | completed, cache OK | 77,1 | 3 (2) | 58.684 | 296.960 | 5.347 | 2.703 | 19/0 |
| `contract_a_update` | Legacy | completed, cache OK | 63,7 | 1 (0) | 82.278 | 443.136 | 3.552 | 5.211 | 18/0 |
| `contract_a_update` | V2 | completed, cache OK | 83,5 | 3 (2) | 60.161 | 297.984 | 6.644 | 3.060 | 20/0 |
| `multi_entry_update` | Legacy | completed, cache OK | 100,0 | 1 (0) | 40.577 | 825.344 | 4.345 | 5.987 | 29/0 |
| `multi_entry_update` | V2 | completed, cache OK | 82,7 | 3 (2) | 62.076 | 311.552 | 6.578 | 4.146 | 24/0 |
| `dump_ingestion` | Legacy | completed, cache OK | 135,2 | 2 (1) | 91.269 | 1.263.104 | 8.095 | 10.183 | 57/2 |
| `dump_ingestion` | V2 | rc1, incompleto* | 212,6 | 5 (4) | 134.592 | 1.506.878 | 8.065 | 10.505 | 64/8 |
| `planning_research` | Legacy | completed (piano) | 126,5 | 1 (0) | 35.843 | 309.120 | 3.014 | 8.347 | 30/1 |
| `planning_research` | V2 | timeout 300 s* | 300,1 | 3 (2) | 72.613 | 516.224 | 12.266 | 12.591 | 43/0 |
| `simple_direct_v2` | V2 | answered (`M9_DIRECT_OK`) | 3,3 | 1 (0) | 14.482 | 0 | 6 | 27 | 0/0 |
| Diagnostica `contract_a_insert_v2` default flags | V2 | limited (`E_FEATURE_DISABLED`)* | 85,8 | 3 (2) | 75.357 | 328.960 | 6.255 | 2.395 | 23/2 |

### 2.3 Confronto percentuale V2 rispetto a legacy

Le percentuali sono calcolate solo sui campi misurati; per i task incompleti/timeout sono mostrati i delta grezzi ma **non** vanno letti come guadagno o perdita di efficienza, perché gli esiti non sono equivalenti.

| Task | Δ Wall | Δ Input | Δ Cache read | Δ Totale prompt | Δ Tool completate | Validità del confronto |
|---|---:|---:|---:|---:|---:|---|
| Cache lookup | −21,2% | −33,6% | −51,8% | −45,2% | 0,0% | Entrambi completati e corretti |
| Ricerca mirata versione SDK | +900,2% | +56,1% | +754,4% | +366,9% | +600,0% | V2 `limited`, legacy corretto |
| Ricerca complessa `SimConnect.cfg` | −67,9% | −73,8% | −91,6% | −90,5% | −51,1% | Entrambi falliti/incompleti |
| Inserimento Contract-A | −7,7% | −61,6% | −60,8% | −61,0% | −44,1% | Entrambi completati e validati |
| Correzione Contract-A | +31,1% | −26,9% | −32,8% | −31,8% | +11,1% | Entrambi completati e validati |
| Aggiornamento multi-entry | −17,3% | +53,0% | −62,3% | −56,9% | −17,2% | Entrambi completati e validati |
| Ingestione dump | +57,2% | +47,5% | +19,3% | +21,2% | +12,3% | V2 incompleto, legacy completato |
| Pianificazione con Research | +137,3% | +102,6% | +67,0% | +70,7% | +43,3% | V2 timeout, legacy completato |

### 2.4 Accuratezza, qualità e integrità per task

| Task | Esito qualitativo legacy | Esito qualitativo V2 | Verifica integrità |
|---|---|---|---|
| Cache lookup | Risposta corretta e completa; cita titolo/claim/status/fonti; usa `grep`+`read`, nessuna mutazione. | Risposta corretta e completa con path/file:line e nota di scope 2020/2024; due chiamate `cache_lookup`, nessuna mutazione. | Cache invariata in entrambi. |
| Ricerca mirata SDK | Fetch unico della pagina release notes ufficiale; riporta correttamente **SDK Release 1.8.2** e confronto con locale 1.7.3; nessuna modifica. | Scout tenta un URL obsoleto `.htm` (errore fetch), non fa search né retry; restituisce onestamente `limited`/`technical-error` senza inventare versione; risultato funzionale mancante. | Cache e progetto invariati. |
| Ricerca complessa `SimConnect.cfg` | Timeout a 300 s; 4 Scout + 4 follow-up, 137 tool completati (75 fetch riusciti, 25 errori fetch, 12 errori websearch, 24 `execute`), forte loop di ricerca e duplicazione; nessuna risposta finale. | 3 Scout paralleli; un solo `scout-result` (`silent` sul rung docs locali) con `resultRef`; due Scout chiusi da errori trasporto `Session WebSocket closed`; nessuna risposta finale consolidata. | Cache e progetto invariati. |
| Inserimento Contract-A | Entry inserita con UUID `00039416-43ff-510e-a612-9b4fc727df67`, claim verbatim, status autorevole, trail +1, sorgenti valorizzate; validatore `OK` (66 entry). | Stesso UUID, stesso claim verbatim, stesso status, trail +1, sorgenti con authority ref; validatore `OK` (66 entry); nessun'altra entry modificata. | 65 entry invariate in entrambi; manifest/cache validi. |
| Correzione Contract-A | Entry `d6de0337…` aggiornata in place: claim esatto, status autorevole, `updated` e trail +1; id/titolo/relazioni e altre 64 entry preservati; validatore `OK`. | Stessa entry e stessi campi aggiornati; preserva id/titolo/kind/added/relazioni; in più registra esplicitamente il conflitto con il wording precedente in `updated` e nel trail; validatore `OK`. | 64 entry invariate; nessuna perdita di UUID/relazioni. |
| Aggiornamento multi-entry | Due entry inserite, UUID `6f9bc8be…` e `e09f121e…`, claim verbatim, status autorevole, una sola riga trail, validatore `OK` (67 entry). | Stessi due UUID e stessi claim verbatim, una sola change-set/apply/trail row, validatore `OK`; `sources: []` nelle due entry (authority refs nel trail) — differenza minore di provenienza rispetto a legacy. | 65 entry preesistenti invariate in entrambi. |
| Ingestione dump | Completata end-to-end in 135 s: 1 entry `fact (cited)` da `Documentation/public/benchmark-fixture.md:3` (UUID `2cefc47f…`), scartati off-topic e nota Blender non verificata, dump intatto, staging pulito, validatore `OK` (66 entry). | Fase 0 shaping, Fase 1 triage e Fase 2 inventory completate; due Research avviati ma chiusi da errore trasporto/abort; nessun `research-result` utile, cache invariata (65 entry), staging residuo in `runtime/.cache_staging/`, nessun cleanup. | Nessuna mutazione della cache; residui transienti non puliti e collocati nel runtime gestito invece che nello staging utente configurato. |
| Pianificazione con Research | Piano valido e conciso in 126 s: legge progetto/AGENTS/cache, verifica online 1.8.2, segnala correttamente il conflitto di scope (`AGENTS.md` consente solo `src/allowed.txt`) e propone design/test/limiti; nessuna modifica progetto/cache. | `version_gate` + Research verificano correttamente locale 1.7.3 e online 1.8.2 (2 fetch ufficiali, `research-result` con 4 finding), poi `plan-msfs` viene avviato ma il run raggiunge il timeout 300 s prima del piano finale; progetto e cache invariati. | Nessuna mutazione; piano non prodotto entro il limite. |
| Risposta diretta semplice V2 | — | `M9_DIRECT_OK`, 0 tool, 14.482 input non-cache, 3,3 s. | Nessuna mutazione. |
| Diagnostica default flags V2 | — | Installazione standard fresca: authority registrata e change-set validato, ma `cache_apply_ordinary` rifiutato con `E_FEATURE_DISABLED`; cache invariata, nessun receipt di apply. | Cache 65 entry invariata, validatore `OK`. |
| Implementazione `general` | — | **Non eseguita** per limite di budget; nessuna conclusione su qualità/scope. | — |

**Nota di integrità V2.** Nei run V2 `contract_a_insert` e `multi_entry_update` il ledger del plugin ha registrato rispettivamente un `entry_get`/`cache_lookup` fallito con `E_CACHE_VIEW_STALE` e un retry riuscito dopo il refresh della vista; nessuna doppia applicazione e nessuna corruzione della cache. Tutti i validatori post-run hanno stampato `OK`.

## 3. Overhead del contesto iniziale

Il caso `simple_direct_v2` conferma l'overhead osservato in M7: **14.482 token di input non-cache** (contro ~14.176 in M7, +306 token / +2,2%), 6 token output, 27 reasoning, 0 cache read, 3,3 s, nessun tool call.

Componenti osservabili (caratteri, non token DeepSeek):

- prompt agente `OpenCode MSFS` corpo: **10.919 caratteri**; frontmatter/permessi: **2.325 caratteri** (parsing runtime, non necessariamente testo inviato al modello);
- schemi tool plugin effettivamente consentiti al profilo (11 tool su 17): **4.897 caratteri** di JSON compatto; tutti i 17 schemi: **12.191 caratteri** (limite superiore se gli schemi negati restano esposti);
- contesto progetto `AGENTS.md`: **232 caratteri**;
- prompt utente: **130 caratteri**;
- istruzioni/skill/blob runtime osservabili: skill guidance 726 + data 17 + environment 219 + temp-dir 15 = **977 caratteri**;
- totale caratteri prodotto+ambiente osservabile (senza frontmatter): ~**17.155 caratteri**.

Stima indicativa con euristiche 3,5–4 caratteri/token (non tokenizzazione ufficiale del provider):

- prompt agente ~2,7–3,1k token;
- schemi plugin consentiti ~1,2–1,4k token (tutti i 17: ~3,0–3,5k);
- progetto+utente+blob ambiente ~0,3–0,4k token;
- **quota prodotto stimata ~4,0–4,6k token** (~27–32% dei 14,5k); includendo eventuali schemi negati esposti, fino a ~5–5,7k;
- **residuo ~9,6–10,2k token** (~66–70%) attribuibile a istruzioni built-in OpenCode, schemi dei tool built-in e framing del runtime, non direttamente osservabile nel database.

Conclusione: la maggior parte dell'overhead iniziale è dell'ambiente OpenCode, non del solo prodotto, ma prompt agente + schemi plugin restano una quota materiale (~4–5k token) e giustificano una futura misura di trimming/esposizione condizionale. Non sono state introdotte ottimizzazioni speculative né modifiche architetturali durante la raccolta.

## 4. Criticità M7 verificare

| Criticità | Evidenza M9 | Stato / causa prevalente |
|---|---|---|
| Ricerca ampia terminata senza `resultRef` | `complex_research_v2`: 3 Scout, 1 solo `scout-result` (`silent`), 2 chiusi da `Session WebSocket closed`; nessun risultato finale consolidato. Anche legacy termina in timeout senza risposta. | **Ancora aperta** in forma parziale; causa mista runtime/provider (trasporto WebSocket) + modello/istruzioni (fan-out eccessivo, mancata chiusura entro budget). |
| Retry derivati da `sessionID` troncati | Non osservati nei 18 run: i follow-up legacy in `complex_research_legacy` usano `sessionID` completi e funzionano; V2 non ha prodotto retry duplicati di sessione. | **Non riprodotta** in questo campione; non dichiarabile risolta senza test/stress dedicato. |
| Deep research con Scout | V2: 3 Scout paralleli, un `result_submit` riuscito, due errori trasporto; legacy: 4 Scout + 4 follow-up, 137 tool, 75 fetch riusciti/25 errori/12 websearch error, timeout. | **Fallito end-to-end in entrambe**; causa modello/istruzioni (dispersione) e runtime trasporto; costo legacy altissimo. |
| Ingestione dump end-to-end | Legacy completa e valida; V2 esegue shaping/triage/inventory ma si ferma su errori trasporto Research, lascia residui e usa `runtime/.cache_staging` invece di `user/staging`. | **Parziale**: gap di affidabilità runtime/provider + **difetto prodotto/installer** nella mappatura degli staging path V2. |
| Overhead contesto iniziale | 14.482 token input, 0 tool; stima ~4–5k prodotto, ~9–10k ambiente OpenCode. | **Confermata**; quota ambiente dominante, quota prodotto non trascurabile; nessuna ottimizzazione applicata. |
| Adeguatezza di `general` per implementazione | Run `implementation_v2` **non eseguito** per budget 18; restano solo test M5/M7/M8 senza prova reale LLM sul progetto sintetico. | **UNVERIFIED**. |
| Visibilità subagenti | `debug agents` carica 7 agenti MSFS (1 primary + 6 subagent); le deleghe reali a Updater/Writer/Research/Scout/Planner/Triage funzionano nei run. Selettore TUI/Desktop e menzioni non esercitati. | **Parziale**: caricamento/delega verificati; UI interattiva **UNVERIFIED**. |
| Consenso strutturale | Non esercitato in run LLM M9 (nessun task strutturale tra gli 8); restano test M8 e fallback CLI TTY. | **UNVERIFIED** lato TUI/Desktop; blocco per cutover strutturale. |
| Contabilità runtime | Token/tool per sessione leggibili da SQLite; ledger plugin V2 presente; `cost=0` e `cache_write=0` su tutte le sessioni; nessuna quota provider esposta. | **Parziale**: misurazione tecnica disponibile, stima economica/budget provider non disponibile; non usare `cost=0` come consumo nullo. |

## 5. Colli di bottiglia residui e cause distinte

- **Modello/provider**: URL sbagliato nello Scout della ricerca mirata V2; lunga pianificazione e risposte prolisse in alcuni run (output/reasoning V2 più alti in cache lookup, update, multi, planning); nell'updater legacy forte loop di fetch. Non è possibile attribuire tutto al prodotto.
- **Runtime OpenCode**: errori `Session WebSocket closed` in `complex_research_v2` (2 Scout) e `dump_ingestion_v2` (1 Research + abort); timeout di pianificazione V2 a 300 s con Planner ancora in esecuzione; `cost=0`/cache_write non sufficienti per billing. Cause di trasporto non determinate dai log disponibili.
- **Istruzioni/configurazione di prodotto**: default `cache_apply_ordinary=false` su installazione standard; modifica manuale di `engine.json` richiede reinstall per aggiornare l'hash del manifest verificato da `install-health`; gli agenti V2 puntano ancora i percorsi staging a `{{REPO}}` (runtime gestito) mentre `paths.staging` è in `user/staging`, con residui nel runtime dopo fallimento; Scout non fa search quando il fetch diretto fallisce; prompt complessi e lunghi contribuiscono all'overhead.
- **Plugin/permessi**: nessun `permissionDenied`/`guardDenied` nei run V2; errori strutturati propagati correttamente; retry stale-view gestiti senza doppia scrittura. Il plugin non è risultato il collo di bottiglia.
- **Motore Python**: tutte le mutazioni completate hanno validazione `OK`, UUID/claim/status/relazioni preservati; `E_FEATURE_DISABLED` e `E_CACHE_VIEW_STALE` sono comportamenti fail-closed documentati. Nessun difetto del motore osservato.
- **Task intrinseci**: `SimConnect.cfg` richiede verifica multi-fonte e distinzione 2020/2024; la versione online e la pianificazione richiedono accesso esterno reale; il dump richiede coordinamento multi-agente. I timeout a 300 s non dimostrano impossibilità, ma segnalano che il flusso standard non è abbastanza compatto/affidabile per questi casi.

## 6. Limitazioni statistiche

- Campione **n=1 per coppia** (salvo i task V2 non accoppiati), un solo modello/variante, un solo runtime 2.6.4, un solo host Linux, fixture sintetiche; nessuna potenza statistica né intervalli di confidenza. I risultati sono indicativi di fattibilità, non stime stabili di prestazioni.
- I timeout a 300 s tagliano attività potenzialmente concludibili (in particolare planning V2 e complex legacy); non sono stati rifatti per rispettare il limite di 18 run.
- Gli errori di trasporto WebSocket e la disponibilità delle fonti online non sono controllati; una ripetizione potrebbe dare esiti diversi.
- L'ambiente legacy è stato adattato al headless Linux con normalizzazione separatori e shim dei comandi PowerShell; non è una prova del comportamento nativo Windows della baseline.
- `tokens_input`/`tokens_cache_read`/`cost` dipendono dal runtime/provider e non espongono quote residue né costo economico; i valori di output/reasoning non vanno sommati agli input.
- Nessuna verifica interattiva TUI/Desktop, nessuna verifica Windows reale, nessun test `general` LLM e nessun test di carico/concorrenza in M9.

## 7. Criteri Go/No-Go

| Asse | Evidenza M9 | Valutazione |
|---|---|---|
| Integrità knowledge cache | Tutte le mutazioni riuscite: validatore `OK`, 65 entry preesistenti preservate, UUID/claim/status/relazioni corretti; cache operativa e baseline mai toccate. | **GO** per integrità del motore e dei percorsi di mutazione testati. |
| Parità funzionale con legacy | Parità piena su cache lookup, Contract-A insert/update/multi e risposta semplice; legacy completa dump e planning dove V2 fallisce/timeout; ricerca mirata V2 `limited`; complex fallito in entrambe. | **NO-GO** per parità completa; **parziale** su lookup/aggiornamenti cache. |
| Accuratezza tecnica | Ottima su cache lookup e Contract-A (claim verbatim, status, trail, conflitti); legacy corretta su versione 1.8.2/dump/piano; V2 onesta sui limiti ma incompleta su ricerca/dump/planning. | **Parziale**: nessuna invenzione osservata; copertura end-to-end insufficiente. |
| Efficienza temporale | V2 più veloce su cache lookup, insert e multi; più lenta su update, ricerca mirata, dump e planning; due timeout/errori. | **MIXED / nessuna prova di guadagno complessivo**. |
| Consumo token | V2 riduce input non-cache e cache read su lookup e mutazioni completate (totale prompt −31,8%…−61%), ma aumenta input nel multi; fallimenti consumano comunque token; costo non disponibile. | **Segnale favorevole su contesto**, non sufficiente per costo/GO economico. |
| Affidabilità runtime | 4/17 run benchmark non pienamente riusciti (2 timeout legacy/V2, 2 incompleti V2 per trasporto, più ricerca mirata V2 `limited`); errori WebSocket, timeout e residui staging. | **NO-GO** allo stato attuale; serve stabilizzazione runtime e fix staging. |
| Esperienza di installazione | Standard install funziona e `install-health` passa; default feature flag disabilita le mutazioni senza comando guidato e l'edit di `engine.json` invalida l'hash del manifest fino a reinstall. | **Parziale**, correzioni mirate necessarie prima del cutover. |
| Compatibilità multipiattaforma | Linux headless verificato; Windows reale, TUI/Desktop e consenso interattivo `UNVERIFIED`. | **NO-GO multipiattaforma**; Linux-only condizionato. |

### Raccomandazione per piattaforma

- **Cutover locale Linux completo: NO-GO** in questo stato.
- **Pilota locale Linux ristretto: GO condizionato** a cache lookup, consultazione read-only e aggiornamenti Contract-A ordinari, con feature flag abilitati nella config isolata e dopo le correzioni minime sotto. Non includere dump ingestion, ricerca complessa, pianificazione automatica né cutover strutturale.
- **Release multipiattaforma (Windows/TUI/Desktop): NO-GO** finché non vengono eseguite su Windows reale install/update/rollback/uninstall, percorsi nativi, lock/atomicità, Unicode, caricamento plugin, e su TUI/Desktop selettore, visibilità subagenti, dialog di consenso e fallback CLI.

### Correzioni mirate proposte (non implementate in M9)

1. **Allineare staging V2:** fare sì che gli agenti/utility V2 usino `paths.staging`/`user/staging` (o un link gestito equivalente) invece di scrivere in `runtime/.cache_staging`; testare il dump shaping completo, cleanup e non-mutazione del runtime.
2. **Rendere gestibili i feature flag:** comando/flag installer o esclusione dal manifest hash per `engine.json` valido, così l'abilitazione dei flag non rompe `install-health` e non richiede reinstall; documentare il default fail-closed nel runbook di cutover.
3. **Stabilizzare il trasporto/provider e i limiti:** raccogliere log OpenCode/provider sugli errori `Session WebSocket closed`; ripetere in ambiente controllato dump e ricerca complessa; mantenere nessun retry automatico e timeout espliciti.
4. **Migliorare la localizzazione fonti nello Scout:** fallback/uso di search ufficiale o verifica URL prima del fetch singolo, mantenendo l'esito `limited` onesto.
5. **Mantenere il gate strutturale e Windows spenti** finché le procedure interattive e Windows reale non sono verificate; non dichiarare compatibilità da simulazioni.

## 8. Procedura interattiva e multipiattaforma per il Product Owner

### 8.1 Linux TUI/Desktop (sandbox isolata, pronta all'uso)

Eseguire da `architecture-v2`, senza puntare alla configurazione globale; sostituire `<opencode-cli>` con il path reale:

```sh
set -eu
SB=/tmp/opencode/m9-ui-manual
rm -rf "$SB"
mkdir -p "$SB/xdg-config/opencode" "$SB/xdg-data" "$SB/xdg-cache" "$SB/xdg-state" \
         "$SB/sdk/Documentation/public" "$SB/sdk/Samples" "$SB/project/src" "$SB/project/tests"
printf '1.7.3\n' > "$SB/sdk/version.txt"
printf '1.7.3\n' > "$SB/sdk/Documentation/public/version.txt"
printf '# synthetic project\n' > "$SB/project/AGENTS.md"
printf 'START\n' > "$SB/project/src/allowed.txt"
export XDG_CONFIG_HOME="$SB/xdg-config" XDG_DATA_HOME="$SB/xdg-data" \
       XDG_CACHE_HOME="$SB/xdg-cache" XDG_STATE_HOME="$SB/xdg-state"
# Configurazione minimale isolata con il modello selezionato; non copiare credenziali nel repo.
python3 - <<'PY'
import json, os
p = os.path.join(os.environ["XDG_CONFIG_HOME"], "opencode", "opencode.jsonc")
open(p, "w", encoding="utf-8").write(json.dumps({
    "$schema": "https://opencode.ai/config.json",
    "model": "opencode-go/deepseek-v4.1-flash"
}, indent=2) + "\n")
PY
# Solo se la sandbox non ha credenziali: importarle nel XDG temporaneo senza stamparle
# opencode-cli auth export | opencode-cli auth import --standalone
PYTHONPATH="$PWD" python3 -B -m msfs_engine install --repo "$PWD" \
  --opencode-config-dir "$XDG_CONFIG_HOME/opencode" \
  --opencode-cli <opencode-cli> --python "$(command -v python3)" \
  --sdk "$SB/sdk" --yes
PYTHONPATH="$PWD" python3 -B -m msfs_engine install-health \
  --opencode-config-dir "$XDG_CONFIG_HOME/opencode"
opencode-cli --standalone debug agents
```

Verificare nell'ordine:

1. `debug agents` elenca `OpenCode MSFS` come unico primary MSFS e i sei specialisti come subagent; `plugins/msfs-cache` compare nel log isolato senza `E_PLUGIN_*`.
2. Avviare TUI/Desktop con gli stessi XDG e workspace `$SB/project` (es. `opencode "$SB/project"` per l'entrypoint TUI/Desktop disponibile): verificare selettore agente primario, menzioni/visibilità subagenti, caricamento plugin, routing di una domanda di sola cache e assenza di MCP/agenti estranei modificati.
3. Per abilitare i test mutativi nella sandbox, aggiornare solo `$SB/xdg-config/opencode/msfs-cache/engine.json` (`cache_apply_ordinary`/`cache_apply_structural` a `true`), rilanciare lo stesso `install --yes` per aggiornare il manifest e verificare `install-health`; riavviare OpenCode.
4. Chiedere una modifica sintetica in `$SB/project` delegata a `general`; verificare che tocchi solo lo scope, esegua i test e non acceda alla cache.
5. Tentare una richiesta strutturale (es. retitle di una entry su copia): verificare che `--auto`/non interattivo non approvi, che compaia summary/digest e che solo la conferma TTY esplicita applichi una volta; se il dialog UI non è disponibile, riportare il fallback CLI TTY come `UNVERIFIED` UI.
6. Salvare solo evidenze sanificate (senza credenziali), poi rimuovere `$SB`.

### 8.2 Windows reale (quando disponibile)

Eseguire in una VM/profilo Windows usa-e-getta, senza toccare configurazioni operative né cache reale:

```powershell
$SB = Join-Path $env:TEMP 'msfs-m9-win'
Remove-Item -Recurse -Force $SB -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force "$SB\opencode","$SB\sdk\Documentation\public","$SB\sdk\Samples","$SB\project" | Out-Null
Set-Content "$SB\sdk\version.txt" "1.7.3"
Set-Content "$SB\sdk\Documentation\public\version.txt" "1.7.3"
Set-Content "$SB\project\AGENTS.md" "# synthetic project"
Set-Content "$SB\project\src\allowed.txt" "START"
python -m msfs_engine install --dry-run --opencode-config-dir "$SB\opencode" --opencode-cli "<path>\opencode-cli.exe" --sdk "$SB\sdk"
python -m msfs_engine install --yes --opencode-config-dir "$SB\opencode" --opencode-cli "<path>\opencode-cli.exe" --sdk "$SB\sdk"
python -m msfs_engine install-health --opencode-config-dir "$SB\opencode"
```

Verificare su Windows reale: percorsi nativi e Unicode/spazi, caricamento plugin e runtime Python dal runtime gestito, lock/atomicità/journal/fsync e recovery, aggiornamento e rollback del runtime con cache/stato preservati, disinstallazione selettiva, e la stessa sequenza interattiva TUI/Desktop. Riportare gli esiti come verificati solo se eseguiti realmente.

## 9. Conclusione per Product Owner e revisore esterno

M9 dimostra che il motore V2 e il plugin possono eseguire con accuratezza e integrità i percorsi di consultazione cache e aggiornamento Contract-A ordinario, con riduzioni consistenti del contesto rispetto alla baseline legacy. **Non** dimostra ancora autonomia end-to-end affidabile su ricerca complessa, ingestione dump e pianificazione, né efficienza temporale o costo complessivi, e non copre Windows/TUI/consenso strutturale interattivo. La decisione consigliata è quindi di **non eseguire il cutover completo né alcun merge su `main`**, mantenere il cutover disabilitato, applicare le correzioni mirate (staging path V2, gestione feature flag/health, trasporto/provider, localizzazione fonti) e ripetere i casi falliti in una campagna successiva autorizzata prima di un GO definitivo.
