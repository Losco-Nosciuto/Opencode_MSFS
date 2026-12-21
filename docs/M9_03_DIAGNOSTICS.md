# M9.03 — Focused Runtime Diagnostics & Path Correction

**Data:** 19 dicembre 2026  
**Stato:** correzione deterministica percorsi e persistenza progressiva implementate e testate su Linux; **nessuna nuova invocazione LLM** (nessuna campagna benchmark), nessun commit/push/merge/cutover, nessuna modifica alla cache operativa né installazione globale. I report M9 (`BENCHMARK.md`), M9.01 (`M9_01_CORRECTIONS.md`) e M9.02 (`M9_02_REGRESSION.md`) sono preservati senza modifiche.

## 1. Correzione deterministica dei percorsi

### Causa dimostrata
In M9.02 l'Updater aveva renderizzato `{{STAGING}}\extracts\<stem>_declog.txt` lasciando il backslash letterale prima di `<stem>` su Linux: il renderer consumava i segmenti di path solo se non contenevano `<`/`>`, quindi il separatore precedente a `<stem>` restava nella stringa e produceva il file `extracts\dump_declog.txt` (backslash nel nome) invece di `extracts/dump_declog.txt`. Un Research riceveva poi `File not found` sul path corretto ricostruito con `/`.

### Correzioni
- **Renderer placeholder** (`msfs_engine/installer.py`): il pattern dei placeholder (`{{REPO}}`, `{{SDK}}`, `{{STAGING}}`) ora accetta separatori `/` o `\` e segmenti con token template `<...>`; normalizza tutti i separatori al platform selezionato (`/` POSIX, `\` Windows) e non lascia backslash prima di `<stem>` o di altri segmenti.
- **Prompt Updater**: tutti i comandi di shaping usano `{{STAGING}}\extracts\<stem>_declog.txt` e `{{STAGING}}\inventory\<stem>_inventory.json`; aggiunta la regola di handoff: usare i percorsi assoluti effettivamente restituiti/stampati dalle utility per input successivi e handoff a Triage/Research/Writer, senza ricostruire directory+basename o cambiare separatori; su errore di utility o path mancante riportare il path/errore esatto e fermarsi.
- **Utility legacy**: `declog_chat.py` e `declogger_FS2020_manualonly.py` creano il parent di output; `split_extracts.py` già lo faceva; il loro comportamento su transform/CLI resta invariato.
- **Triage** resta byte-identico (`eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5`).
- **Verifiche sistematiche aggiunte** (`tests/test_m9_03_corrections.py`):
  - rendering di `{{REPO}}`, `{{SDK}}`, `{{STAGING}}` con `<stem>`, `*`, backtick/virgolette/punteggiatura, spazi e Unicode;
  - separatori POSIX e Windows simulati (`platform_name=nt`);
  - test end-to-end deterministico in installazione standard con checkout sorgente rimosso e percorsi config/data con spazi/Unicode: parsing dei comandi renderizzati, esecuzione reale di `declog_chat.py` e `split_extracts.py` dal solo runtime, verifica del path restituito dalla utility, risoluzione di `cord_extract_01.md`, assenza di nomi con backslash, staging in `paths.staging`, snapshot runtime invariato e health `healthy`.

## 2. Diagnostica Research/Scout: evidenze disponibili

Le evidenze disponibili sono i dati aggregati e di sessione già registrati nei report M9/M9.01/M9.02 (le sandbox temporanee con i DB sono state rimosse dopo i rispettivi cicli). Distinzione tra cause dimostrate e ipotesi/limiti:

| Evidenza | M9 `complex_research_v2` | M9.02 `complex_research_v2` | M9.02 `dump_ingestion_v2` |
|---|---|---|---|
| Concorrenza effettiva | 3 Scout paralleli (3 spawn); wall figli ~51–54 s; 2 chiusi `WebSocket`, 1 `scout-result` `silent` | 3 Scout paralleli nello stesso step (3 spawn); wall figli ~147,0 s ciascuno; **tutti e 3** chiusi `WebSocket` | 2 Research paralleli (avvio a 14 ms di distanza), wall ~203,4 s ciascuno fino al timeout; nessun WebSocket |
| Stato genitore/figli | Root 96,4 s rc1; nessuna risposta finale consolidata | Root 180,28 s rc1; 4 chiamate `subagent` (3 spawn + 1 follow-up di sigillazione), nessuna risposta finale | Root/Updater/Research interrotti a 300 s (`Step interrupted`/aborted); cache invariata |
| Timeout/cancellazioni | Nessun timeout del harness (96<300); chiusure `provider.transport` sui figli | Nessun timeout (180<300); 3 errori figli `provider.transport: Session WebSocket closed` | Timeout harness a 300 s; 4 errori `aborted` da kill del process group |
| Errore runtime/provider | 2 `Session WebSocket closed` | 3/3 `Session WebSocket closed`; nessun dettaglio di close code/HTTP/network nei log disponibili | Solo errori tool web/read/validate e abort da timeout |
| Tool call / frequenza | 67 ok / 14 err totali; fetch ripetuti | 112 ok / 18 err: 57 `webfetch` ok, 12 errori fetch, 6 errori websearch; SDK 11 glob/12 grep/26 read; official 16 fetch; community 41 fetch | 145 ok / 8 err; Research m1 e m2 hanno eseguito molti loop cache/evidence/read/glob/grep (~203 s) |
| Output/dimensioni | 7.682 output, 4.887 reasoning; token famiglia 117.416 input non-cache + 560.640 cache read | 11.562 output, 15.180 reasoning; token famiglia 317.016 input non-cache + 2.498.432 cache read; 3 risposte figlio ~3,2–3,6k output ciascuna | 17.023 output, 24.460 reasoning; token famiglia 181.035 input + 1.904.128 cache read; m1 6.197 output, m2 6.563 output |
| Budget | Prompt ~3 Scout baseline non vincolante; niente cap hard | Prompt ~3 Scout baseline; community ha fatto 41 fetch, official 16; nessun cap o stop enforced | Due Research fino a 203 s; nessun `resultSubmit`; timeout ha interrotto prima della conclusione |
| Ultimo risultato persistito | 1 `scout-result` `silent` registrato (`resultRef` valido) | **Nessun `resultSubmit`/artifact**: lo Scout official aveva prodotto testo di findings nella sessione, ma non sigillato; il follow-up non ha prodotto `resultRef` | Evidence parziali registrate da m1 (4 `evidence_register`) e m2 (1 `evidence_register`), **nessun `resultRef`**; inventory scritto in user staging |

**Cause dimostrate:** (a) i figli non hanno chiamato `result_submit` prima dell'interruzione; (b) nel caso M9.02 il 100% degli Scout paralleli è terminato con `Session WebSocket closed`; (c) il dump non ha rispettato il budget di 300 s per loop/latenza dei Research; (d) il bug di rendering del backslash ha causato un errore di lettura nel dump M9.02.

**Ipotesi/limiti non dimostrati:** i log disponibili riportano solo `provider.transport: Session WebSocket closed` senza close code, stato HTTP, latenza o stack; non è possibile stabilire se la causa sia il runtime OpenCode, il layer WebSocket/rete/proxy o il provider upstream. **Non viene attribuita automaticamente al provider né assunta transitoria.** La coincidenza con il fan-out parallelo (3/3 chiusi) è un'associazione osservata, non una causalità dimostrata; non è stata introdotta alcuna policy sequenziale obbligatoria. Il volume eccessivo di fetch/osservazioni è un problema distinto di comportamento del modello/istruzioni.

### Prova diagnostica minima proposta (non eseguita)

Richiede autorizzazione esplicita del Product Owner; nessuna nuova invocazione agentica in M9.03. In ordine vincolante:

1. **D1 — singolo Scout isolato, rung locale senza rete**: un solo `MSFS-Source-Scout` (nessun altro figlio, nessun fan-out) con brief read-only su `sdk-sources` e fixture locale sintetica, timeout 180 s; osservare avvio/fine sessione, tool call, `result_submit`, eventuale chiusura `WebSocket`, log OpenCode a livello debug/trace e stato DB. Atteso: `result_submit` sigillato e nessuna chiusura trasporto.
2. **D2 — singolo Scout isolato, rung `official-remote`**: solo dopo D1 pulito, un solo Scout con una singola fonte ufficiale nota e un solo fetch, timeout 300 s; verificare se `Session WebSocket closed` compare anche senza concorrenza e senza fan-out.
3. **D3 — confronto sequenziale vs parallelo**: solo dopo D1/D2, confrontare a parità di brief e fixture 2 Scout sequenziali vs 2 paralleli, raccogliendo timestamp, close code/log, tool count, output e ultimo artifact persistito. Se D1/D2 falliscono, fermarsi e analizzare log/trasporto senza avanzare al confronto.

Nessuna modifica alla politica di delega verrà applicata prima degli esiti; eventuali correzioni saranno limitate alla causa dimostrata.

## 3. Persistenza progressiva e contenuti lunghi

### Perché le sessioni interrotte non avevano `resultRef`
- Research/Scout invocavano `result_submit` solo a fine ricerca; nessun salvataggio intermedio significativo.
- Lo schema `scout-result` rifiutava `findings` con `outcome != findings`, quindi un parziale verificato non poteva essere sigillato come `incomplete` onesto.
- Non esisteva un modo per il genitore di scoprire un risultato già persistito conoscendo solo il `requestRef` del brief: `result_get` accettava solo `resultId`; se il figlio veniva interrotto prima di comunicare il ref, il risultato non era recuperabile dal genitore.
- `evidence_register` aveva già salvato alcune fonti (m1/m2 nel dump), ma non claim/status/limitations strutturati; non equivale a un `research-result`/`scout-result`.

### Correzioni implementate
- **Schema `scout-result`**: `outcome: "incomplete"` può ora trasportare `findings` verificati già raccolti con `limitations` esplicite; resta distinto da `findings` completo e continua a rifiutare findings per `technical-error`/`experiment-failed`/`silent`/`source-unavailable`. Nessun nuovo campo cache.
- **Registro risultati**: nuovo metodo read-only `ArtifactRegistry.find_results_by_request_ref(requestRef)` che verifica l'integrità di ogni envelope e restituisce riepiloghi ordinati (`resultRef`, contract, outcome, findingCount, limitations, sealedAt, payloadSha256) senza ricostruire nulla.
- **Tool `result_get`**: accetta `resultId` (comportamento invariato, `full=true` per envelope integrale) **oppure** `requestRef` per scoprire i risultati persistiti di quel brief; schema retrocompatibile.
- **Prompt**: Research/Scout devono sigillare un lotto significativo di findings verificati prima di esplorazioni opzionali lunghe — non a ogni tool call — con `requestRef` stabile e `limitations` esplicite; il genitore/Updater/Orchestratore, su interruzione/errore di un figlio, interroga `result_get` con il `requestRef` esatto per recuperare i risultati parziali come tali, mai come completi, e senza retry ciechi. Writer non tratta un `incomplete` come evidenza completa. Vietata la ricostruzione di testo troncato.
- **Contenuti lunghi**: verificato con test deterministico che un claim di **9.541 caratteri** e uno snippet di **5.978 caratteri** (Unicode incluso, ben oltre il precedente limite di 2.000 caratteri per linea di `read`/`grep`) sono sigillati, hashati e restituiti **byte-identici** sia da `tooling.call_tool` sia dal percorso CLI `tool-call result_get` con `full=true`, senza troncamento; `result_get` per `requestRef` restituisce solo il riepilogo e richiede poi il `resultId` esatto per il contenuto integrale. In caso di output troncato dal client, i prompt impongono di non ricostruire il testo.

## 4. Test ed esiti

- Nuovo `tests/test_m9_03_corrections.py`: **4 test** (placeholder/sepatatori/spazi/Unicode; preprocessing dump end-to-end in installazione standard senza checkout; persistenza parziale `incomplete` + lookup per `requestRef` + contenuti lunghi; regole prompt/handoff).
- Suite completa: **154 test Python + 11 test Node OK** (erano 150+11 in M9.02).
- Cache operativa invariata `55455c412cfa002043d90a4f2066cb74325402df` = fixture; validatore `OK`; Triage invariato.
- Nessuna nuova invocazione LLM; i risultati M9/M9.02 restano quelli originali.

## 5. Stato, limiti e prossimi passi

- **WebSocket/Research/Scout**: causa radice ancora non determinata; serve la prova diagnostica minima D1→D2→D3 con log/strumentazione; nessuna policy sequenziale automatica, nessun retry automatico.
- **Dump ingestion**: il timeout/loop dei Research resta un limite distinto dalla correzione dei percorsi; il rendering del backslash è ora coperto da test deterministico, ma non è stato ri-eseguito agenticamente (richiede autorizzazione separata).
- **Raccomandazione Go/No-Go**: invariata rispetto a M9.02 — **NO-GO al cutover completo Linux e alla release multipiattaforma; GO condizionato a pilota locale ristretto** (lookup, `version_gate` SDK, Contract-A ordinari, pianificazione diretta); ricerca complessa/Scout e dump ingestion restano esclusi finché trasporto/loop non sono risolti e verificati.
- Stato Git: modifiche M9/M9.01/M9.03 non committate; nessun commit/push/merge/cutover; nessuna installazione globale.
