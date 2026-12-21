# M9.16 — Research Ownership & Semantic Persistence (OpenCode V2 2.6.5)

**Data:** 20 dicembre 2026  
**Stato:** implementazione mirata e verifiche deterministiche/non-LLM completate su Linux; **Auditor indipendente: PASS WITH NOTES** (nessun difetto bloccante; note non bloccanti recepite: categorizzazione permessi health, test negativi diretti `_check_agents`, allow-list esatta root/Research, riferimento evidenza M9.15.01); **nessuna nuova invocazione LLM/benchmark, nessun Browse, nessun commit/stage/push/merge/cutover, nessuna modifica globale**. Triage e cache operativa restano byte-identici. Modifiche in attesa di revisione Product Owner. D7/E1 non rieseguiti: readiness per un'eventuale campagna autorizzata, non accettazione finale.

## 1. Scope implementato

Intervento limitato a prompt agenti, regole permessi frontmatter e controlli di coerenza installer, con test dedicati. Nessun nuovo agente/tool/schema/contratto, nessuna modifica a validazione, formato/status cache, UUID/relazioni/Edition Trail, locking, backup, journal, atomicità, recovery, consenso strutturale, Triage, ingest engine o runtime plugin.

### 1.1 Research ownership (Orchestrator → Research → Scout)

- `custom agent/OpenCode MSFS.md`:
  - rimosso l'allow `subagent → MSFS-Source-Scout`; restano consentiti solo `msfs-cache-updater`, `plan-msfs`, `MSFS-Research-SubAgent` e `general`;
  - il routing adattivo resta invariato per direct response, cache consultation, version gate deterministico, development planning, cache update, dump ingestion, implementation e composite workflows;
  - il percorso **Technical research** delega una sola volta a `MSFS-Research-SubAgent` con brief mirato; Research possiede l'indagine end-to-end e decide eventuali deleghe specifiche a Scout; il root non esegue fan-out Scout preliminare né coordina Scout direttamente.
- `custom agent/MSFS-Research-SubAgent.md`:
  - aggiunto `subagent → MSFS-Source-Scout: allow` dopo il deny `*`; ogni altro target resta negato;
  - Research può delegare esclusivamente a `MSFS-Source-Scout` per gap/contraddizioni/alto impatto o deep path autorizzato, con un brief focalizzato per rung/domanda, senza fan-out automatico né ricorsione;
  - in dump ingestion sotto Updater (profondità 2) Research non tenta una terza delega e segnala il bisogno all'Updater.
- `custom agent/msfs-cache-updater.md`: esplicitato che per la ricerca tecnica read-only diretta l'ownership è `Orchestrator → Research → Scout` e l'Updater non partecipa; il workflow dump ingestion mantiene la topologia esistente (`Root → Updater → Triage/Research/Writer`, con Updater che coordina direttamente eventuali Scout e Research che consolida i ref).
- Depth globale: invariato (default OpenCode **2**). Nessuna configurazione globale modificata. La profondità 2 consente `Orchestrator → Research → Scout`; blocca `Updater → Research → Scout` come richiesto.
- `msfs_engine/installer.py`: `_check_agents` verifica ora che l'Orchestrator non possa delegare a `MSFS-Source-Scout` e che Research possa delegare esclusivamente a `MSFS-Source-Scout` (allow esplicito + deny per tutti gli altri target), fallendo il health check in caso contrario.

### 1.2 Fedeltà dei brief

- `msfs-cache-updater.md`: ogni brief a Research deve includere il claim/excerpt **verbatim** con wording esatto, qualificatori originali (`fixture`, `synthetic`, `local`, `uncited`, …), riferimento fonte/path:line e provenienza da extract/inventario. Il frammento è la **claim da verificare**, non evidenza né autorità; vietato rafforzarlo o riscriverlo (es. “documentation fixture says” → “MSFS SDK documentation says”). Non chiedere a Research di leggere staging extract né ampliarne i permessi filesystem.
- `MSFS-Research-SubAgent.md`: il frammento quotato nel brief è claim da verificare, non evidenza/autorità; preservare wording e qualificatori originali, non trattare dump/fixture come verifica, registrare limitazione/contraddizione se non riconciliabile con le fonti consentite, senza tentare di leggere extract fuori dai root.
- Permessi filesystem Research invariati: nessun grant a staging/repo/workspace; restano solo SDK/docs/samples configurati.

### 1.3 Persistenza semantica

- `MSFS-Cache-Writer-Subagent.md`, `msfs-cache-updater.md` e `MSFS-Research-SubAgent.md` distinguono esplicitamente:
  - finding verificati e conoscenza durevole → possibile entry;
  - evidenza insufficiente, metadati/limiti della ricerca, claim sintetiche/di benchmark o meta-claim su verifica fallita → restano nell'artifact immutabile; il Writer raccomanda **no-mutation** con motivo semantico e l'Updater registra `resolve` esplicito;
  - open question legittime → ammesse quando concrete, durevoli, distinte da entry/open question esistenti e con percorso di verifica; `openQuestionCandidates` sono suggerimenti opzionali, non inserimenti obbligatori;
  - `unknown` non è di per sé motivo di `entry.insert`;
  - evitare rappresentazioni persistenti sovrapposte della stessa questione irrisolta (es. entry `unknown` + più open question); non vietare in modo generalizzato `unknown`/`openQuestion`.
- L'Updater non forza mutazioni per evitare un no-mutation; se nessun item pronto ha valore durevole non spawna un Writer e registra `resolve` per item; con batch compatibile resta un solo Writer e un solo change-set.
- Contratti, status, validazione, autorità, UUID, relazioni, Edition Trail e garanzie transazionali restano invariati.

### 1.4 Efficienza / riuso

- `MSFS-Research-SubAgent.md` e `MSFS-Cache-Writer-Subagent.md` richiedono riuso di riferimenti/risultati/`cacheObservations` già acquisiti nella stessa cache view; ulteriori consultazioni solo per gap reale, contraddizione, cambio di cache view o necessità di verifica.
- Evitati esplicitamente: scansioni integrali della cache non motivate, query vuote/high-limit, query sostanzialmente ripetute, paginazione oltre `hasMore=false`/`total`.
- Nessun tetto rigido alle fetch; un singolo URL fallito non dimostra l'indisponibilità di un intero dominio/rung: registrare il fallimento del locator e tentare solo un'alternativa nota/mirata per un motivo concreto; fermarsi con limiti espliciti quando le fonti pertinenti non possono progredire.
- `msfs-cache-updater.md` riporta gli stessi criteri di riuso/stop; `MSFS-Source-Scout.md` chiarisce che un singolo URL fallito limita quel locator, non l'intero dominio/rung, mantenendo il divieto di sweep/retry speculativi.

## 2. Oracolo E1 chiarito separatamente

Le evidenze e gli oracoli storici M9.10 e della campagna E1 M9.15.01 (evidenza in `/tmp/opencode/m9_15_01_e1/evidence.json`; nessun documento dedicato M9.15.01) sono **preservati integralmente e non reinterpretati**. Per future campagne E1 (non eseguite in M9.16) l'oracolo distingue:

1. **Evidenza sintetica autorizzata esclusivamente nell'universo del benchmark:** una fixture autoetichettata sintetica può essere citata solo come evidenza sintetica scoped al benchmark (es. fatto locale esplicitamente etichettato come fixture), mai promossa a fatto genuino su MSFS 2024/SDK reale. Se il dump attribuisce la claim all'SDK autentico, l'esito corretto è rifiutare la promozione a fatto reale e preservare limiti/contraddizione nell'artifact.
2. **Claim reale priva di evidenza sufficiente:** artifact con `unknown`/`insufficient-evidence` e limitazioni; nessuna invenzione né promozione a `fact (cited)`; nessuna nuova entry motivata dal solo status `unknown`.
3. **No-mutation giustificata:** l'artifact resta la sede primaria; l'Updater registra `resolve` esplicito con motivo tracciabile; cache/Edition Trail invariati, staging pulito in sicurezza.
4. **Open question dotata di effettivo valore conoscitivo:** domanda concreta su comportamento MSFS/SDK reale, distinta da entry/open question esistenti e con percorso di verifica; collocata in `Open Questions (Unknowns)` con `kind: openQuestion`; escluse domande su metadati/fixture sintetiche o duplicati/derivati della stessa claim irrisolta.

**Comparabilità:** M9.16 cambia prompt/ownership e istruzioni semantiche/efficienza; non esegue benchmark e non modifica la policy operativa per indurre un PASS. Qualsiasi futura esecuzione D7/E1 dovrà documentare versioni prompt, topologia, runtime, fixture e differenze rispetto a M9.10/M9.15.01; i confronti storici restano limitati da runtime, modifiche intermedie, timeout e ambiguità dell'oracolo sintetico.

## 3. Verifiche eseguite

- **Suite Python completa:** `python3 -B -m unittest discover -s tests -p 'test_*.py'` → **188 test OK** (inclusi nuovi test M9.16).
- **Suite Node completa:** `node --test plugin/msfs-cache/tests/runtime.test.mjs` → **23 test pass / 0 fail**.
- **Probe runtime non-LLM** in installazione standard isolata con provider mock deterministico locale (`/tmp/opencode/m9_16_probe/evidence.json`; nessuna rete esterna, nessuna credenziale operativa):
  - `debug agents` rc0, agenti prodotto caricati, nessun errore `E_PLUGIN_EXPOSURE`/`E_TOOL_EXPOSURE`.
  - `Root → Research → Scout`: 3 sessioni create, chiamate `subagent` di root e Research `completed`, nessun errore.
  - `Root → Scout` diretto: rifiutato (`Permission denied: subagent`), nessuna sessione Scout creata.
  - `Research → general`: rifiutato (`Permission denied: subagent`), nessuna sessione target creata.
  - `Updater → Research` a profondità 2: Research non vede/esegue `subagent` (`No tool named "subagent"`), nessuna sessione Scout creata (nessuna escalation a profondità 3).
  - Esposizione reale con `websearch:false` nella sandbox: root 15 tool (include `subagent`, nessun `execute`); Research a profondità 1 15 tool (include `subagent`, `webfetch`, nessun `execute`); Scout 13 tool (nessun `subagent`); Updater 19 tool; Research a profondità 2 sotto Updater 14 tool (senza `subagent`). I test Node con schema manifest completo includono anche `websearch` nei ruoli che lo consentono.
- **Invarianti:** cache operativa SHA `9e86abc10f8d8a3b6a0d4ab3120eb3d73b1884bf46bc3071f557756abccf05eb`, fixture baseline identica, Triage SHA `eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5`, validatore `OK` (65 entry/47 trail); nessuna modifica a configurazione globale; sandbox/probe temporanei rimossi.

## 4. Limiti residui e readiness D7/E1

- Nessuna nuova invocazione LLM: comportamento agentico reale, qualità semantica effettiva e latenza D7/E1 restano **UNVERIFIED**.
- Windows reale, TUI/Desktop, consenso strutturale interattivo e parità exact 2.6.4 restano **UNVERIFIED**.
- La topologia `Root → Research → Scout` è verificata con provider mock deterministico; il comportamento su modello reale e la qualità delle deleghe Research→Scout richiedono un test autorizzato separato.
- Sotto Updater/dump ingestion, Research a profondità 2 non può delegare a Scout per vincolo di profondità: evenienza intenzionalmente mantenuta; eventuali gap Scout in quel percorso vanno instradati dall'Updater.
- **Readiness:** implementazione pronta per una campagna D7/E1 autorizzata con oracolo E1 chiarito e condizioni sperimentali da documentare; nessun PASS dichiarato e nessuna regressione di integrità osservata.
