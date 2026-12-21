# M9.01 — Analisi delle regressioni e correzioni mirate

**Data:** 19 dicembre 2026  
**Base:** risultati M9 in [`BENCHMARK.md`](BENCHMARK.md) (18 invocazioni esaurite, nessuna nuova invocazione LLM in M9.01)  
**Stato:** correzioni implementate e test deterministici verdi su Linux; **nessun commit/push/merge/cutover**, Windows reale/TUI/Desktop e re-test agentici restano `UNVERIFIED` in attesa di autorizzazione.

## 1. Analisi delle evidenze problematiche

Le cause sotto sono distinte tra **dimostrate** dalle evidenze disponibili, **ipotesi** non ancora provate e **limiti del runtime/provider** non attribuiti automaticamente al prodotto né assunti come transitori. I dati aggregati sono quelli di `BENCHMARK.md`; i conteggi tool/sessione sono quelli registrati nelle famiglie di sessioni M9.

| Caso | Deleghe, tool, errori, tempi | Ultimo stato valido / parziali | Causa dimostrata | Ipotesi / limite residuo | Correzione M9.01 |
|---|---|---|---|---|---|
| Ricerca mirata SDK V2 | 2 sessioni (orchestratore + 1 Scout), 1 spawn, 7 tool ok / 1 errore, 63,2 s; fetch su URL `.htm` errato | Cache consultata; Scout ha inviato `scout-result` `technical-error` con 0 finding; ricaduta onesta `limited` | L'orchestratore non ha chiamato `version_gate`; lo Scout ha tentato un endpoint non configurato invece del servizio deterministico | Ipotesi: il modello ha ricostruito un URL da memoria; nessun errore runtime/provider dimostrato | Prompt agente: `version_gate` primo percorso deterministico per versioni SDK, divieto di selezione manuale/guess degli endpoint; descrizione tool aggiornata; test su endpoint configurati e regole prompt |
| Ricerca complessa `SimConnect.cfg` V2 | 4 sessioni (orchestratore + 3 Scout), 3 spawn, 67 tool ok / 14 errori, 96,4 s, rc1; 2 sessioni terminate con `Session WebSocket closed` | 1 `scout-result` valido (`silent`, docs locali) registrato; altri 2 Scout senza risultato; nessuna risposta finale consolidata | Prompt senza regola esplicita di preservazione/restituzione dei riferimenti parziali quando un figlio viene interrotto; gestione della ricerca ampia non ha chiuso | **Causa radice WebSocket non determinabile** dalle evidenze disponibili; non assunta transitoria del provider. Possibile contributo di fan-out/ricerca ampia; nessun retry automatico né input duplicato | Prompt orchestratore/Research/Updater: riportare `resultRef`/`scout-result` già inviati come evidenza parziale con limiti, mai come ricerca completa, niente retry cieco; test che un risultato parziale resta recuperabile; causa transport aperta |
| Ricerca complessa legacy | 300,1 s timeout, 5 sessioni (root+4 Scout), 4 spawn + 4 follow-up, 137 tool ok / 41 errori; 75 fetch ok / 25 errori fetch / 12 errori websearch / 24 `execute`; 448.634 input non-cache, 6.679.168 cache read | Nessuna risposta finale; un URL ufficiale era stato richiesto due volte | Comportamento modello/istruzioni: fan-out e fetch/search eccessivi, oltre il budget di 300 s; problema intrinseco di ricerca multi-fonte | Possibile variabilità del modello/fonti; non corretto con nuove catene o retry | Regole Scout più strette su URL non indovinati e stop dopo un tentativo fallito; mantenuta libertà semantica per ricerca non-version; nessun intervento architetturale |
| Dump ingestion V2 | 5 sessioni (root, Updater, Triage, 2 Research), 4 spawn, 64 tool ok / 8 errori, 212,6 s, rc1; Fase 0–2 completate; Research chiusi da trasporto/abort | Inventory con 2 candidati + 1 escluso; cache invariata; residui in `runtime/.cache_staging/`; nessun `resultRef` utile | **Difetto prodotto dimostrato:** `{{REPO}}` rendeva lo staging nel runtime gestito invece di `paths.staging`; `declog_chat` non creava la directory padre iniziale | Errori WebSocket/abort di Research non determinabili; possibile instabilità transport/runtime; nessuna modifica cache | `{{STAGING}}` renderizzato da `config.paths.staging`; permesso edit inventory e allowlist shell/read/external ricalcolati sulla directory configurata; utility shaping creano i parent; test standard con checkout rimosso e nessun `runtime/.cache_staging`; prompt parziali |
| Pianificazione V2 | 3 sessioni (orchestratore, Research, Planner), 2 spawn, 43 tool ok / 0 errori, timeout 300,1 s; Research 161 s con 4 finding e `resultRef`, Planner avviato in sequenza e interrotto dopo ~106 s | Versione locale/online verificata da Research; Planner aveva letto progetto e ref ma nessun piano finale | Prelievo/verifica sequenziale prima del Planner + latenza del Planner ha superato il tetto di 300 s; il Planner non era in errore runtime | Ipotesi: delega diretta al Planner o maggior budget può bastare; nessun errore trasporto osservato | Prompt orchestratore: delega diretta a `plan-msfs`, nessuna pre-verifica/Research per conto del Planner, refs già stabiliti; Planner usa `version_gate` primo per versioni |
| Feature flag/health V2 | Diagnostica: 3 sessioni, 23 tool ok / 2 errori, 85,8 s; `E_FEATURE_DISABLED` su `cache_apply_ordinary` | Authority registrata e change-set validato; cache 65 entry invariata; nessun apply | **Difetto prodotto dimostrato:** default conservativo `false` senza comando guidato; l'edit di `engine.json` cambiava l'hash del manifest e rendeva `install-health` non healthy fino a reinstall | — | Default `false` preservato; CLI `config set-feature` atomica con validazione strict; health verifica hash su runtime/agenti/plugin ma tratta `engine.json` come config utente mutabile verificata per schema/coerenza; test toggle on/off/errore/config invalida/tamper runtime |
| Cache lookup e Contract-A | Cache lookup: 10,8 s V2 vs 13,7 s legacy; Contract-A insert/update/multi: parità UUID/claim/status/relazioni, validatore `OK`, V2 −31,8–61% totale prompt | Tutti validati, cache invariata nei casi non mutativi | Nessuna regressione; già positivi | — | Nessuna modifica ai percorsi funzionanti; test di regressione esistenti conservati |

**Operazioni ridondanti e risultati parziali:** il caso legacy complesso ha mostrato il maggiore spreco (fan-out, fetch ripetuti, timeout); in V2 non sono emersi input tool duplicati nelle sessioni, ma due sessioni figlie sono state interrotte e un risultato valido già registrato non è stato trasformato in risposta finale. Il registro artifact del motore conserva i risultati registrati; la correzione M9.01 rende esplicito nelle istruzioni preservarli e restituirli come parziali con limiti. Nessun retry automatico è stato aggiunto.

## 2. Correzioni implementate

1. **Version gate deterministico e localizzazione fonti**
   - Aggiornati i prompt di orchestratore, Updater, Research, Scout e Planner: per task di versione SDK/current-release il primo passo è `version_gate`; nessuna selezione/ricostruzione manuale o guess degli endpoint release-notes/manifest già configurati; per gli altri fatti tecnici resta libera la ricerca semantica.
   - Aggiornata la descrizione del tool `version_gate` nel catalogo unico.
   - Aggiunto test con endpoint configurati e fetch iniettato che verifica l'uso esclusivo degli URL del motore e un test sulle regole dei prompt.
2. **Staging centralizzato e runtime indipendente**
   - Il template Updater usa `{{STAGING}}` per comandi di shaping, inventario, checkpoint e cleanup; l'installer lo sostituisce con `config.paths.staging` (nessun percorso hardcoded) e ricalcola il pattern di permesso edit dell'inventario sulla directory configurata; aggiunti allow di lettura/external directory solo sulla staging configurata.
   - Le utility legacy `declog_chat.py` e `declogger_FS2020_manualonly.py` creano il parent della directory di output prima di scrivere (comportamento invariato se il parent esiste); `split_extracts.py` già lo faceva.
   - Test: installazione standard, rimozione del checkout sorgente, esecuzione delle utility dal solo runtime configurato, file creati in `paths.staging`, nessun `runtime/.cache_staging`, health ancora healthy. Triage resta byte-identico.
3. **Feature flag e health**
   - Nuova funzione `config.set_feature_flag` e comando canonico:
     `python -m msfs_engine config set-feature <feature> on|off --config <engine.json>`
     (accetta anche `true/false`, `enable/disable`; rifiuta feature sconosciute/valori invalidi; preserva paths/SDK/runtime e sostituisce atomicamente solo dopo validazione strict).
   - `install-health` continua a verificare con hash runtime, agenti e plugin; il componente `config` è verificato tramite schema, risoluzione percorsi e coerenza, quindi un toggle legittimo di feature non è un errore di hash, mentre config malformata o runtime manomesso falliscono ancora.
   - Default conservativo delle feature invariato (`false`).
   - Documentazione aggiornata in `INSTALL.md` e `README.md`.
4. **Risultati parziali e ricerca**
   - Istruzioni esplicite per orchestratore, Research, Scout e Updater: in caso di interruzione/errore di un figlio, recuperare e riportare `resultRef`/`scout-result` già prodotti come parziali con limiti espliciti, senza presentarli come completi e senza retry indiscriminati; nessun retry automatico introdotto.
   - Test che un risultato parziale registrato resta recuperabile dal registro senza mutare la cache.
5. **Pianificazione**
   - Prompt orchestratore: delega diretta a `plan-msfs`, nessuna pre-verifica `version_gate`/Research per conto del Planner e nessuna fase sequenziale ridondante prima della delega.
6. **Nessuna modifica** a formato cache, Triage, struttura architetturale, dipendenze o configurazione globale; nessun commit/push M9/M9.01.

## 3. Test ed esiti

Comandi ripetibili (Linux):

```sh
python3 -B -m unittest discover -s tests -v
node --test plugin/msfs-cache/tests/runtime.test.mjs
```

- Nuovo file `tests/test_m9_01_corrections.py`: **5 test** mirati su endpoint version gate configurati, regole prompt/partial result, staging da checkout rimosso senza `runtime/.cache_staging`, toggle feature + health/tamper/invalid config, artifact parziale recuperabile.
- Suite completa: **150 test Python + 11 test Node OK** (erano 145+11 in M9).
- Verifiche invarianti: cache operativa `55455c412cfa002043d90a4f2066cb74325402df`, identica alla fixture; `validate_cache.py` `OK`; Triage SHA-256 `eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5`.
- Nessuna nuova invocazione LLM eseguita; il limite di 18 invocazioni M9 resta esaurito.

## 4. Piano minimo di re-test agentico (in attesa di autorizzazione)

Nessun re-test verrà avviato automaticamente. Proposta minima, limitata ai soli casi falliti/coinvolti dalle correzioni, senza ripetere i casi già superati:

| Re-test | Run V2 | Timeout | Verifica attesa | Stima consumo (da M9, non garantita) |
|---|---:|---:|---|---|
| Versione SDK mirata | 1 | 120 s | Chiama `version_gate` senza Scout/manual fetch; risposta 1.8.2 coerente o limite strutturato | ~34k input non-cache, ~149k cache read, ~3k output/reasoning, ~1 min |
| Ricerca complessa `SimConnect.cfg` | 1 | 300 s | Nessun URL indovinato/duplicato; risultati parziali con `resultRef` e limiti se una sessione si interrompe; esito onesto | ~117k input non-cache, ~561k cache read, ~13k output/reasoning, ~1,5–5 min |
| Dump ingestion | 1 | 300 s | Shaping/inventario in `paths.staging`, nessun `runtime/.cache_staging`, cleanup, esito completo o limite parziale onesto | ~135k input non-cache, ~1,51M cache read, ~19k output/reasoning, ~3,5 min |
| Pianificazione | 1 | 300 s | Delega diretta al Planner, nessuna pre-verifica sequenziale, piano finale con fonti/limiti | ~73k input non-cache, ~516k cache read, ~25k output/reasoning, ~2–5 min |

**Stima complessiva massima:** 4 invocazioni V2, tetto ~15–20 minuti, ~0,36M input non-cache, ~2,73M cache read, ~38k output, ~33k reasoning (stime basate sui run M9; il consumo reale può variare; nessuna quota provider residua è esposta). Condizioni di arresto: errore auth/quota, 3 timeout consecutivi, divieto di retry automatico; ogni fallimento viene riportato anche se sfavorevole. In alternativa il Product Owner può autorizzare solo un sottoinsieme (es. dump + pianificazione + versione) o mantenere il fermo.

## 5. Stato Git e integrità

- HEAD `da46fed` (commit locali M8/M8.01; nessun push/merge).
- Modifiche M9.01 non committate: prompt agenti (`custom agent/`), `msfs_engine/{cli,config,installer,tooling}.py`, `utilities/{declog_chat,declogger_FS2020_manualonly}.py`, `INSTALL.md`, `README.md`, `docs/ROADMAP.md`, nuovo `docs/M9_01_CORRECTIONS.md`, nuovo `tests/test_m9_01_corrections.py`; `docs/BENCHMARK.md` conservato senza modificare i risultati M9.
- Cache operativa invariata (`55455c412cfa002043d90a4f2066cb74325402df`, identica alla fixture); nessuna installazione globale; nessun cutover; Triage invariato.
