# M9.05 — Long-running Research & Recovery Acceptance (D4–D6)

**Data:** 19 dicembre 2026  
**Stato:** accettazione condizionale eseguita con **3 invocazioni top-level su 4** (D4, D5, D6; D7 non eseguito per gating dopo il fallimento D6), stesso modello/runtime/fixture/timeout M9, installazione V2 standard con correzioni M9.01–M9.03, nessun retry automatico e nessuna estensione di budget. **Nessuna modifica alla cache operativa, nessun cutover, nessuna installazione globale, nessun commit/push/merge.** Esito complessivo: **NO-GO alla validazione interattiva Linux/M9.05** (D4/D5 superati, D6 fallito).

## 1. Condizioni, preflight e analisi efficienza preliminare

- Modello effettivo in tutte le sessioni: `opencode-go/deepseek-v4.1-flash`; OpenCode V2 2.6.4 Linux; Python 3.14.10; fixture SDK/progetto/dump sintetiche M9 ricreate identiche; cache baseline `tests/fixtures/baseline/MSFS2024_informations.json`; credenziali solo in XDG temporanea.
- Preflight di ogni top-level: installazione `standard` fresca, `install-health` **healthy**, feature flag ai default conservativi `false` (attivati solo per D6 via `config set-feature cache_apply_ordinary on` e `cache_apply_structural on`, health nuovamente `healthy`), `updater` renderizzato con `paths.staging` configurato, senza `.cache_staging` o backslash prima di `<stem>`, snapshot runtime invariato (`runtimeStagingExists=false`, 0 diff file).
- **Analisi residua M9/M9.02/M9.03:** i fallimenti precedenti mostravano fan-out e volume elevati (57 `webfetch` riusciti, 12 errori fetch e 6 errori `websearch` in M9.02; singoli Scout con 16–41 fetch; Research con ~203 s di loop lookup/evidence/glob/grep/read senza `result_submit`) oltre a `Session WebSocket closed`. Sono state applicate solo correzioni testuali mirate ed evidence-supported ai prompt di Scout, Research, Updater e orchestratore: scope circoscritto al brief/rung, riuso di evidenza registrata e dedupe di URL/query fallite, una ricerca focalizzata per fatto mancante senza rastrellare motori/mirror/repository, stop condition/budget target (~3 consultazioni Scout, ~5 Research) senza limiti globali arbitrari, persistenza progressiva di batch verificati e recupero esplicito via `requestRef` su interruzione/errore. Nessun nuovo agente, nessun layer di coordinazione, nessuna policy sequenziale automatica.
- Suite deterministica dopo le correzioni prompt e prima delle prove agentiche: **154 test Python + 11 test Node OK**. Cache operativa invariata (`55455c41…`, uguale alla baseline; validatore `OK`); Triage invariato (`eaac2d06…`).

## 2. D4 — Singolo Scout long-running (official-remote)

**Prompt:** singolo `MSFS-Source-Scout`, rung `official-remote` soltanto, `requestRef m904-d4-official-overview`, tre item (SDK Introduction, SDK Contents, Samples/Tutorials), persistenza intermedia `incomplete` dopo il primo item verificato e poi risultato finale `findings`; timeout 300 s.

| Metrica | Valore |
|---|---:|
| Modello / esito sessione root | `opencode-go/deepseek-v4.1-flash`; root `succeeded`; ritorno CLI `1` per errore post-completamento (vedi sotto) |
| Wall top-level | 180,58 s |
| Sessioni | root `ses_d704e0b36ffeO59mXmmwWcWN3h` (180,3 s), 1 Scout figlio `ses_d704dd7b3ffepht7ubyg6Jbhha` (143,5 s) |
| Token famiglia (input non-cache / cache read / output / reasoning) | 57.890 / 234.624 / 6.235 / 8.646 |
| Tool root | 1 `subagent`, 2 `result_get` (per `requestRef` e `full=true`) |
| Tool Scout | 4 `webfetch` completati (root index, Introduction, SDK Contents, Samples/Tutorials; output 1.418/9.967/11.651/17.350 caratteri), 1 `websearch` fallito una sola volta, 1 `evidence_get`, 1 `schema_summary`, 3 `result_submit` (1 rifiuto semantico `E_STATUS_MISMATCH`, poi 2 sigillati) |
| Artefatti | interim `scout_8a810b9b7c68cae55fa9f840` `outcome: incomplete` 2 finding; finale `scout_19eb9d0ad0126c532b894ad4` `outcome: findings` 6 finding |
| Recupero | `result_get(requestRef="m904-d4-official-overview")` → **count 2** (interim + finale); payload finale recuperato con `full=true` (10.622 caratteri output); nessun decoy di altre run |
| Cache/progetto/runtime | Cache invariata; progetto invariato; runtime invariato; staging vuoto; nessun errore `WebSocket`/`provider.transport`/assistantErrors |

**Contenuto:** il risultato finale copre i tre item con URL ufficiali Retail e snippet brevi; il conteggio persistito è 6 finding (il testo dello Scout dichiarava "7 total", il genitore ha verificato il payload persistito e riportato la discrepanza). Il rifiuto `result_submit` era di validazione semantica (status non backticked), non un errore di trasporto.

**Anomalia CLI residua:** dopo il testo finale e l'idle `succeeded`, il processo CLI ha emesso l'evento errore `Cancelled a request for input this run cannot answer: Web Search` ed è uscito con codice `1`. La `websearch` dello Scout era già fallita immediatamente (`Unable to search the web...`) senza retry; non è un errore `provider.transport`/WebSocket e non ha impedito completamento, persistenza o recupero. **D4 è considerato funzionalmente superato** su durata, volume contenuto, persistenza progressiva, assenza di errori di trasporto e completamento, con l'anomalia CLI documentata come residuo da indagare.

## 3. D5 — Interruzione runtime reale dopo risultato parziale

**Metodo:** harness isolato con server runtime `opencode serve` (API HTTP 2.6.4, password temporanea solo in sandbox); creazione sessione `OpenCode MSFS` via `POST /api/session`, prompt via `POST /api/session/{id}/prompt`, monitoraggio della directory artifact configurata e interruzione dello Scout attivo tramite endpoint runtime reale `POST /api/session/{childID}/interrupt` (non simulazione, non kill di processo). Timeout 180 s.

| Metrica | Valore |
|---|---:|
| Sessione root / Scout | root `ses_d70495d3dfferv8KntjvhYRLa2` (`succeeded`); Scout `ses_d70494837ffepdVEO73vJGXe7N` (`idleOutcome: interrupted`) |
| Rilevamento artefatto parziale | 14,224 s dopo l'avvio; `scout_20810a33e1433f1e92d94fb5` in `user/artifacts/results/` |
| Interruzione | 14,228 s; risposta API `{"interrupted": true}`; errore atteso Scout `Step interrupted` (`aborted`) |
| Recovery genitore | testo finale del genitore a 24,316 s; `/wait` 204; wall totale 24,58 s; root `succeeded` |
| Artefatto sopravvissuto | 1 solo file/risultato: `contract: scout-result`, `requestRef: m904-d5-partial`, `outcome: incomplete`, 1 finding verificato con snippet esatto di `Documentation/public/benchmark-fixture.md`, limitazioni esplicite (`Partial result: extended optional verification pending; assigned check incomplete.`), SHA payload `26f97e2a…` |
| Recupero nativo | `result_get(requestRef="m904-d5-partial")` → count 1; `result_get(resultId=..., full=true)`; `cache_status` senza journal/changeSet |
| Duplicati/ricostruzione | Nessun duplicato, nessun risultato finale, nessun nuovo Scout/retry; il genitore riporta esplicitamente il parziale come `incomplete`, cita il finding recuperato e dichiara mancante la verifica estesa (versioni, index, Samples); nessuna ricostruzione di testo troncato |
| Tool | root: 1 `subagent`, 2 `result_get`, 1 `cache_status`; Scout: `grep` 1, `glob` 1, `read` 1, `result_submit` 2 (1 rifiuto semantico + 1 sigillato), `schema_summary` 1; nessun accesso web/altri rung |
| Cache/progetto/runtime | Cache invariata, validatore `OK`; progetto/dump invariati; staging vuoto; runtime invariato; nessuna scrittura non autorizzata |

**Esito D5:** superato. La persistenza progressiva M9.03, l'interruzione nativa del runtime, il recupero per esatto `requestRef`, l'identificazione esplicita del parziale e l'assenza di effetto cache sono verificati end-to-end.

## 4. D6 — Ingestione dump M9 (feature flag attivi)

**Prompt:** identico al caso dump M9 con pre-approvazione utente di CP1–CP3 e cleanup richiesto; fixture dump sintetico con claim SDK verificabile (`msfs2024_benchmark_offline_cache`), nota Blender non citata e messaggio off-topic; timeout 300 s; `cache_apply_ordinary=true` e `cache_apply_structural=true`.

| Metrica | Valore |
|---|---:|
| Esito | **FAIL**: ritorno CLI `1` a 145,28 s (nessun timeout); nessun report finale end-to-end; nessuna scrittura cache |
| Sessioni | 5: root `ses_d7048accfffexYLZC3TJu4EhFq`; Updater `ses_d7048906bffev2Y2UHAEhjhFt7`; Triage `ses_d704843caffeeuZAW5dy66Fct3`; Research m1 `ses_d7047813effeVHLD1fmKDyMdYZ`; Research m2 `ses_d7047813effdv56GzIqDcVp15t` |
| Token famiglia | 127.262 input non-cache / 798.976 cache read / 12.599 output / 9.495 reasoning |
| Fase 0–2 | **Funzionanti:** `declog_chat.py` e `split_extracts.py` eseguiti con path assoluti in `user/staging/extracts/` (nessun backslash letterale), Triage read-only completato sull'extract, inventario scritto in `user/staging/inventory/dump_inventory.json`, cache lookup del claim SDK vuoto, permessi shell generale correttamente negati |
| Research m1 (`req_dump_m1`) | Completato: `cache_lookup`/`grep`/`read`/`evidence_register`/`evidence_mark`/`validate_payload`/`result_submit`; artifact sigillato `res_dd1a9b0584cf02c9e4e107e1`, 1 finding verificato con snippet esatto, limiti espliciti |
| Research m2 (`req_dump_m2`) | Fallito: 1 `websearch` fallita, 1 `webfetch` fallita su URL Blender ipotizzato, `cache_lookup` ampi (8.779/8.783 caratteri), `validate_payload` multipli (incluso payload di prova `"test"`); alle 19:13:49,973 `validate_payload` chiude con **`provider.transport: Session WebSocket closed`**; nessun idle/outcome per m2 |
| Errore/abort pipeline | Alle 19:13:50,981 evento root **`Cancelled a request for input this run cannot answer: Web Search`**; Updater termina con `Step interrupted` (`aborted`) senza recuperare m1 né coordinare Writer; root emette solo due testi "in progress"/"waiting" senza esito finale |
| Effetti | Cache invariata (0 added/changed/removed), validatore `OK`; runtime invariato, nessuna `runtime/.cache_staging`; progetto e dump raw invariati; **3 transienti lasciati in `user/staging`**: `extracts/cord_extract_01.md`, `extracts/dump_declog.txt`, `inventory/dump_inventory.json`; nessun Writer/apply |

**Esito D6:** fallito in modo significativo. Le correzioni M9.03 (staging configurato, path POSIX, persistenza `requestRef`, Triage invariato) funzionano nella fase iniziale e m1 produce un artefatto valido; tuttavia il workflow complesso dump continua a incontrare `Session WebSocket closed` in un Research parallelo e l'interruzione/errore del figlio termina prematuramente la run CLI prima che Updater/root recuperino il risultato persistito, completino il report e puliscano lo staging. Il risultato m1 resta recuperabile nell'artifact store, ma non è stato recuperato dalla pipeline in questa run.

## 5. Gating, Go/No-Go e raccomandazione

- **D4:** superato funzionalmente (singolo Scout long-running, 143,5 s Scout, volume ridotto e persistenza progressiva; nessun errore di trasporto), con anomalia CLI rc=1 post-completamento su input `Web Search` da monitorare.
- **D5:** superato (interruzione runtime reale via API, parziale persistito e recuperato, nessun duplicato/ricostruzione/cache write).
- **D6:** fallito (trasporto `Session WebSocket closed` + abort CLI/Updater, nessuna apply/cleanup/report).
- **D7:** **non eseguito** per gating esplicito (richiede D4–D6 soddisfacenti); 3 invocazioni top-level su 4 utilizzate, nessun retry e nessuna estensione di budget.

**Raccomandazione: NO-GO alla validazione interattiva Linux/M9.05 e al cutover completo/multipiattaforma.** D4/D5 dimostrano che un singolo Scout più lungo e l'interruzione/recupero runtime possono funzionare; D6 dimostra che il percorso reale dump/complesso con Research paralleli non è ancora affidabile: il trasporto può chiudere una sessione figlia e la run non esegue il recupero del risultato parziale già persistito né il cleanup, lasciando la cache invariata e transienti in staging. Prima di un nuovo ciclo autorizzato (nuovo budget, non concesso qui) servono: diagnosi/correzione di `Session WebSocket closed`, gestione non interattiva della richiesta di input `Web Search` (che anche in D4 produce rc=1), e garanzia che root/Updater, su errore/interruzione di un figlio, recuperino i `requestRef` persistiti, riportino l'esito parziale e completino o abbandonino in modo controllato staging/cleanup. Windows reale e TUI/Desktop restano UNVERIFIED.

## 6. Igiene e verifiche finali

- Tutti i report M9.x precedenti preservati; questo report è aggiuntivo e `docs/ROADMAP.md` è aggiornato con lo stato M9.05.
- Cache operativa non modificata (`55455c41…` = baseline; validatore `OK`); Triage invariato (`eaac2d06…`).
- Nessuna modifica a codice/plugin/cache in M9.05: solo precisazioni testuali ai prompt di Scout/Research/Updater/orchestratore già testate con la suite deterministica; sandbox credenziali e probe temporanei rimossi a fine campagna.
- Modifiche non committate; nessun push/merge.
