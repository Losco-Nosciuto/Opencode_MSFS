# M9.04 — Isolated Scout Transport Diagnostics (D1–D3)

**Data:** 19 dicembre 2026  
**Stato:** diagnostica isolata eseguita con **4 invocazioni top-level** (D1, D2, D3 sequenziale, D3 parallelo; budget massimo rispettato), stesso modello/runtime/fixture M9, installazione V2 standard con correzioni M9.03, nessun retry automatico. **Nessuna ripetizione del benchmark complesso/dump**, nessuna modifica alla cache operativa, nessun cutover, nessuna installazione globale, nessun commit/push/merge.

## 1. Condizioni e preflight

- Modello effettivo in tutte le sessioni: `opencode-go/deepseek-v4.1-flash`; OpenCode V2 2.6.4 Linux; Python 3.14.10; SDK sintetico M9; configurazione XDG isolata per ogni top-level run; credenziali importate solo in XDG temporanea.
- Installazione `standard` fresca con correzioni M9.01–M9.03: `install-health` **healthy** su tutti i run; feature flag ai default conservativi `false`; `updater` con `paths.staging` configurato, senza `.cache_staging` o backslash prima di `<stem>`; snapshot runtime invariato (`runtimeStagingExists=false`, 0 diff file) in tutti i run; cache invariata.
- Timeout top-level: D1 **180 s**, D2 **300 s**, D3 sequenziale **300 s**, D3 parallelo **300 s**; nessun timeout raggiunto. Trigger di delega: `OpenCode MSFS` → `MSFS-Source-Scout` (solo Scout; nessun altro subagente in tutte le sessioni). Richieste `requestRef` univoche per task/run.
- D1 include probe pre-registrati nella sandbox per verificare il tool nativo `result_get`: long probe (`res_d73f57954b95cdfdf5dcc55d`, claim 9.707 caratteri/snippet 3.192), partial probe (`scout_f58f4891a269ee32daf44953`, `outcome: incomplete`), decoy di altro task/run (`scout_46b862c9a2feb75efefe0d2a`, requestRef `m904-d1-local-sdk-OTHER-RUN`).

## 2. D1 — Singolo Scout, fonte SDK locale

**Delega:** un solo `MSFS-Source-Scout` (`ses_d705b0d7cffePtqTQQFXtqh5IE`, figlia di `ses_d705b2b68ffeRWpcQscdEfBVD2`), rung `sdk-docs-samples`, ricerca del default `msfs2024_benchmark_offline_cache` in `Documentation/public/benchmark-fixture.md`. Nessun fan-out.

| Metrica | Valore |
|---|---:|
| Wall top-level | 48,28 s |
| Sessione Scout (offset/start/end) | 7,65 s → 29,67 s (22,02 s) |
| Token famiglia (input non-cache / cache read / output / reasoning) | 39.668 / 150.784 / 2.748 / 1.755 |
| Tool call | top-level 6 `result_get` compreso (1 `subagent` + 5 `result_get`), Scout 6 (grep 1, read 1, schema 1, validate 2, result_submit 1); **0 errori** |
| `resultRef` | `scout_848217611849133fab0e7629` (propagato nel testo finale) |
| `requestRef` | `m904-d1-local-sdk` → una sola corrispondenza, outcome `findings` |
| Trasporto/fetch | Nessun errore; nessun `WebSocket`, nessun timeout/cancel |

**Verifiche native:** `result_get(requestRef="m904-d1-local-sdk")` → count 1 e stesso `resultRef`; `result_get(resultId=..., full=true)` → finding con file citato e claim; probe long recuperato nativamente con `result_get full=true` (output 13.613 caratteri) contenente esattamente `M904-LONG-END` e `M904-SNIPPET-END`, riportati nel testo finale; probe partial restituisce `outcome: incomplete`, 1 finding e limitazione esplicita; il decoy non compare in alcun lookup del task (count 1 sul solo risultato corretto).

**Esito D1:** completato correttamente. **D2 autorizzato.**

## 3. D2 — Singolo Scout, fonte remota ufficiale

**Delega:** un solo `MSFS-Source-Scout` (`ses_d705a2139ffe3orjMkpsqsCWZ2`, figlia di `ses_d705a4205ffezNvo4FrL6HYoz8`), rung `official-remote`, un singolo `webfetch` della pagina ufficiale `simconnect-cfg-definition/` (nessun `version_gate`, websearch, URL alternativo o retry).

| Metrica | Valore |
|---|---:|
| Wall top-level | 52,19 s |
| Sessione Scout (offset/start/end) | 8,39 s → 42,48 s (34,09 s) |
| Token famiglia | 34.909 / 114.944 / 2.586 / 2.413 |
| Tool call | top-level 3 (1 `subagent`, 2 `result_get`); Scout 4 (1 `webfetch` completato, 1 schema, 2 `result_submit` di cui il primo rifiutato per `E_STATUS_MISMATCH` nel draft e il secondo accettato) |
| `resultRef` / `requestRef` | `scout_5cac86abaa92e0c8403ddf3c` / `m904-d2-official-remote` (count 1) |
| Fetch vs trasporto | **Fetch riuscito** (8.264 caratteri restituiti); **nessun errore fetch e nessun errore di trasporto** |
| Contenuto | heading “SimConnect CFG Definition”; collocazione `SimConnect.cfg` nella stessa cartella del client/library |

**Nota:** il rifiuto `result_submit` era di validazione semantica (status non backticked), corretto dal modello nello stesso turno; non è un errore di trasporto/runtime. `result_get(requestRef)` e `result_get(resultId, full=true)` confermano il risultato.

**Esito D2:** completato correttamente. **D3 autorizzato.**

## 4. D3 — Due Scout indipendenti: sequenziale vs parallelo

Stessi due task di D1/D2 (locale `sdk-docs-samples` e official-remote con un solo fetch), eseguiti con due top-level run isolati e `requestRef` univoci.

### 4.1 D3 sequenziale

| Metrica | Valore |
|---|---:|
| Wall top-level | 55,40 s |
| Sessioni figlie | 2 Scout: locale `ses_d7059469fffejcoKFSbowA2wLD` (4,11 s → 20,80 s; 16,69 s), remoto `ses_d7058fee2ffexutO77AdDG231F` (22,48 s → 50,81 s; 28,33 s) |
| Overlap effettivo tra figlie | **0 ms**; il secondo `subagent` parte dopo la fine della prima sessione |
| Token famiglia | 53.596 / 192.896 / 3.675 / 2.062 |
| Tool call / errori | 2 `subagent`, 2 `result_get`, local 8 tool (2 `result_submit` di cui 1 rifiutato per status); remote 4 tool (1 fetch ok, 2 `result_submit` di cui 1 rifiutato per status); **0 errori di trasporto** |
| Risultati | local `scout_500e65a2d197a94ebeed688c` (`m904-d3-seq-local`), remote `scout_20efa5ffc72cd75ad2bca8e9` (`m904-d3-seq-remote`); entrambi lookup count 1 e `resultRef` propagati |

### 4.2 D3 parallelo

| Metrica | Valore |
|---|---:|
| Wall top-level | 56,16 s |
| Sessioni figlie | 2 Scout: locale `ses_d70583908ffeg7HIQE5tjQ2rXt` (8,87 s → 47,14 s; 38,27 s), remoto `ses_d70583905ffe99Dm0KaM9yWKcU` (8,88 s → 33,28 s; 24,40 s) |
| Overlap effettivo tra figlie | **24.401 ms** (avvio a 17 ms di distanza; concorrenza reale verificata) |
| Token famiglia | 50.054 / 243.968 / 5.209 / 2.934 |
| Tool call / errori | 2 `subagent`, 2 `result_get`, local 9 tool (glob/grep/read/schema/validate 2/result_submit 1), remote 5 tool (webfetch 1/validate 2/result_submit 1); **0 errori di trasporto/fetch** |
| Risultati | local `scout_5e3bdc9a59723b92210406eb` (`m904-d3-par-local`), remote `scout_944c94bea54dfcc5dbbe9158` (`m904-d3-par-remote`); entrambi lookup count 1 e `resultRef` propagati |

**Confronto breve:** D3 parallelo ha effettivamente sovrapposto le due sessioni per ~24,4 s e non ha prodotto errori di trasporto; il wall totale è risultato simile (+0,76 s vs sequenziale) e il consumo token maggiore (50.054 vs 53.596 input non-cache; 243.968 vs 192.896 cache read; 5.209 vs 3.675 output; 2.934 vs 2.062 reasoning). Le due sessioni parallele hanno avuto durate individuali diverse (locale 38,27 s vs 16,69 s) e il campione n=1 per configurazione non consente conclusioni prestazionali. **Task brevi riusciti non dimostrano l'assenza del problema osservato nelle ricerche lunghe.**

## 5. Correlazione sessioni/requestRef, riuso e persistenza

| Run | Sessione Scout | `requestRef` | `resultRef` | Sessione genitore |
|---|---|---|---|---|
| D1 | `ses_d705b0d7cffePtqTQQFXtqh5IE` | `m904-d1-local-sdk` | `scout_848217611849133fab0e7629` | `ses_d705b2b68ffeRWpcQscdEfBVD2` |
| D2 | `ses_d705a2139ffe3orjMkpsqsCWZ2` | `m904-d2-official-remote` | `scout_5cac86abaa92e0c8403ddf3c` | `ses_d705a4205ffezNvo4FrL6HYoz8` |
| D3 seq | `ses_d7059469...` / `ses_d7058fee...` | `m904-d3-seq-local` / `m904-d3-seq-remote` | `scout_500e65a2...` / `scout_20efa5ff...` | `ses_d705956b4ffebPDHY2CCvImMBR` |
| D3 par | `ses_d70583908...` / `ses_d70583905...` | `m904-d3-par-local` / `m904-d3-par-remote` | `scout_5e3bdc9a...` / `scout_944c94be...` | `ses_d70585badffeF4jVzOIlZdYuKZ` |

- Ogni `result_submit` del figlio è correlato alla propria sessione; ogni lookup del genitore per l'esatto `requestRef` ha restituito **count 1** con il solo `resultRef` di quel task. Nessun risultato è stato riusato tra D1, D2, D3 sequenziale e D3 parallelo (run isolati, `resultRef` tutti distinti).
- Il decoy `m904-d1-local-sdk-OTHER-RUN` è rimasto separato: il lookup per `m904-d1-local-sdk` non lo include e non è stato usato nelle risposte/tool output.
- **Risultati parziali recuperabili:** il probe `m904-d1-probe-partial` (`outcome: incomplete`, 1 finding, limitazioni esplicite) è stato recuperato tramite il tool nativo `result_get` per `requestRef`; nessun disallineamento. I quattro run D1–D3 non hanno avuto interruzioni reali degli Scout, quindi la scrittura progressiva **live** durante un'interruzione resta non esercitata.
- **Contenuti lunghi via tool nativo:** il probe long è stato recuperato nel runtime reale tramite `result_get` con `full=true` (output 13.613 caratteri, nessun marker mancante); è una verifica distinta dal test CLI di M9.03.
- Log diagnostici: raccolte solo righe filtrate e sanificate, senza header/credenziali; nessuna occorrenza `WebSocket`/`transport`/errore nei log D1–D3. Sandbox con credenziali rimossa a fine diagnostica.

## 6. Cause dimostrate, ipotesi residue e intervento successivo

**Dimostrato:**
- Un singolo Scout locale o official-remote completa, registra `result_submit`, propaga `resultRef` e viene recuperato via `result_get(requestRef)` in ~48–52 s, senza errori di trasporto né fetch.
- Due Scout brevi in sequenza e in parallelo (overlap reale 24,4 s) completano entrambi senza errori; un fetch ufficiale riuscito non genera falsi errori di trasporto.
- Correlazione sessionID↔requestRef, assenza di riuso cross-run, lookup parziali e recupero nativo di contenuti >2.000 caratteri funzionano.
- I fallimenti `E_STATUS_MISMATCH` di `result_submit` in D2/D3-seq sono errori di validazione del draft, corretti senza impatto sul trasporto.

**Ipotesi residue (non dimostrate):**
- I `Session WebSocket closed` di M9.02 sono comparsi in sessioni Scout molto più lunghe e pesanti (3 Scout paralleli ~147 s, 50–65k input non-cache per figlio, 11–41 chiamate fetch/tool per figlio, output composti) e in M9 con 2/3 Scout chiusi; D1–D3 brevi non riproducono il fenomeno. Restano possibili cause runtime/trasporto, durata/lifecycle della connessione, volume/rate di tool call, fan-out a 3 o instabilità provider; **causa radice non determinata e non attribuita automaticamente al provider**.
- La scrittura progressiva live non è stata esercitata perché non ci sono state interruzioni in D1–D3.

**Raccomandazione per l'intervento successivo (senza modifiche architetturali ora):**
1. Non modificare la politica di delega né introdurre un obbligo sequenziale: D1–D3 mostrano che brevi task locali/remoti e 2 Scout paralleli funzionano.
2. Eseguire, solo dopo autorizzazione, una prova diagnostica mirata su un singolo Scout con lavoro controllato più lungo/più numeroso (senza ripetere SimConnect/dump), con logging di trasporto a livello debug/close-code e senza retry automatici, per separare durata/volume da concorrenza e provider.
3. Mantenere la persistenza progressiva M9.03 e verificarla in un'interruzione controllata; mantenere i limiti di budget/fetch già previsti.
4. **Go/No-Go invariato:** NO-GO cutover completo Linux e multipiattaforma; GO condizionato a pilota locale ristretto (cache lookup, `version_gate`, Contract-A ordinari, pianificazione diretta); ricerca complessa/Scout e dump ingestion restano esclusi dal cutover fintantoché il limite dei task lunghi non è compreso e verificato.
