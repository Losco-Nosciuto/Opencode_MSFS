# M9.14.01 — Revisione comparativa read-only di workflow e contesto (OpenCode V2 2.6.5)

**Data:** 20 dicembre 2026
**Stato:** revisione comparativa read-only completata su OpenCode V2 **2.6.5** Linux CLI con catture isolate tramite provider mock deterministico locale su localhost; **zero chiamate LLM/provider esterne, zero credenziali operative, zero modifiche a prodotto/codice/prompt/test/config/cache/DB, nessun commit/stage/push/merge/cutover/installazione globale, nessun Browse**. Le sessioni reali operative sono state interrogate esclusivamente in lettura (`sqlite3` URI `mode=ro`, `query_only=ON`). **Auditor indipendente: PASS WITH NOTES** con correzioni recepite nella sezione `auditCorrectionsAndSupplements` di `/tmp/opencode/m9_14_01_review/evidence.json` e in questo report. **Il report è in attesa di approvazione del Product Owner** e non costituisce autorizzazione all'implementazione. Nessuna modifica a ROADMAP (resta la modifica preesistente già presente nello stato Git) o ad altri documenti/report.

**Evidenza di riferimento:** `/tmp/opencode/m9_14_01_review/evidence.json` (inclusa `auditCorrectionsAndSupplements`), `prompts/<role>.txt`, `tools/<role>.json`, `raw/request_*.json` (1–38, corpi richiesta sanificati senza header/auth), `raw/debug_agents_*.json`, `raw/native_source_extracts.txt`, `device_session_metrics.json/.csv`, `session_model_breakdown.json`.

---

## 1. Metodo, perimetro e limiti

### 1.1 Catture effettive di richiesta iniziale

Sono state catturate richieste iniziali reali del motore OpenCode 2.6.5 tramite mock OpenAI-compatible locale `127.0.0.1:18765` (`/v1/chat/completions`, risposta deterministica `MOCK_OK`, solo body richiesta registrato; nessun header/Authorization). I sandbox XDG isolati, il mock e le configurazioni con credenziali sintetiche sono stati rimossi; resta solo l'evidenza sanificata.

- **Build e Plan built-in 2.6.5** e **architect/developer/auditor**: sandbox con copia isolata della configurazione globale operativa `opencode.jsonc` e agenti; per gli agenti team è stata sostituita **solo la riga `model`** (`opencode-go/deepseek-v4.1-flash` → `mock/mock-chat`, frontmatter riga 4); per Build/Plan è stato sostituito solo il modello top-level e aggiunto il provider mock; nessun altro contenuto di prompt/task/permessi modificato. Provider `opencode-go` disabilitato nel sandbox; MCP globali restano configurati `disabled: true` come nell'operativo.
- **OpenCode MSFS, MSFS-Research-SubAgent, MSFS-Source-Scout, msfs-cache-updater, MSFS-Cache-Writer-Subagent, plan-msfs, triage-dump**: installazione standard isolata con installer/plugin/agenti del repository (`msfs_engine install --mode standard`), config mock solo nel sandbox; nessun modello hardcoded negli agenti prodotto. I percorsi SDK/configurati sono quelli del sandbox e sostituiscono i percorsi reali configurati.
- Ogni cattura è una vera richiesta iniziale dell'agente (system + user + `tools[]`), non una simulazione di risposta agentica. La risposta del mock non dimostra scelta tool, qualità semantica, cancellazione provider reale o comportamento multi-turno.
- La richiesta di titolo generata dal CLI è separata; le metriche si riferiscono alla richiesta principale dell'agente.

### 1.2 Metriche e token

Tutte le lunghezze sono in **caratteri Unicode (code point)** misurati sui corpi richiesta catturati; le dimensioni JSON usano serializzazione compatta `separators=(",",":")`. Il suggerimento `chars/4` è **solo euristico** e non equivale ai token del tokenizer di un provider. La tabella esclude il prompt utente, di dimensione 32–54 caratteri nelle catture.

### 1.3 Sessioni reali

Interrogato `opencode.db` operativo in sola lettura. Nel campione filtrato: **408 sessioni totali, 384 chiuse, 6 famiglie/24 sessioni escluse** perché contenenti sessione corrente, outcome `null` o aggiornate entro 1 ora dall'istantanea. I conteggi sono point-in-time mentre il DB operativo ha attività concorrente; i modelli, i task e le durate differiscono tra sessioni. Le conclusioni sono **descrittive e non causali**. Nessun contenuto/titolo di sessione è esposto; solo ID abbreviati/hash e metriche aggregate.

### 1.4 Correzione di igiene metriche

La precedente cifra esplorativa di `cache_write` per una vecchia sessione Plan non è presente nelle metriche ritenute e **è ritirata** (rimossa da `evidence.json` e sostituita con qualificazione). Nelle famiglie selezionate: somma `cache_write` dai messaggi assistant = 0 per tutte; colonne `session_v2` = 0 per build/plan, 2.677 per architect; la discrepanza colonna/somma assistant non è spiegata (accounting/provider/aggregazione) e viene riportata senza collassarla. Le ricatture `request_0032/0034/0036/0038` sono strutturalmente coerenti con `0026/0016/0024/0014` (stesso system prompt, stessi nomi/descrizioni/schemi tool, stesso modello mock; cambia solo il testo del prompt utente di ricattura).

---

## 2. Metriche effettive di contesto e tool

| Ruolo | System chars | Tool diretti | Tool JSON chars | Totale system+tool | Nota |
|---|---:|---:|---:|---:|---|
| build (built-in) | 11.909 | 12 | 13.724 | 25.633 | 12 tool core |
| plan (built-in) | 12.382 | 12 | 13.724 | 26.106 | 12 tool core; include edit/write |
| architect | 19.331 | 9 | 9.867 | 29.198 | subagent solo developer/auditor |
| developer | 10.752 | 10 | 8.974 | 19.726 | include `opencode_worktree_remove` |
| auditor | 6.206 | 7 | 6.310 | 12.516 | sola lettura/Git |
| OpenCode MSFS (root) | 14.528 | 43 | 62.748 | 77.276 | 17 plugin + 6 core + 20 extra diretti |
| MSFS-Research-SubAgent | 10.130 | 41 | 57.535 | 67.665 | 17 plugin + 4 core + 20 extra diretti |
| MSFS-Source-Scout | 9.676 | 41 | 57.535 | 67.211 | 17 plugin + 4 core + 20 extra diretti |
| msfs-cache-updater | 18.488 | 43 | 62.542 | 81.030 | 17 plugin + 6 core + 20 extra diretti |
| MSFS-Cache-Writer-Subagent | 9.393 | 38 | 55.345 | 64.738 | 17 plugin + 1 core + 20 extra diretti |
| plan-msfs | 10.219 | 49 | 67.459 | 77.678 | 17 plugin + 11 core + 21 extra diretti |
| triage-dump | 15.170 | 7 | 10.005 | 25.175 | 7 tool core diretti; nessuno plugin diretto |

**Rapporti:** Research total = **2,64× Build** e **5,41× Auditor**; tool JSON = **4,19× Build**; tool diretti 41 contro 12/9/10/7. Conteggi e schemi completi per tool sono in `tools/<role>.json`; il catalogo plugin registrato è di **17 tool** (`msfs_engine.tooling.TOOL_SPECS`). Oltre ai 17 plugin, root/Research/Scout/Updater/Writer/plan-msfs ricevono **20 schemi diretti extra** (automation_* 6, classify, generate_image/generate_video, opencode_list_mcp_events/resources, opencode_models, opencode_read_mcp_resource, opencode_session_create/interrupt/move/prompt/rename, opencode_worktree_create/list; plan-msfs 21 includendo `opencode_worktree_remove`; developer only `opencode_worktree_remove`).

### 2.1 Catalogo registrato / autorizzato / esposto / autorizzato all'esecuzione

Sono livelli distinti e non vanno confusi:

1. **Catalogo registrato:** 17 tool msfs del manifest (`tooling.py`), più tool nativi/extra OpenCode.
2. **Autorizzato:** regole frontmatter agente e profili plugin (`permission-profiles.json`), con vincoli runtime di ruolo/catena/contratto e copy engine.
3. **Effettivamente esposto nella richiesta iniziale:** `tools[]` diretti e/o catalogo Code Mode nel system prompt (sezione 3).
4. **Autorizzato all'esecuzione:** non deducibile dalla presenza/assenza dello schema; è verificato dal plugin `ctx.permission.assert` + `evaluateGuard` (`allowedRoles`/`allowedChains`/`roleContracts`) e dal motore; **non è stato rieseguito con chiamate agentiche reali** in questa revisione.

### 2.2 Schemi plugin negati ma esposti

- **Research:** 6 schemi plugin negati ma presenti in `tools[]` — `authority_get` 284, `authority_register` 872, `cache_apply_ordinary` 11.525, `cache_apply_structural` 2.234, `cache_recover` 243, `ingest_recover` 1.415 → **16.573 tool-JSON chars** totali (15.032 schema chars).
- **Scout:** 7 schemi negati, **17.018 tool-JSON chars** (aggiunge `evidence_mark` 445).
- **Root:** 8 negati (24.423); **Writer:** 8 (13.343); **Updater:** 4 (19.659); **plan-msfs:** 9 (23.907).
- Questi conteggi riguardano l'esposizione degli **schemi**; l'accesso effettivo resta protetto dai livelli 2/4. Restano **ipotesi/source-only** le modalità esatte di esecuzione di tool nativi extra e Code Mode (sezione 3).

---

## 3. Esposizione diretta vs Code Mode — correzioni Auditor (HIGH)

**Correzione obbligatoria:** le diciture precedenti di “assenza” di tool plugin/extra per Build/Plan/Triage valgono **solo per gli schemi diretti `tools[]`**. Gli agenti con tool diretto `execute` hanno nel system prompt una sezione **`# Code Mode`** che elenca tool e namespace che “cannot be called directly: they only work as JavaScript inside `execute`”. Questa è esposizione nel **catalogo Code Mode**, distinta dagli schemi funzione diretti.

| Cattura | Tool diretti `tools[]` | Catalogo Code Mode | Voci esplicite (escluso `search`) | Namespace | Plugin msfs nel catalogo Code Mode |
|---|---:|---|---:|---:|---:|
| Build/Plan team (`req 4/6`) | 12 | sì | **8** (2 firmati + 1 other `classify` + 5 nested opencode) | 2 (`automation`, `opencode`) | **0** (plugin non installato nel sandbox team) |
| Triage prodotto (`req 26`) | 7 | sì | **24** (2 firmati + 18 other incl. 17 plugin + 4 nested) | 2 | **17** |
| Build prodotto (`req 28`) | 12 | sì | **25** (2 firmati + 18 other incl. 17 plugin + 5 nested) | 2 | **17** |
| Plan prodotto (`req 30`) | 12 | sì | **25** (2 + 18 + 5) | 2 | **17** |
| Root/Research prodotto (`req 14/16`) | 43 / 41 | no | n/d | n/d | schemi plugin diretti in `tools[]` |

- Con `search` pseudotool: team 9, Triage 25, product Build/Plan 26. I namespace espliciti sono `automation` e `opencode`; il namespace `opencode` dichiara `(more: search)` per ulteriori tool scopribili via `search`.
- **Nomi plugin nei cataloghi Code Mode prodotto (Triage/Build/Plan):** `authority_get`, `authority_register`, `cache_apply_ordinary`, `cache_apply_structural`, `cache_lookup`, `cache_recover`, `cache_status`, `entry_get`, `evidence_get`, `evidence_mark`, `evidence_register`, `ingest_recover`, `result_get`, `result_submit`, `root_search`, `schema_summary`, `version_gate` (17).
- Tool nested `opencode` espliciti: `opencode.session.create`, `opencode.session.move`, `opencode.worktree_create`, `opencode.worktree_list`, `opencode.worktree_remove`; Triage **omette** `worktree_remove` per `edit deny`, mentre product Build/Plan lo includono (regola mista deny/allow sul path plan).
- **Tutti i ruoli prodotto custom root/Research/Scout/Updater/Writer/plan-msfs non hanno sezione Code Mode** nelle catture (execute negato/assente): i loro schemi nativi/plugin extra sono diretti in `tools[]`. **Triage:** diretti 7 = `glob,grep,question,read,skill,subagent,execute`; **ha `execute`**, **non ha `shell` diretto** (nonostante il commento nel frontmatter sul gate free-tier; `shell resource "**" deny`), né edit/write/webfetch/websearch diretti. Il catalogo Code Mode di Triage contiene i 17 plugin anche se non sono in `tools[]`.

### 3.1 Triage: subagent, general/explore e fonte di diniego esecuzione

- Lista `Available subagents` catturata in Triage (8): `explore`, `general`, `msfs-cache-updater`, `MSFS-Cache-Writer-Subagent`, `MSFS-Research-SubAgent`, `MSFS-Source-Scout`, `plan-msfs`, `triage-dump` (include se stesso; esclusi i primary e gli agenti globali non installati nel sandbox prodotto).
- `general` (debug snapshot): `* * allow`, read env ask/example allow, `question deny`, `browser deny`, `skill browser deny` — permessi ampi, senza restrizioni edit/shell/subagent; `explore`: 18 regole con `* deny` seguito da allow shell/grep/glob/webfetch/websearch/read/external_directory e `subagent * deny`.
- **Diniego plugin per Triage:** il frontmatter Triage non contiene regole `msfs_*` né `subagent` deny; i permessi risolti includono base `* allow`. Quindi `ctx.permission.assert` (`runtime.mjs:1511-1518`) per un'azione `msfs_*` può non negare Triage; il diniego atteso è nel controllo di ruolo del plugin **`evaluateGuard`** (`runtime.mjs:1270-1284`): `policy.allowedRoles` di ogni azione msfs (`tooling.py:292-335`) esclude `triage` → `E_CALLER_ROLE`. Per Research/Scout le regole frontmatter `msfs_* deny` possono negare prima via `permission.assert`; per azioni ammesse passano comunque a `evaluateGuard`. **Stato: source-observed, esecuzione runtime non testata**; rischio di policy da verificare con probe isolato, non exploit dimostrato.

### 3.2 Cross-session risk scope

- `opencode_session_create/prompt/interrupt` sono schemi **diretti** negli agenti prodotto custom (root/Research/Scout/Updater/Writer/plan-msfs). In Build/Plan/Triage sono invece nel **namespace Code Mode** `opencode` (espliciti `session.create`/`session.move`; `session.prompt`/`interrupt`/`rename` hanno `codemode:true` nel sorgente e sono scopribili via `search`; il catalogo catturato cita `(more: search)`). Build/Plan/Triage hanno `execute` diretto; Research/Scout/root/Updater/Writer/plan-msfs no (execute negato/assente) e hanno gli schemi diretti.
- **Sorgente (source-only):** i corpi execute di `create`/`prompt`/`interrupt` non mostrano `permission.assert`/`options.permission` espliciti; `prompt` usa `s.get(N.sessionID)` **senza controllo parentID**; `create` accetta agenti primary e crea una sessione indipendente senza `parentID`; `interrupt` rifiuta solo self/antenati e cancella il sottoalbero. `worktree_remove` dichiara e verifica `edit`; altri tool namespaced hanno verifiche variabili/assenti.
- **Stato:** superficie di bypass credibile ma **non confermata a runtime** (nessuna chiamata tool eseguita). Serve probe isolato prima di assumere isolamento per permessi/topologia. In `tools/<role>.json` `inRequest` è solo schema diretto; `allowed` per gli extra è euristica di policy, non prova di autorizzazione Code Mode/esecuzione.

---

## 4. Differenze semantiche e di workflow nei prompt (contenuto dimostrato)

### 4.1 Build, Plan e team globale

- **Build/Plan:** harness di coding con principi comuni, tool diretti core, Plan con restrizione esplicita “You are in Plan mode… Do not modify any other files or ask a subagent to do so” e `edit` consentito solo in `~/.opencode/plan/*`; `subagent` built-in con lista target (Build/Plan: auditor, developer, explore, general; architect: developer/auditor). Nessuno schema cache/result prodotto.
- **Architect** (`/home/losco_nosciuto/.config/opencode/agents/architect.md`, righe 84–93, 97, 124–130, 144–150): mappa capacità e routing, “Every delegation must specify relevant constraints, authorized scope, acceptance criteria, validation, checkpoint boundaries and user decisions”; “Wait for completion; launching a subagent is not completion”; massimo **3 cicli automatici** revisione/correzione; stop a checkpoint; nessuna implementazione/commit propri.
- **Developer** (`developer.md` righe 51–61, 65, 69–73, 86–93): implementazione/validazione, fixture isolate solo se autorizzate, nessuna sincronizzazione remota né commit non autorizzati, report comando/exit/totale, stop appena acceptance soddisfatta. Tool diretti 10: include edit/write/shell e `opencode_worktree_remove` (via `edit allow`), nessun `subagent`/`question`/`execute`.
- **Auditor** (`auditor.md` righe 57–73, 83–88): strettamente read-only, nessuna esecuzione runtime, solo Git inspection e verdetto `APPROVED` / `APPROVED WITH NON-BLOCKING FINDINGS` / `CHANGES REQUIRED` / `INSUFFICIENT EVIDENCE`. Tool diretti 7: glob/grep/read/skill/webfetch/websearch + shell solo Git.
- Output team: file/tool nativi, diff/test/report/verdetto; nessuno schema artifact strutturato per-task.

### 4.2 Agenti prodotto OpenCode MSFS

- **OpenCode MSFS** (`custom agent/OpenCode MSFS.md` righe 165–174, 187–198): routing adattivo, boundary di autorità, delega solo a 5 target (`msfs-cache-updater`, `plan-msfs`, `MSFS-Research-SubAgent`, `MSFS-Source-Scout`, `general`), “Wait for child completion notifications; never poll”, nessun retry loop su subagent fallito, esiti terminali `answered`/`plan_ready`/`change_set_completed`/`needs_user_decision`/`limited`/`handoff_to_build`.
- **Research** (`MSFS-Research-SubAgent.md` righe 123–146): nessun subagent (deny frontmatter), nessuna scrittura cache/file; `result_submit` tipizzato `research-result`, registry evidenze, catena sorgenti canonica, distinzione `fact (cited)`/`inferred`/`unknown`, nessuna fan-out/retry speculativo, sealing parziale con limiti, stop al risultato finale; non ricostruire testo troncato.
- **Scout** (`MSFS-Source-Scout.md` righe 123–146): un solo rung/domanda, read-only, `scout-result`; stop condition su motivo semantico concreto; nessuna scrittura cache/file; nessun `subagent`.
- **Updater** (`msfs-cache-updater.md` righe 195–242): orchestrazione contratti A/B/C, fasi ingestion con checkpoint 1–3, Writer uno per batch, structural apply solo con consenso umano locale TTY (`consent approve --pending-id`, frase esatta), mai `--auto`/chat come consenso; engine gestisce journal/lock/recovery; vieta shell come alternativa ai tool.
- **Writer** (`MSFS-Cache-Writer-Subagent.md` righe 89–117): legge artifact via `result_get`/`evidence_get`, un solo change-set/batch, `cache_apply_ordinary` una volta, nessun retry loop/base conflict auto-rebase, nessuna modifica manuale; `subagent`/shell/edit/read negati dal frontmatter.
- **plan-msfs** (`plan-msfs.md` righe 210–253): sola lettura progetto/cache, edit solo `~/.opencode/plan/**` su richiesta esplicita, delega solo Research, output piano strutturato e stop con handoff; nessuna scrittura cache.
- **Triage** (`triage-dump.md` righe 24–29, 69–93): triage read-only testo compatto `extract:lines | ...` + conteggio finale; nessun accesso cache/verifica; frontmatter solo deny edit/shell/webfetch/websearch; `subagent`/`execute` presenti; lista subagent ampia e `general` ampio da verificare prima di affidarsi all'isolamento (sezione 3.1).
- **Osservazione comparativa:** i workflow prodotto hanno più sessioni/artifact tipizzati/esposizione tool; parte della severità (consenso/chain/journal/status) è necessaria per integrità cache. Non si attribuisce causalità a overhead vs qualità; misure comparative controllate richiedono esperimenti dedicati.

### 4.3 Estratti testuali esatti (sanificati, brevi)

- **Plan built-in** (`prompts/plan.txt`, system): “You are in Plan mode. Discuss the plan with the user directly in the conversation… Do not modify any other files or ask a subagent to do so.”
- **Architect** (`architect.md:124,126,150`): “Wait for completion; launching a subagent is not completion.” / “Maximum three automatic review/correction cycles per checkpoint; escalate unresolved issues.” / “If two consecutive investigation or delegation rounds yield no actionable new evidence, reassess the approach.”
- **Developer** (`developer.md:65,69`): “You own local staging and explicitly authorized local commits… You do not own remote synchronization…” / “Before returning, inspect actual diff and Git status… Report exact test commands, exit codes and totals.”
- **Auditor** (`auditor.md:67,73`): “Developer owns runtime validation. Do not run arbitrary scripts or tests; never claim independent runtime verification not performed.” / “Never modify files, stage, commit, fetch, pull, push, merge, rebase, change branches, publish, invoke additional agents or bypass permissions.”
- **Root** (`OpenCode MSFS.md:173`): “`subagent` delegates only to: `msfs-cache-updater`, `plan-msfs`, `MSFS-Research-SubAgent`, `MSFS-Source-Scout`, built-in `general`… Wait for child completion notifications; never poll… never retry the same failing call repeatedly or loop.”
- **Research** (`MSFS-Research-SubAgent.md:123,144,146`): “You never write the cache or files, generate entry UUIDs/final entries/trail rows, run shell or spawn sub-agents.” / “…consolidate into the final `research-result`… Once the final deliverable is sealed/registered via `result_submit`, terminate promptly with a concise receipt.”
- **Scout** (`MSFS-Source-Scout.md:145`): “Stop condition: continue searching sources only for a concrete semantic reason (new fact, contradiction, gap or limit)… no other rungs; no fan-out and no speculative retries.”
- **Updater** (`msfs-cache-updater.md:218,235-236`): “Standard path: delegate one `MSFS-Research-SubAgent` per item… no polling (wait for child completion notification, not status loops).” / “The human confirms outside agent tools via the local interactive CLI on a real TTY… Never treat `--auto`, chat text, a model-provided reference or an approval parameter as consent.”
- **Writer** (`MSFS-Cache-Writer-Subagent.md:114-115`): “Invoke `cache_apply_ordinary` once per change-set… On `E_BASE_CONFLICT`… do not rebase or re-apply automatically… Never loop retries, never use shell/edit as a fallback.”
- **Triage** (`triage-dump.md:24-29,69-77`): “You **triage**; you never write, never verify, and never look at the knowledge cache… Your ONLY job is to find, cluster and rank cache-worthy development candidates…” / “Return a flat, structured list — one candidate per line”.

---

## 5. Sessioni reali riuscite (descrittivo, non causale)

Snapshot filtrato: **384 sessioni chiuse**; esclusi 6 nuclei/24 sessioni. Conteggi chiusi: **build 75 succeeded / 4 interrupted; plan 10 succeeded; architect 10 succeeded; developer 129 succeeded; auditor 70 succeeded / 2 failed**. Prodotti (circa, stesso filtro): Research 12 succeeded; Scout 23 succeeded / 11 failed; Updater 7 succeeded / 1 interrupted; Writer 6 succeeded; plan-msfs 3 succeeded / 1 interrupted.

### 5.1 Modelli per sessione (session_v2.model) e per messaggio assistant

- **Build (75 succ / 4 int):** deepseek-v4.1-flash (no variant 10, default 39, high 7 = 56), big-pickle 7, beam-free 3, deepseek-v4-flash-vision-exp 5, altri 4 su 1; interrupted big-pickle 1 + deepseek default 3.
- **Plan (10 succ):** **4/10 hanno usato `opencode-go/deepseek-v4.1-flash`** (1 senza variant, 2 `#default`, 1 `#high`); big-pickle 3; space-bunny-free default/high 1+1; GPT-6.2-Sol `#medium` 1. Due sessioni Plan sono mixed-model a livello assistant. **La sessione Plan rappresentativa scelta `ses_de655a6b2f…` è `openai/gpt-6.2-sol#medium`, non DeepSeek.**
- **Architect (10 succ):** deepseek-v4.1-flash 7, `#high` 2, kimi-k3.1-pro 1.
- **Developer (129 succ):** tutte deepseek-v4.1-flash (assistant `#default`).
- **Auditor (70 succ / 2 failed):** deepseek 69 + glm-5.3 1; fallite 1+1.

### 5.2 Famiglie selezionate (modello e metriche)

- **Build family** (`ses_d9bdb80d6f…`, 12 sessioni: 1 build, 1 developer, 10 auditor; 11 succ/1 failed): tutte `opencode-go/deepseek-v4.1-flash` (assistant `#default`); 1.847 messaggi assistant, 2.275 tool call / 65 errori tool, span 96.088,5 s; token assistant input 8.858.251 / cacheRead 594.493.824 / output 718.663 / reasoning 1.286.204; subagent 44; top tool famiglia shell 935, read 585, grep 364, edit 227, write 55, glob 54. Dimostra che un workflow multi-sessione lungo può completare; durata/scala non confrontabili con D7.
- **Plan rappresentativa** (`ses_de655a6b2f…`, 1 sessione): 292,1 s, 15 assistant, 58 tool call, 0 errori; input 206.545 / cacheRead 1.864.192 / output 11.593 / reasoning 610; modello **GPT-6.2-Sol medium**; tool: read 21, websearch 17, shell 9, execute 5, grep 4, glob 1, patch 1; nessun subagent nel campione. Le altre Plan DeepSeek GO riuscite non consentono di dedurre un confronto di qualità.
- **Architect family** (`ses_d8e6e8207f…`, 9 sessioni: 1 architect, 5 developer, 3 auditor, tutte succ, 8 subagent): 212 assistant, 327 tool call / 24 errori tool, 0 errori assistant, 1.931,6 s; input 565.883 / cacheRead 11.429.120 / output 103.666 / reasoning 99.815. Root architect `deepseek-v4.1-flash#high`; top tool famiglia shell 112, read 109, grep 58, edit 37, subagent 8, write 2, glob 1; sessione root architect: read 40, grep 14, subagent 8, glob 1, shell 1. Developer individuale: 111,3 s, 15 assistant, 21 call, 0 errori; Auditor individuale: 175,7 s, 27 assistant, 43 call, 3 errori tool. Evidenza reale che il workflow architect→developer/auditor funziona; task/modelli diversi impediscono attribuzione causale.

---

## 6. Meccanismi nativi riusabili (verifica sorgente OpenCode 2.6.5)

Sorgente embedded ispezionato in `/usr/share/opencode/opencode-cli` (SHA-256 `e28957f7e74e5e4776cfad70361363d436e0b5bbe744f4dc73d8e046604b6662`), estratti in `raw/native_source_extracts.txt`; nessun test agentico reale.

- **`subagent` built-in (`opencode.tool.subagent`):** input `{agent, description, prompt, model?, sessionID?}`, output `{sessionID, status:"running", output}`; `assert({action:"subagent", resources:[agentID], save:[agentID]})`; rifiuta agente `mode==="primary"`; verifica profondità (`experimental.subagent_depth`, default **2**); per follow-up `sessionID` impone `Y.parentID === current.sessionID` (“not a child of the current session”); crea figlio con `parentID`, agente, modello (`input ?? agent.model ?? parent model`, con caso speciale OpenAI persistent); ritorna subito e notifica `<background-result kind="subagent">`; follow-up sullo stesso child; lista `Available subagents` filtrata da permesso `subagent` per target. Presente nelle catture Build/Plan/architect/root/Updater/plan-msfs/Triage; assente in developer/auditor/Research/Scout/Writer.
- **Nessun controller obbligatorio per delega di base:** il runtime fornisce già creazione figlio asincrona, controllo parent-child, profondità, modello, notifica di completamento e follow-up.
- **Carenze native rispetto a ResearchRun:** nessun deadline/timer per-run garantito, nessun fallback deterministico, nessuno stato per-run/CAS, nessun obbligo di checkpoint progressivo o risposta finale semantica, nessuna allowlist di sessione nel controller. `wait`/`cancel` sono dietro flag (`full_codemode`/`codemode_wait`/`subagent_join`), assenti nelle catture; default wait ~270 s (4,5 min) source-only. `opencode_session_create/prompt/interrupt` presenti/Code Mode come sopra: rischio source-only da verificare, non meccanismo affidabile senza probe. Gli artifact immutabili `result_submit`/`result_get`, eventi/session API e il motore (validazione, lock, journal, recovery, consenso) restano il backend corretto.

---

## 7. Proposte di semplificazione (ipotesi, nessuna implementazione)

**Marcatura:** tutte le proposte sotto sono **ipotesi da sperimentare**, non fatti dimostrati né autorizzazioni.

- **Igiene esposizione tool (Auditor HIGH):** ridurre la prima richiesta Research/Scout (41 tool / 57.535 JSON chars) filtrando gli schemi plugin negati (~16,6–17,0k chars) e i 20 schemi nativi estranei, usando i meccanismi di filtro esistenti se il runtime li supporta; preservare contratti e guardie di esecuzione; testare l'esposizione. Va anche chiarita/probata la separazione Triage/Code Mode/cross-session prima di assumere isolamento per ruolo.
- **Topologia alternativa Research proprietario end-to-end + Scout solo su gap:** root/Updater delegano direttamente Research per ricerca tecnica read-only approvata; Research usa cache/version/local/remote, delega nativo `subagent` a Scout solo per gap concreti (un rung/brief, contraddizioni/alto impatto), consolida e `result_submit`; Scout resta un-rung read-only senza ricorsione. Modifiche future necessarie (non applicate): grant `subagent` a Research solo per `MSFS-Source-Scout`, aggiornamento prompt Root/Research (Updater invariato nello scope iniziale); mantenere separazione Updater/Writer, nessuna scrittura cache da Research/Scout, nessun tetto arbitrario alle query, preservazione profondità semantica. Rischi/ipotesi: meno sessioni/fan-out/pre-attese, meno overhead root/artifact, ma Research con contesto/autonomia maggiore e possibile sotto/sovra-delega; richiede test nativi permessi/profondità/modello/background/result. Nessuna garanzia deadline/fallback; il rischio cross-session va chiuso prima. Non è dimostrato che risolva D7 senza esperimento.
- **ResearchRun vs semplificazione agentica:** ResearchRun aggiunge deadline/stato/fallback/allowlist deterministici ma non può imporre risposta finale/checkpoint semantici; i meccanismi nativi coprono già delega, notifica background, follow-up e persistenza artifact. **Raccomandazione minima (ipotesi/next step): non implementare ResearchRun ora; validare prima la semplificazione agentica + igiene esposizione tool**, riservando un eventuale controller/plugin ristretto per deadline-fallback solo se dopo la semplificazione restassero fallimenti operativi misurati. La raccomandazione non è un fatto acquisito.

---

## 8. Piano di validazione sperimentale futuro (dopo approvazione; nessun LLM ora)

1. **Probe deterministici isolati (non-LLM):** autorizzazione/esecuzione cross-session da Research/Scout/Triage/Build/Plan; permesso Research→Scout, background notification, profondità e modello/variante; filtro esposizione tool; verifica assenza scritture cache; nessuna modifica policy senza esito probe.
2. **A/B agentico multi-modello D7:** stesso fixture/runtime 2.6.5 e deadline configurata indipendente dal benchmark; modelli DeepSeek GO default/low, DeepSeek Free, GPT Luna, Big Pickle; confronto attuale vs Research-owns/filtro tool. Misure: contesto/schemi iniziali, completamento/qualità/citazioni/status/limiti, sessioni e Research/Scout, artifact/dimensione, tool call/errori/retry/duplicati, loop fetch, wall, token/reasoning/cache. Nessun tetto fisso al fetch né riduzione arbitraria di profondità.
3. **Test negativi d'integrità su copie isolate:** payload malformati, voci semantiche/Contract-A/B/C non autorizzate, ref/UUID/relazioni/supersedes/trail incoerenti, duplicati, interruzione a metà transazione/apply Writer, recovery/rollback, consenso/chain denial, Triage intatto, `validate_cache` OK. Qualsiasi risparmio che regredisca le garanzie d'integrità è invalido; preservare formato cache e motore transazionale.

---

## 9. Limiti, domande aperte, igiene e invarianti

- **Limiti:** sostituzione modello mock e risposta non agentica; metriche in caratteri e non token reali; percorsi SDK del sandbox prodotto; meccanismo esatto per cui agenti custom prodotto ricevono schemi plugin/extra diretti mentre Build/Plan/Triage no non è un nesso causale isolato; esecuzione reale di `opencode_session_*`/Code Mode/Triage non verificata; DB point-in-time con attività concorrente; nessun test LLM/agentico reale, Windows/TUI/Desktop, durata >2 minuti o cancellazione provider remota verificata.
- **Domande aperte:** il filtro tool nativo è applicabile senza rompere contratti/guardie? La delega nativa Research→Scout è sufficiente e sicura? Il rischio cross-session è bloccabile senza nuovo controller? Quali soglie Go/No-Go per D7 deciderà il Product Owner?
- **Invarianti verificati:** repository Git preesistente invariato — **48 voci, hash status `689cf19219a035af3d8f0e3d4d6b3c70b30352c79b16d27fd73eca7e240fd15a`** (che equivale a **47 voci/hash `764e180f7bda545bd417bc4b099dfcc51ba4a3690a8fcaca407342587790d22b`** rimuovendo il nuovo file non tracciato `docs/M9_14_RESEARCH_CONTROLLER_FEASIBILITY.md`; la cifra 47/764e… del documento M9.14 rappresenta lo stato pre-M9.14); cache `MSFS2024_informations.json` SHA-256 `9e86abc10f8d8a3b6a0d4ab3120eb3d73b1884bf46bc3071f557756abccf05eb`; Triage `custom agent/triage-dump.md` SHA-256 `eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5`; config/agenti globali operativi combaciano con le copie pre-cattura; nessun commit/stage/push/merge/cutover/installazione globale/Browse.
- **Igiene:** sandbox, mock, configurazioni con credenziali sintetiche, `_work`, `__pycache__` generata nel repository sono stati rimossi; restano solo evidenze sanificate in `/tmp/opencode/m9_14_01_review`; nessuna credenziale nei file conservati. Nessuna modifica a ROADMAP o report precedenti.
