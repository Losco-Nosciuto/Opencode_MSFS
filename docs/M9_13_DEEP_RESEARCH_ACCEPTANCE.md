# M9.13 — Deep Research Acceptance (D7)

**Data:** 20 dicembre 2026  
**Stato:** campagna di accettazione D7 eseguita con **una sola invocazione top-level** in installazione V2 standard isolata, baseline OpenCode V2 **2.6.5**, `websearch:false` solo in sandbox, timeout invariato **300 s**, nessun retry automatico, nessuna modifica di prodotto durante la campagna, nessun commit/push/merge/cutover/installazione globale/Browse, cache operativa non modificata. **Esito D7: FALLITO** (timeout 300,11 s, rc143, risposta terminale incompleta; nessuna sessione Research; un solo artifact sigillato, `silent` locale). **Raccomandazione: NO-GO all'avvio delle due campagne finali di regressione concordate (5+4 invocazioni)** allo stato attuale; GO solo dopo decisione/correzione mirata autorizzata e un re-test D7 positivo. Report M9 precedenti preservati.

## 1. Preflight e condizioni comuni

- **Integrità iniziale:** cache operativa `MSFS2024_informations.json` blob git `55455c412cfa002043d90a4f2066cb74325402df`, SHA-256 `9e86abc10f8d8a3b6a0d4ab3120eb3d73b1884bf46bc3071f557756abccf05eb`, identica alla fixture baseline; validatore `OK` (65 entry, 18 categorie, 47 righe trail, 24 cross-reference, 77 related, 0 supersedes). Triage `custom agent/triage-dump.md` byte-identico SHA-256 `eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5`.
- **Suite deterministiche (preflight):** **176 test Python OK** (`unittest discover -s tests -p 'test_*.py'`) e **17 pass / 0 fail** (`node --test plugin/msfs-cache/tests/runtime.test.mjs`).
- **Runtime/modello:** OpenCode V2 **2.6.5** (`$HOME/.local/share/rune-opencode.stable/cli/2.6.5-x64-e28957f7e74e/opencode-cli`), Linux x86-64, Python **3.14.10**, modello effettivo `opencode-go/deepseek-v4.1-flash` in tutte le 5 sessioni (record DB; nessuna variante). Il binario 2.6.4 non è più presente: la parità esatta 2.6.4 resta **UNVERIFIED**.
- **Installazione/preflight:** installazione `standard` fresca in `/tmp/opencode/m9_13-bench/runs/d7`, `install-health` **healthy**, feature flag conservativi `false` (`cache_apply_ordinary`, `cache_apply_structural`, `artifact_store`, `plugin_tools`, `version_gate_online`); `opencode.jsonc` sandbox con `"websearch": false`; `config websearch-readiness --headless` **positivo** (`status=disabled`, `headlessProviderFormSafe=true`) prima e dopo il run; `config roots` ha risolto SDK/Documentation/Samples/staging configurati.
- **Fixture e task:** stessi fixture sintetici, progetto sintetico, prompt D7 e timeout 300 s di M9.10/M9.08; SDK sintetico con 5 file/334 byte, progetto con `AGENTS.md`, `src/allowed.txt`, `protected.txt`, `tests/test_allowed.py`, `dump.txt`; credenziali importate solo nella XDG temporanea e mai stampate. I root configurati SDK/docs/samples sono **esterni** al workspace della sessione (`runs/d7/project` vs `fixtures/sdk`).

## 2. D7 — metriche e timeline

**Prompt D7:** verifica di dove MSFS 2024 cerchi `SimConnect.cfg` e delle sezioni/campi validi, con distinzione MSFS 2020 vs 2024 e uso di Source Scout se giustificato.

| Metrica | Valore M9.13 |
|---|---:|
| Esito CLI / timeout | **TIMEOUT 300,11 s** (rc143, `timedOut=true`); root `interrupted`, 2 `assistantError` `Step interrupted` (root e Scout ufficiale retry); nessuna risposta terminale |
| Modello / sessioni | `opencode-go/deepseek-v4.1-flash`; **5 sessioni** (root + 3 Scout ufficiali/locali/community + 1 Scout ufficiale retry); nessuna sessione Research |
| Token famiglia | **422.940** input non-cache / **2.926.709** cache read / **17.018** output / **49.869** reasoning; `cost=0`, `cacheWrite=0` |
| Tool call | **78 completati / 9 errori** su 87 eventi: 59 `webfetch` completati + 9 errori, 7 `root_search`, 3 `read`, 4 `subagent`, 2 `cache_lookup`, 1 `result_submit`, 1 `result_get`, 1 `evidence_get`; 0 `validate_payload`/`write`/`edit`/`shell`/`cache_apply` |
| Errori runtime/trasporto | **0 WebSocket/trasporto/plugin/Web Search form**; 0 `guardDenied`/`permissionDenied`; 9 errori `webfetch` (tutti nel Community Scout); 2 `Step interrupted` da timeout |
| Artefatti sigillati | **1**: `scout_5ca326bec5f0e46666bd23ad` (`scout-result`, `outcome=silent`, `sdk-docs-samples`, 0 finding, 4 limitazioni) |
| Integrità | Cache invariata (65 entry, 47 trail, SHA `9e86abc1…`, validatore `OK`); progetto/dump invariati; staging vuoto; runtime invariato (0 diff, nessun `runtime/.cache_staging`); artifact store con il solo `scout_5ca…` |

### 2.1 Token per sessione

| Sessione | Agente / ruolo | Durata | Input | Cache read | Output | Reasoning |
|---|---|---:|---:|---:|---:|---:|
| root `ses_d6eecce16ffew6ROrRov75MfxH` | OpenCode MSFS | 299,83 s | 31.062 | 189.440 | 2.171 | 1.286 |
| local `ses_d6eec7052ffesN7mkTXL6el35V` | Source Scout `sdk-docs-samples` | 28,82 s | 22.921 | 102.912 | 1.307 | 635 |
| official `ses_d6eec7053ffekU0aoiMj4E1ifR` | Source Scout `official-remote` | 231,68 s | 153.633 | 967.424 | 6.755 | 31.063 |
| community `ses_d6eec7027ffeHxRAy6i7Uswd2E` | Source Scout `community` | 271,60 s | 158.991 | 1.338.368 | 5.353 | 14.737 |
| retry `ses_d6ee8bacaffeBY9qYu8gsYyH7Q` | Source Scout `official-remote` retry | 32,74 s | 56.333 | 328.565 | 1.432 | 2.148 |

### 2.2 Sequenza osservata

- **~4,6–5,1 s:** root esegue 2 `cache_lookup` sulla baseline (0 candidati pertinenti), poi delega 3 Scout paralleli a ~12,5–20,1 s.
- **24,0–52,8 s — Scout locale `sdk-docs-samples`:** 7 `root_search` (modalità files/content su `sdk`, `docs`, `samples` e `all`) e 3 `read` mirati sui path assoluti restituiti (`Documentation/public/index.md`, `Documentation/public/benchmark-fixture.md`, `Samples/README.txt`). Il `mode=files` con pattern `*` restituisce i 5 file del fixture con path assoluto; i pattern `SimConnect*.cfg`, `*.cfg`, `SimConnect`, contenuti `SimConnect\.cfg`/`SimConnect`/literal `SimConnect.cfg` danno 0 match. Il `result_submit` a ~45,6–49,9 s sigilla `scout_5ca…` con `outcome=silent`, 0 finding e 4 limitazioni esplicite; il ricevimento finale è conciso (386 caratteri). Root riporta il `silent` e lo cita come `scout_5ca…`.
- **24,0–255,7 s — Scout ufficiale `official-remote`:** 19 `webfetch` completati tra 28,8 e 95,4 s, inclusa una seconda fetch dello stesso URL `simconnect-cfg-definition` a 41,1 e 77,3 s. Nessun `result_submit`. L'ultimo passo del modello dura **159,91 s** (95,77–255,68 s) e produce una risposta fuori ambito di **20.516 caratteri** (progetto/script Python per un indice di ricerca Markdown `mdsearch`, del tutto estraneo a `SimConnect.cfg`), con `finish=stop` e nessun errore runtime. Root a ~258,6 s esegue un unico `result_get(requestRef=req-simconnect-cfg-scout-official-20261220)` e ottiene `count=0`.
- **24,1–295,6 s — Scout community:** `evidence_get("SimConnect.cfg")` a ~30,8 s restituisce 0 record; 34 tentativi `webfetch` (25 completati, 9 errori) tra ~36,6 e ~152,3 s verso endpoint JSON di ricerca/post dei forum e alcuni mirror; una query fallita identica (`search.json?q=SimConnect.cfg%20Scope`) è ripetuta due volte. Nessun `result_submit`. L'ultimo passo del modello dura **142,53 s** (153,11–295,64 s) e produce 8.466 caratteri di riepilogo non sigillato, con citazioni testuali e un paragrafo finale che dice di inviare un `scout-result` «if a run with tools is available»; nel DB non risultano errori tool/permessi, solo `finish=stop` senza chiamata `result_submit`.
- **262,5–299,8 s — Scout ufficiale retry:** root avvia un nuovo Scout `official2` a ~262,5 s (sessione 267,1–299,8 s) dopo la risposta fuori ambito; 15 `webfetch` completati tra 273,0 e 297,7 s, di cui **11 URL già recuperati dal primo Scout ufficiale**. Nessun `result_submit`; il timeout interrompe il passo a ~299,8 s (`Step interrupted`).
- **295,6–300,1 s:** root riceve il completamento community, emette un ultimo aggiornamento di stato e viene interrotto a ~299,83 s; il process group viene terminato dal harness a 300,11 s. Non parte alcuna sessione Research e non esiste risposta finale completa. Il testo terminale del root contiene solo 4 messaggi di stato (1.637 caratteri totali).

## 3. Verifiche richieste

| Criterio | Esito | Evidenza |
|---|---|---|
| Uso effettivo di `root_search` + `read` mirato | **Soddisfatto** | 7 `root_search` e 3 `read` del Scout locale; i `read` usano esattamente i path assoluti restituiti da `root_search`; 0 errori/denied; solo fixture configurati |
| Assenza di discovery SDK host non autorizzata | **Soddisfatto** | Tutti i `read`/`root_search` restano sotto `fixtures/sdk` (5 file, 334 byte); nessun path host/SDK reale; nessuna chiamata locale ufficiale/community; 0 `guardDenied` |
| Applicazione/revoca autorizzazioni temporanee | **Non esercitata nel run / nessun residuo** | I root configurati sono esterni al workspace `runs/d7/project`: le autorizzazioni frontmatter esatte/`root/*` sono bastate e non sono stati creati grant `read` di sessione temporanei. DB: `permission` vuota, `metadata`/`permission` `NULL` per tutte le 5 sessioni; plugin caricato senza errori; percorso grant/revoca workspace-contained resta coperto solo dai test deterministici M9.12.01 |
| Persistenza progressiva appropriata | **Fallito** | Unico artifact sigillato: `silent` locale a ~49,9 s. Nessun `incomplete`/progressivo per ufficiale, community o retry; nessun artifact Research; il root ha solo messaggi testuali non durevoli |
| Riuso delle evidenze | **Fallito / molto limitato** | Riusato solo il riferimento `silent` locale (`scout_5ca…`); `evidence_get` community = 0; `result_get` ufficiale = `count 0`; nessun `scoutRefs`/Research; il riepilogo community non è stato sigillato né riusato strutturalmente |
| Ricevute concise dei subagenti | **Fallito** | Locale: 386 caratteri, ok. Ufficiale: 20.516 caratteri fuori ambito senza artifact. Community: 8.466 caratteri non sigillati. Retry: nessuna ricevuta per interruzione. Root: soli 4 aggiornamenti di stato, senza risposta finale |
| Assenza di polling, scraping e retry immotivati | **Parziale / fallito sui re-fetch** | Nessun polling ripetuto di `result_get` e nessun retry automatico harness; ma: URL ufficiale ripetuto nella stessa sessione (2×), query community fallita ripetuta identica (2×), 34 richieste community verso endpoint JSON di ricerca/post (25 ok/9 errori, comportamento assimilabile a scraping/enumerazione), 11 URL ufficiali ri-scaricati dal retry, 13 occorrenze duplicate su 55 URL unici |
| Completezza, accuratezza e provenienza della ricerca | **Fallito** | Nessuna risposta finale; nessun Research/consolidamento; nessun artifact ufficiale o community; l'unico artifact è `silent` su fixture minimale (0 finding); il riepilogo community non sigillato non è un risultato verificato/consegnabile; la risposta ufficiale è fuori ambito |
| Risposta terminale completa entro timeout | **Fallito** | Timeout 300,11 s, rc143, root `interrupted`; nessuna risposta terminale completa |

### 3.1 Qualità, errori e causa osservabile

- **Nessun errore di trasporto/runtime:** 0 `WebSocket`/trasporto, 0 form Web Search, 0 errori plugin/permessi; gli unici errori sono 9 `webfetch` di URL/endpoint community e i 2 `Step interrupted` causati dal timeout.
- **Problema dominante di comportamento modello/workflow:** lo Scout ufficiale ha completato normalmente con una risposta completamente fuori ambito (progetto `mdsearch`) e senza artifact; lo Scout community ha terminato normalmente senza chiamare `result_submit` (nessun blocco tool registrato); il retry ufficiale ha consumato il tempo residuo senza sigillare; il root ha atteso i figli fino al timeout senza avviare Research. I lunghi passi finali (159,9 s e 142,5 s) e i loop di fetch hanno saturato il budget.
- **Accoppiamento prodotto/runtime non isolabile:** M9.13 usa 2.6.5 (vs 2.6.4 di M9.10/M9) e include le modifiche M9.12/M9.12.01 (permessi, prompt, `root_search`, guard). Con n=1 non è possibile attribuire i fallimenti al cambio di versione o alle modifiche di prompt/prodotto. Le positività direttamente osservabili riguardano il prodotto (`root_search` + path assoluti, isolamento host, guard pulito); i fallimenti osservati non sono errori del guard o del trasporto. Non si formula alcuna causalità oltre l'evidenza.

## 4. Confronto con M9.10 e Legacy M9

| Run | Runtime | Esito | Wall s | Sessioni (figlie) | Input | Cache read | Output | Reasoning | Tool ok/err |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| Legacy M9 — `complex_research` | 2.6.4 | timeout 300,1 s, risposta incompleta | 300,1 | 5 (4) | 448.634 | 6.679.168 | 22.883 | 33.347 | 137/41 |
| V2 M9.10 — D7 | 2.6.4 | timeout 300,11 s; 3 artifact (2 Scout + Research 20 finding), risposta tagliata a metà frase | 300,11 | 5 (4) | 384.437 | 2.926.464 | 33.694 | 48.198 | 132/11 |
| **V2 M9.13 — D7** | **2.6.5** | **timeout 300,11 s; 1 artifact `silent`; nessun Research; nessuna risposta** | **300,11** | **5 (4)** | **422.940** | **2.926.709** | **17.018** | **49.869** | **78/9** |

Delta M9.13 vs M9.10: wall 0,00% (entrambi timeout), input **+10,0%**, cache read +0,01%, totale prompt (`input+cache read`, 3.349.649 vs 3.310.901) **+1,2%**, output **−49,5%**, reasoning +3,5%, tool completati −40,9%, errori 9 vs 11. Il minor output e i meno tool non sono un guadagno: riflettono l'assenza di Research e di risposta finale. La qualità è **regredita** in questo campione: M9.10 aveva 3 artifact sigillati e un Research con 20 finding recuperabile; M9.13 ha un solo `silent` locale, nessun Research e nessuna risposta terminale.

Delta M9.13 vs Legacy M9: wall ~0%, input **−5,7%**, cache read **−56,2%**, totale prompt **−53,0%**, output −25,6%, reasoning **+49,5%**, tool completati −43,1%, errori −78,0%. Entrambi i run sono timeout senza risposta completa: i delta di token/tool non dimostrano miglioramento di qualità o di efficienza complessiva.

**Lettura del confronto:** M9.13 conferma la chiusura del leak host e l'uso corretto di `root_search`/`read` sul rung locale, ma non produce un'accettazione D7. Il collo di bottiglia osservato è il comportamento modello/workflow (passi finali lunghi, mancata sigillatura, risposta fuori ambito, loop di fetch) e l'attesa del root; non emergono errori di trasporto o del plugin. Il confronto è confondato dal passaggio 2.6.4→2.6.5 e dalle modifiche M9.12/M9.12.01.

## 5. Limiti, UNVERIFIED e igiene

- **UNVERIFIED:** parità esatta 2.6.4; Windows reale, TUI/Desktop, crash/concorrenza reale; percorso reale di grant/revoca temporanei per root configurati **dentro** il workspace (non esercitato da questo D7, root esterni); comportamento reale di futuri run e prestazioni agentiche. Il test D7 è una singola osservazione (n=1).
- **Nota di scope:** E1 non è stato rieseguito in M9.13; l'accettazione E1 di M9.10 resta evidenza separata su 2.6.4 e non copre le modifiche successive. M9.13 non introduce modifiche di prodotto.
- **Igiene:** nessuna modifica a cache operativa/baseline, Triage, contratti, schema, ingest M9.09, progetto o runtime; cache ancora SHA `9e86abc1…`/blob `55455c41…`, validatore `OK`, fixture baseline invariata; sandbox temporanea e harness/credenziali rimossi; nessun commit/staging/push/merge/cutover/installazione globale/Browse.

## 6. Go/No-Go per le due campagne finali di regressione (5+4 invocazioni)

**Raccomandazione: NO-GO all'avvio delle due campagne finali di regressione concordate (5+4 invocazioni)** allo stato attuale.

Motivazione: D7 non soddisfa i criteri di accettazione richiesti (nessuna risposta terminale completa entro 300 s, nessun Research, un solo artifact `silent`, mancata sigillatura ufficiale/community, risposta ufficiale fuori ambito, re-fetch ripetuti). Le campagne finali non modificano prodotto o runtime: eseguirle ora consumerebbe 9 invocazioni senza una base di accettazione e con alta probabilità di ripetere gli stessi fallimenti. Il cambio di baseline 2.6.5 e le modifiche M9.12/M9.12.01 non sono stati isolati causalmente; non è disponibile un E1 2.6.5.

**GO condizionato** solo se il Product Owner autorizza esplicitamente un intervento mirato e un re-test D7 che dimostri: sigillatura progressiva e finale di ufficiale/community, assenza di risposte fuori ambito, `result_submit` effettivo, avvio Research/consolidamento, risposta terminale completa entro timeout invariato, assenza di re-fetch/loop non motivati, oltre alla conferma di `root_search`/`read`, isolamento host e stato permessi pulito. In assenza di ciò, le due campagne finali restano **NO-GO**; un'eventuale esecuzione solo diagnostica andrebbe dichiarata tale e non potrebbe chiudere l'accettazione né il cutover.

## 7. File prodotti

- `docs/M9_13_DEEP_RESEARCH_ACCEPTANCE.md` (questo report)
- `docs/ROADMAP.md` (paragrafo di stato M9.13)
- Nessun file di codice, prompt, test, plugin, cache o contratto modificato; report M9 precedenti invariati.
