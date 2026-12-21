# M9.15 — Riduzione mirata dell'esposizione tool e isolamento delle capability (OpenCode V2 2.6.5)

**Data:** 20 dicembre 2026  
**Stato:** implementazione e verifica runtime completate su OpenCode V2 **2.6.5** Linux, installazione standard isolata con provider mock locale deterministico (zero chiamate LLM/provider esterne, zero credenziali operative, zero benchmark/Browse); **Auditor indipendente: PASS WITH NOTES** pre-implementazione e post-implementazione, nessun difetto bloccante per lo scope approvato. Riduzione mirata dell'esposizione dei ruoli custom prodotto implementata e verificata; **nessuna policy di topologia Research→Scout applicata**, **ResearchRun sospeso**, nessun nuovo agente/servizio/DB/contratto/schema, nessun commit/stage/push/merge/cutover/installazione globale/modifica di configurazione globale; cache operativa/DB/Triage/contratti/schema/ingest/prompt/file agente invariati. **Il report è in attesa di revisione del Product Owner.**

**Scope dichiarato (stretto):** M9.15 riduce l'esposizione e le capability dei **ruoli custom prodotto** (`OpenCode MSFS`, `msfs-cache-updater`, `MSFS-Research-SubAgent`, `MSFS-Source-Scout`, `MSFS-Cache-Writer-Subagent`, `plan-msfs`, `triage-dump`) tramite metadata permessi del plugin e transform runtime con guardia di esecuzione. **Non costituisce isolamento globale cross-session**: la delega `Root→general` resta consentita dalla policy frontmatter esistente; Build/Plan globali e gli agenti team/globali non sono stati modificati e mantengono la propria esposizione. Le capacità del plugin (`executeTool`, `permission.assert`, `evaluateGuard`, policy ruoli/catene/contratti) restano la barriera di esecuzione e non sono state indebolite.

**Evidenza di riferimento:** `/tmp/opencode/m9_15_verify/evidence.json` (verifica pre-implementazione read-only), `/tmp/opencode/m9_15_impl/evidence.json` (verifica runtime post-implementazione, before/after e probe), file di implementazione `plugin/msfs-cache/index.ts`, `plugin/msfs-cache/runtime.mjs`, `plugin/msfs-cache/tests/runtime.test.mjs`, `tests/test_m9_15_exposure.py`.

---

## 1. Metodo, perimetro e limiti

- **Runtime:** `/usr/share/opencode/opencode-cli` versione **2.6.5** (SHA-256 `e28957f7e74e5e4776cfad70361363d436e0b5bbe744f4dc73d8e046604b6662`), Linux CLI `--standalone`; sorgente embedded ispezionato read-only in pre-implementazione.
- **Isolamento:** sandbox XDG temporanee sotto `/tmp/opencode`, installazione prodotto `standard` con runtime/plugin/agenti copiati dall'installer, progetto sintetico, SDK sintetico e cache copiata dalla fixture baseline; nessun accesso alla configurazione operativa, DB operativo o credenziali reali. La sandbox e il mock sono stati rimossi dopo la verifica; resta l'evidenza sanificata.
- **Provider mock:** server Python locale su loopback `127.0.0.1` con endpoint OpenAI-compatible `/v1/chat/completions` deterministico (SSE, risposte testuali `MOCK_OK`, script di tool call per probe); nessuna rete oltre loopback, nessun header/credenziale registrato. Le catture misurano primitive e richieste iniziali deterministiche, **non** la qualità semantica o la scelta di tool di un modello reale.
- **Metriche:** tutte le lunghezze sono in **caratteri Unicode (code point)** sui corpi richiesta catturati; il JSON usa serializzazione compatta `separators=(",",":")`. `tool JSON` è la somma delle dimensioni compatte dei singoli schemi tool; `schema` è la somma delle dimensioni dei rispettivi `parameters`; `total initial chars` = system + user + tool JSON. Il suggerimento `chars/4` è solo euristico e **non equivale ai token del tokenizer di un provider**.
- **Confronto before/after:** i valori *before* sono stati ricatturati nella stessa sandbox isolata con il codice plugin pre-M9.15 (senza `options.permission`, senza transform `ctx.agent.transform`, senza exposure guard) e gli stessi marker/metriche; i valori *after* provengono dalla verifica runtime M9.15. Le differenze di system chars dovute a path/render della sandbox sono esplicitate; i conteggi tool/JSON/schema coincidono con i valori attesi dal probe pre-implementazione.
- **Limiti:** nessuna chiamata LLM reale, nessun benchmark D7, nessuna verifica Windows/TUI/Desktop, nessun test di cancellazione provider reale; la parità esatta con runtime 2.6.4 non è stata rieseguita in M9.15. Il comportamento del transform/ordine dei plugin è verificato su **2.6.5**; la configurazione di sviluppo non è stata catturata separatamente a runtime (la stessa logica di setup del plugin è usata da standard/development).

---

## 2. Verifica pre-implementazione delle capability (M9.15 verify)

La verifica read-only pre-implementazione (`/tmp/opencode/m9_15_verify/evidence.json`, OpenCode 2.6.5, mock locale) ha stabilito i fatti seguenti.

### 2.1 Causa radice dell'esposizione

- Le registrazioni plugin `editor.add({name, description, input, execute})` in `plugin/msfs-cache/index.ts` **non impostavano `options.permission`**. `Tool.snapshot` runtime valutava quindi la policy usando il tool ID nudo (`cache_lookup`, `authority_get`, ecc.) invece dell'azione frontmatter `msfs_*`; di conseguenza tutti i 17 schemi plugin restavano esposti anche quando il frontmatter dell'agente li negava.
- I ruoli custom prodotto con `execute` negato non hanno sezione Code Mode: i tool CodeMode-eligible (plugin e nativi) vengono emessi come **schemi diretti** in `tools[]` (17 plugin + 20 extra nativi + core). **Triage/Build/Plan**, con `execute` consentito, espongono invece il **catalogo Code Mode** nel system prompt (Triage: 17 tool plugin + extra nativi; Build/Plan prodotto: 17 plugin + namespace `opencode`/`automation`).
- Il PoC con `options.permission = spec.action` ha dimostrato che gli schemi plugin negati vengono filtrati dal runtime sia nei tool diretti sia nei cataloghi Code Mode, preservando l'esecuzione dei tool plugin consentiti (es. `schema_summary` per Research) e rendendo non disponibile il tool negato (`No tool named ...`).
- Gli **extra nativi non correlati** (`automation_*` 6, `classify`, `generate_image`, `generate_video`, `opencode_list_mcp_events`, `opencode_list_mcp_resources`, `opencode_models`, `opencode_read_mcp_resource`, `opencode_session_create/interrupt/move/prompt/rename`, `opencode_worktree_create/list` — 20 azioni) richiedono regole deny separate con i rispettivi action/registry ID; `opencode_worktree_remove` usa `options.permission="edit"` e non può essere nascosto tramite un deny per nome azione senza disabilitare `edit`.
- **Cross-session:** i tool nativi `opencode_session_create/prompt/interrupt` erano direttamente esposti ed eseguibili da Root/Research/Scout/Updater/Writer; il sorgente nativo non impone `parentID`/autorizzazione per una sessione esterna in `prompt` (verificato: prompt/interrupt su sessioni foreign riusciti). Triage/Build/Plan potevano raggiungere gli stessi namespace via Code Mode. **Triage** poteva inoltre spawnare `subagent` verso `general` (agente ampio con edit/shell/Code Mode) e Updater/Writer, costituendo una via di escalation/cross-session. Il deny `subagent` del frontmatter non blocca i tool nativi cross-session diretti.
- I guard plugin esistenti restavano efficaci quando il tool plugin veniva invocato: `ctx.permission.assert` negava le azioni non ammesse e `evaluateGuard` rifiutava Triage con `E_CALLER_ROLE` (verificato anche via Code Mode), ma questo non riduceva l'esposizione degli schemi né i tool nativi non coperti.
- Il file `custom agent/triage-dump.md` è **hash-locked** (installer `TRIAGE_SHA256` e rifiuto di regole plugin `msfs_*` in Triage): la chiusura di Triage deve passare dal transform runtime, non da modifiche al file.

### 2.2 Topologia Research→Scout — sola verifica, nessuna implementazione

- Un allow temporaneo in sandbox a Research verso `MSFS-Source-Scout` ha verificato, a profondità 1 e con profondità default 2: permission assert sul target, rifiuto di agente `primary`, controllo parent-only per il follow-up `sessionID`, rifiuto di target foreign, propagazione modello/variante, notifiche background `running`/`completed`, `result_submit`/`result_get` isolati e recupero artifact.
- Con `experimental.subagent_depth` default **2**, il limite è raggiunto quando esistono 2 antenati: il percorso `Orchestrator→Research→Scout` è l'unico candidato a 2 livelli se in futuro autorizzato. `Planner→Research→Scout` e `Updater→Research→Scout` sono bloccati dal limite di profondità (Research al secondo livello non può spawnare) e richiederebbero una **decisione separata su design/profondità**, senza aumento globale di `subagent_depth`.
- **Nessuna modifica di policy/topologia** è stata applicata in M9.15: Research conserva `subagent deny *`, Scout conserva i propri deny; alternative future (Updater→Scout diretto o orchestrazione piatta) restano oggetto di design separato.

---

## 3. Modifiche implementate

### 3.1 `plugin/msfs-cache/index.ts`

- Aggiunto `options: { permission: spec.action }` a **ogni** `editor.add` (fonte normativa: manifest di `msfs_engine/tooling.py`, inclusa la mappatura condivisa delle azioni `msfs_cache_lookup`/`msfs_registry_read`).
- Chiamata `await applyRuntimeExposureTightening(ctx, manifest)` durante il setup **prima** di hook/tool transform e dell'esposizione di tool/Code Mode; fail-closed con errore chiaro `E_PLUGIN_EXPOSURE` se l'API/shape del transform non è disponibile.
- Aggiunto `createExposureGuard({ manifest })` registrato su `ctx.tool.hook("execute.before")` come difesa in profondità; preservati senza modifiche i guard esistenti (telemetria `handleHookEvent`, `filesystemGuard.before/after`, `permission.hook("evaluate")`, reconcile startup).

### 3.2 `plugin/msfs-cache/runtime.mjs`

- `PRODUCT_AGENT_IDS` esatta (7): `OpenCode MSFS`, `msfs-cache-updater`, `MSFS-Research-SubAgent`, `MSFS-Source-Scout`, `MSFS-Cache-Writer-Subagent`, `plan-msfs`, `triage-dump`.
- `NATIVE_EXTRA_DENY_ACTIONS` esatta (20): `automation_create/delete/list/pause/resume/update`, `classify`, `generate_image`, `generate_video`, `opencode_list_mcp_events`, `opencode_list_mcp_resources`, `opencode_models`, `opencode_read_mcp_resource`, `opencode_session_create/interrupt/move/prompt/rename`, `opencode_worktree_create/list`.
- `exposureDenyActionsForAgent`: per tutti i 7 ruoli aggiunge i deny per i 20 extra nativi; per Triage aggiunge in più **tutte le azioni msfs del manifest** (15 azioni distinte che coprono i 17 tool plugin, incluse le azioni condivise) più `execute` e `subagent`. `hasExactEffectiveDeny`/`applyAgentExposureTightening` garantiscono semantica last-match-deny e idempotenza su transform/reload, senza duplicare regole.
- `applyRuntimeExposureTightening` fail-closed: `E_PLUGIN_EXPOSURE` se `ctx.agent.transform` manca o editor/shape non è valido, se i permessi non sono una lista o se un agente scoped non può essere preparato. Su OpenCode 2.6.5 il transform locale del plugin può essere eseguito **prima** del plugin config che aggiunge gli agenti custom: il helper crea quindi i soli placeholder scoped tramite la shape supportata `editor.update`, che il transform config popola con la definizione reale; l'insieme finale degli agenti resta quello installato e i deny restano efficaci per last-match.
- `createExposureGuard`: blocca le chiamate ai 20 extra nativi callable per i 7 ruoli prodotto e, per Triage, `execute`/`subagent`/tool plugin msfs. Il controllo usa `event.info`: quando OpenCode invoca `execute.before` per un nome assente dal tool list (`event.info` non definita) lascia passare il normale errore runtime `No tool named ...`; blocca quando un tool hidden diventa effettivamente callable (bypass dello snapshot), preservando il comportamento degli altri agenti e dei tool consentiti.
- Non modificati: file agente/frontmatter, Triage, configurazione globale, Build/Plan/team/global agent, `tooling.py`/schema/contratti/installer/ingest/prompt. `plan-msfs` mantiene il residuo `opencode_worktree_remove` perché la sua azione è `edit` con allow su `~/.opencode/plan/**`; `edit` non è stato disabilitato.

### 3.3 Test aggiunti

- `plugin/msfs-cache/tests/runtime.test.mjs` (suite Node totale 23 test): metadata `options.permission` per tutti i tool/azioni condivise; targeting esatto dei 7 ID prodotto e non mutazione di build/plan/general/explore/architect/decoy; deny dei 20 extra per tutti i ruoli; Triage con deny msfs/execute/subagent e allow `read/glob/grep/question/skill`; idempotenza/reload; creazione placeholder via `editor.update`; fail-closed per API/shape mancante; defense guard allowed/blocked/unavailable e conservazione dei tool consentiti; isolamento atteso Research/Scout/Writer/Triage/plan-msfs e preservazione dei tool plugin ammessi; esecuzione plugin consentita vs profilo negato.
- `tests/test_m9_15_exposure.py` (5 test): invarianti sorgente/ordine setup, catalogo 17 tool/15 azioni condivise e policy/profili single-source, costanti esatte `PRODUCT_AGENT_IDS`/`NATIVE_EXTRA_DENY_ACTIONS`, helper/fail-closed, hash lock Triage.

---

## 4. Misure before/after e probe runtime

### 4.1 Tabella exposed context (stessa sandbox standard isolata, mock deterministico)

| Ruolo | Tool diretti before→after | Tool JSON chars before→after (Δ) | Schema chars before→after | System chars before→after | Total initial chars before→after (Δ) | Code Mode before→after |
|---|---:|---:|---:|---:|---:|---|
| OpenCode MSFS (root) | 43→**15** | 62.704→**12.053** (−80,8%) | 47.860→**6.012** | 14.513→**14.297** | 77.247→**26.380** (−65,8%) | assente→assente |
| MSFS-Research-SubAgent | 41→**15** | 57.493→**14.722** (−74,4%) | 45.160→**10.338** | 10.101→**9.885** | 67.633→**24.646** (−63,6%) | assente→assente |
| MSFS-Source-Scout | 41→**14** | 57.493→**14.262** (−75,2%) | 45.160→**10.081** | 9.647→**9.431** | 67.174→**23.727** (−64,7%) | assente→assente |
| msfs-cache-updater | 43→**19** | 62.498→**16.671** (−73,3%) | 47.860→**9.573** | 18.497→**18.281** | 81.030→**34.987** (−56,8%) | assente→assente |
| MSFS-Cache-Writer-Subagent | 38→**10** | 55.306→**15.735** (−71,5%) | 44.201→**13.431** | 9.378→**9.162** | 64.727→**24.940** (−61,5%) | assente→assente |
| plan-msfs | 49→**20** | 67.409→**17.259** (−74,4%) | 50.505→**8.886** | 10.204→**9.988** | 77.639→**27.273** (−64,9%) | assente→assente |
| triage-dump | 7→**5** | 9.997→**4.789** (−52,1%) | 3.957→**2.721** | 15.155→**5.059** | 25.180→**9.876** (−60,8%) | sì 11.799→**no 0** |

Note: `plan-msfs` conserva `opencode_worktree_remove` (residuo `edit`); Triage ha solo i tool diretti `glob, grep, question, read, skill` e nessun catalogo Code Mode. I valori attesi del probe per tool/JSON/schema coincidono esattamente (Root 15/12.053/6.012; Research 15/14.722/10.338; Scout 14/14.262/10.081; Updater 19/16.671/9.573; Writer 10/15.735/13.431; plan-msfs 20/17.259/8.886; Triage 5/4.789/no Code Mode). Le piccole differenze di system chars rispetto ai riferimenti del probe sono dovute a path/render della sandbox e non a modifiche di prompt; il contenuto system/user esatto (sanificato) è in evidenza. I totali sono conteggi di caratteri, **non token** e non implicano guadagni prestazionali o di qualità del modello.

### 4.2 Controlli invariati

- **Build/Plan prodotto:** restano 12 tool diretti, tool JSON 15.082, schema 6.276, Code Mode presente e invariato (sezione 12.232/12.701 char; catalogo plugin/invarianti non modificati).
- **Team/global control** (copia isolata di configurazione globale e agenti `architect`/`developer`/`auditor`, senza plugin prodotto, solo riga `model` sostituita con mock): architect 9 tool / tool JSON 9.857 / schema 5.430; developer 10 / 8.963 / 4.612; auditor 7 / 6.302 / 3.546; build/plan globali 12 / 13.711 / 6.276. Tutti coincidono con la baseline.
- Gli agenti globali/team/Build/Plan non sono target del transform né mutati; `debug agents` mostra Build/Plan/general/explore invariati.

### 4.3 Esito dei probe runtime

- **Schemi plugin negati non disponibili:** per tutti i 7 ruoli il tool negato non è in `tools[]` e una chiamata scriptata restituisce `No tool named "..."` (Root `result_submit`; Research `authority_get`; Scout `evidence_mark`; Updater/Writer `root_search`; plan-msfs `cache_apply_ordinary`; Triage `cache_lookup`).
- **Tool nativi session/worktree/MCP/automation:** i 20 extra non sono esposti nei ruoli prodotto; una chiamata a `opencode_session_prompt` fallisce con `No tool named "opencode_session_prompt" ...` per tutti e 7 i ruoli. Triage non può spawnare `subagent` (`general`), né usare `execute` o i tool plugin: tutti assenti e `No tool named ...`.
- **Tool consentiti ancora funzionanti:** Root `cache_lookup`/`read`; Research `read` (root SDK configurato), `schema_summary`, `cache_lookup`, `root_search`, `result_get`, e `result_submit` che raggiunge il guard di contratto (`E_CALLER_CONTRACT`); Scout `root_search`; Updater `schema_summary`; Writer `result_get` e `cache_apply_ordinary` che raggiunge il guard di catena (`E_CALLER_CHAIN`); plan-msfs `root_search`/`read`; Triage `read`/`glob`/`grep`.
- **Permessi debug:** tutti i 7 ruoli hanno i 20 extra con last-match deny; Triage ha `execute`, `subagent` e azioni msfs `deny`, con `read/glob/grep/question/skill` consentiti; reload/debug ripetuto mantenuto identico; log plugin senza errori di caricamento/transform (`badLineCount=0`).
- **Evidenza e hash:** cache della sandbox identica prima/dopo (`9e86abc1…`); operatività solo mock; nessun acceso a DB operativo.

---

## 5. Garanzie e verifiche

- **Garanzie mantenute:** fonte unica degli schemi in `tooling.py`/manifest, schemi completi, policy ruoli/catene/contratti, `evaluateGuard`/`E_CALLER_ROLE`/`E_CALLER_CHAIN`/`E_CALLER_CONTRACT`, `permission.assert`, validazione e codici errore motore invariati; nessuna capacità ampliata, nessuna abilitazione di `execute`, nessuna modifica a Triage/cache/contratti/agenti/prompt/config globale. `options.permission` deriva dall'azione normativa del manifest; il transform e il guard falliscono in modo chiuso se l'API/shape non è disponibile. La stessa logica di setup del plugin si applica a installazione standard e development; lo standard è stato verificato a runtime in sandbox e l'installer standard/development è coperto dalla suite esistente.
- **Test developer:** `python3 -B -m unittest discover -s tests -p 'test_*.py'` → **exit 0, 181 test OK** (include i 5 nuovi test M9.15 e le suite negative esistenti: payload malformati, voci/contratti non autorizzati, ref/UUID/relazioni incoerenti, duplicati, interruzione/Writer transazionale, consenso/catena/ruolo, hash Triage, `validate_cache` su copia isolata); `node --test plugin/msfs-cache/tests/runtime.test.mjs` → **exit 0, 23 pass / 0 fail**; runtime verification script → **exit 0** con evidenza sanificata. Nessuna modifica a cache operativa/DB/file Triage durante test e verifica.
- **Audit indipendente:** PASS WITH NOTES in pre-implementazione e post-implementazione, nessun difetto bloccante per lo scope autorizzato; le note residue sono riportate nella sezione 6 e nel documento di verifica.

---

## 6. Rischi residui e limiti (note Auditor)

- **Scope non globale:** **Root→general** resta una via di delega consentita dal frontmatter esistente verso l'agente globale `general` (ampio: edit/shell/Code Mode/cross-session non filtrato da M9.15). Build/Plan globali e team restano invariati; anche Build/Plan prodotto mantengono i rispettivi cataloghi Code Mode. La riduzione misurata riguarda l'esposizione diretta dei ruoli custom prodotto e la loro superficie di tool nativi/plugin, **non** un ACL cross-session globale.
- **plan-msfs:** `opencode_worktree_remove` resta esposto per via dell'azione `edit` e della regola allow sul piano; non è stato nascosto per non disabilitare l'edit del piano.
- **Guard di difesa:** il guard copre ID prodotto esatti e nomi/namespace plugin noti; eventuali alias futuri, nuovi tool Code Mode o namespace non enumerati richiederebbero aggiornamento dello scope. Il percorso di blocco su tool *callable* (`E_TOOL_EXPOSURE`, bypass dello snapshot) è coperto da test unitari/sorgente, non forzato a runtime in un bypass artificiale; il percorso normale dei tool hidden è verificato a runtime con `No tool named ...`.
- **Placeholder/ordine transform:** in OpenCode 2.6.5 il transform locale può precedere il plugin config degli agenti custom; i placeholder creati via `editor.update` vengono popolati dal transform config. In un'installazione parziale/misconfigurata in cui gli agenti config mancassero o fossero invalidi, un placeholder base potrebbe persistere; l'installazione standard/development valida e distribuisce tutti i 7 agenti, ma il rischio resta per configurazioni manomesse. Il fail-closed previene il caricamento/esposizione del plugin, non corregge configurazioni globali di agenti esterne al prodotto.
- **Ordine permessi globali:** eventuali regole globali top-level `permissions` più permissive applicate dopo il transform potrebbero ri-esporre deny nativi via last-match; nella sandbox standard/operativa considerata non sono presenti e la configurazione globale non è stata modificata. La dipendenza dall'ordine transform di 2.6.5 va considerata nei controlli di compatibilità/health futuri; la modalità development non è stata catturata separatamente a runtime.
- **Verifica non-agentica:** nessuna chiamata LLM reale, nessun benchmark D7, nessuna verifica Windows/TUI/Desktop, provider reale o cancellazione remota; le catture mock non dimostrano qualità, latenza o scelta semantica. Il runtime nativo non offre un ACL di autorizzazione cross-session per `opencode_session_*`; la chiusura attuale è a livello di esposizione/transform/guard per gli ID scoped.
- **Topologia sospesa:** nessuna policy Research→Scout; con profondità default 2 il solo chain candidate è `Orchestrator→Research→Scout` se autorizzato in futuro; Planner/Updater→Research→Scout richiedono decisione separata su profondità/design; modello/variante/background/result sono stati verificati solo nel proof temporaneo M9.15.
- **Prestazioni:** non misurate dopo la riduzione; nessuna affermazione di riduzione token/tempo o miglioramento D7 basata sui soli caratteri risparmiati.

---

## 7. Proposta minima per il prossimo benchmark D7 (non eseguito in M9.15)

Nessuna esecuzione LLM/benchmark è stata effettuata in M9.15; la proposta richiede autorizzazione separata del Product Owner.

1. **Percorso minimo controllato per isolare la riduzione di esposizione:** stessa fixture D7, stesso runtime OpenCode V2 **2.6.5**, `websearch:false` in sandbox, installazione standard isolata, timeout configurato invariato (non usare il timeout del benchmark come default di prodotto), nessun retry automatico, stesso prompt/task. Confronto paired/controllato: snapshot plugin **pre-M9.15** vs implementazione **M9.15 attuale** con modello DeepSeek GO default (2 run); eventuale controllo Post-M9.15 con GPT-6 Luna o Big Pickle (e/o DeepSeek low/Free se budget lo consente) per verificare assenza di regressioni, senza modificare topologia/semantica del workflow. Se si vuole isolare il solo effetto esposizione, mantenere invariate policy/prompt/agenti tra i due bracci.
2. **Misure deterministiche già disponibili + metriche agentiche:** registrare prima i conteggi/schemi iniziali (già misurati: tabella §4.1) e durante i run esito terminale/qualità/citazioni/status/limitazioni, wall-clock, deadline, sessioni e numero Research/Scout, artifact/ref, tool call/errori/retry/duplicati (fetch/read/query), token input/output/reasoning/cache read, compattazioni e costi.
3. **Criteri di lettura e integrità:** passaggio semantico solo con risposta finale Research citata; fallback operativo distinto dal successo semantico. Verificare cache/progetto/runtime/staging invariati, assenza di cross-session/permission leak e nessun allargamento di permessi; eseguire i test negativi su copie isolate della cache (payload malformati, voci/contratti non autorizzati, ref/UUID incoerenti, duplicati, interruzione a metà transazione/Writer, consenso/catena/ruolo) e `validate_cache` OK. Nessun tetto arbitrario a fetch/query, nessuna riduzione di profondità o aumento di timeout; qualsiasi risparmio di token/tool/tempo è **invalido** se regredisce integrità o qualità. Soglie Go/No-Go restano decisione del Product Owner.

---

## 8. File modificati, invarianti e igiene

- **File di prodotto/test modificati:** `plugin/msfs-cache/index.ts`, `plugin/msfs-cache/runtime.mjs`, `plugin/msfs-cache/tests/runtime.test.mjs`, `tests/test_m9_15_exposure.py` (nuovo).
- **Documentazione M9.15:** questo documento `docs/M9_15_TOOL_EXPOSURE_CAPABILITY_ISOLATION.md` e il paragrafo **Stato M9.15** inserito in `docs/ROADMAP.md` subito dopo il paragrafo M9.14. Nessuna modifica a codice/schema/tooling/file agente/contratti/cache/ingest/config operativa durante il lavoro documentale; report e documenti precedenti preservati.
- **Invarianti:** cache operativa `MSFS2024_informations.json` SHA-256 `9e86abc10f8d8a3b6a0d4ab3120eb3d73b1884bf46bc3071f557756abccf05eb`; Triage `custom agent/triage-dump.md` SHA-256 `eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5`; nessuna modifica a DB operativo/cache/Triage/config globale; nessun commit/stage/push/merge/cutover/installazione globale/Browse/LLM/network.
- **Evidenza e igiene:** evidenza sanificata conservata in `/tmp/opencode/m9_15_impl/evidence.json` (e pre-verifica in `/tmp/opencode/m9_15_verify/evidence.json`); sandbox, mock, credenziali sintetiche, script temporanei e `__pycache__` rimossi. Nessun file temporaneo o credenziale nel repository.
