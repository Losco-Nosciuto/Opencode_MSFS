# M9.02 — Targeted Regression Re-test

**Data:** 19 dicembre 2026  
**Ambito:** quattro invocazioni LLM V2 aggiuntive autorizzate (nessuna ripetizione legacy o di casi già superati; nessun retry automatico).  
**Baseline di confronto:** risultati M9 originali in [`BENCHMARK.md`](BENCHMARK.md), preservato integralmente; correzioni M9.01 in [`M9_01_CORRECTIONS.md`](M9_01_CORRECTIONS.md).  
**Esito sintetico:** **2 casi su 4 completati** (versione SDK e pianificazione), **1 caso su 4 incompleto per errore di trasporto** (ricerca complessa), **1 caso su 4 in timeout** (dump ingestion). **GO condizionato ampliato solo per pilota locale ristretto; NO-GO al cutover completo Linux e alla release multipiattaforma.**

## 1. Condizioni, fixture e preflight

- Stesso modello/runtime/fixture/timeout di M9: `opencode-go/deepseek-v4.1-flash`, OpenCode V2 2.6.4 Linux, Python 3.14.10; SDK/progetto/dump sintetici M9 identici; cache baseline `9e86abc10f8d8a3b6a0d4ab3120eb3d73b1884bf46bc3071f557756abccf05eb` (blob operativo `55455c412cfa002043d90a4f2066cb74325402df`); timeout 300 s per ciascun caso; nessun retry automatico; credenziali solo in XDG temporanea.
- Installazione V2 standard aggiornata con le modifiche M9.01 (HEAD locale `da46fed` + correzioni M9.01 non committate), XDG isolata per run; nessuna configurazione globale modificata.
- Preflight verificato su tutti i run: installazione `standard` riuscita; `install-health` **healthy** prima dell'esecuzione; `updater` renderizzato con `paths.staging` configurato, senza `.cache_staging` legacy; nessuna `runtime/.cache_staging`; snapshot hash del runtime salvato prima/dopo.
- Per il dump ingestion: feature flag abilitati esclusivamente nella config isolata tramite il nuovo comando M9.01 (`config set-feature cache_apply_ordinary on` e `cache_apply_structural on`); **nessuna reinstallazione** e `install-health` nuovamente verificato **healthy** dopo i toggle. Per gli altri tre run feature flag lasciati ai default conservativi `false`.
- Nessun errore di autenticazione o quota; tutte e sole le quattro invocazioni autorizzate sono state eseguite. I dati sono stati raccolti dai database SQLite isolati, dal filesystem della sandbox e dai validatori; `cost=0` e `cache_write=0` non sono interpretati come costo nullo.

## 2. Risultati e confronto per caso

### 2.1 Ricerca versione SDK mirata

| Versione | Esito | Wall s | Sessioni (spawn) | Input | Cache read | Totale prompt | Output | Reasoning | Tool ok/err |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| Legacy M9 | Completato, 1.8.2 corretta | 6,3 | 1 (0) | 21.708 | 17.408 | 39.116 | 252 | 359 | 1/0 |
| V2 M9 | `limited` per URL errato | 63,2 | 2 (1) | 33.892 | 148.736 | 182.628 | 2.686 | 4.923 | 7/1 |
| **V2 M9.02** | **Completato, 1.8.2 corretta** | **8,23** | **1 (0)** | **18.031** | **14.592** | **32.623** | **243** | **119** | **1/0** |

- **Qualità:** `version_gate` chiamato direttamente (unico tool), nessuno Scout, nessun fetch manuale/ridondante, nessun errore; `versionGateRef` `vg_de1fabf0507cd4acb4cb047a`, locale 1.7.3 < online 1.8.2 (`right_newer`), risposta completa e onesta. Cache e progetto invariati.
- **Confronto:** vs V2 M9 wall −87,0%, totale prompt −82,1%, tool 1 vs 7+1 errore, esito completo vs `limited`; vs legacy M9 wall +30,6% (8,2 s vs 6,3 s) ma totale prompt −16,6% e reasoning −66,9%. Correzione M9.01 **validata**.

### 2.2 Ricerca complessa `SimConnect.cfg`

| Versione | Esito | Wall s | Sessioni (spawn) | Input | Cache read | Totale prompt | Output | Reasoning | Tool ok/err |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| Legacy M9 | Timeout 300 s | 300,1 | 5 (4) | 448.634 | 6.679.168 | 7.127.802 | 22.883 | 33.347 | 137/41 |
| V2 M9 | rc1, incompleto | 96,4 | 4 (3) | 117.416 | 560.640 | 678.056 | 7.682 | 4.887 | 67/14 |
| **V2 M9.02** | **rc1, errore di trasporto, incompleto** | **180,28** | **4 (3)** | **317.016** | **2.498.432** | **2.815.448** | **11.562** | **15.180** | **112/18** |

- **Deleghe/tool:** orchestratore → 3 Scout paralleli (`sdk-sources`, `official-remote`, `community`) + 1 follow-up verso lo Scout official per chiedergli di sigillare il risultato. Tool: 57 `webfetch` completati, 12 errori `webfetch`, 6 errori `websearch`, più glob/grep/read; nessun `result_submit`.
- **Errore residuo:** **tutte e 3 le sessioni Scout** terminate con `Session WebSocket closed` (`provider.transport`). Lo Scout official aveva prodotto testo di findings dettagliato nella sessione, ma **non ha prodotto alcun `resultRef`/artifact sigillato**; il parent non ha restituito una risposta finale consolidata. Nessun risultato parziale è stato propagato come tale.
- **Qualità:** nessuna risposta completa né parziale strutturata restituita al richiedente; non è possibile considerare dimostrata la resilienza M9.01 in questo caso perché non esisteva un `resultRef` già inviato da preservare. Rispetto a V2 M9: wall +87,0%, totale prompt +315,2%, tool 112/18 vs 67/14, e nessun artifact (M9 V2 aveva 1 `scout-result` `silent`). Rispetto a legacy resta meno costosa in token (−60,5% totale prompt) ma entrambe falliscono.
- **Causa:** l'errore di trasporto resta la causa immediata dimostrata; la causa radice (runtime/provider) **non è determinabile** dalle evidenze disponibili e non va assunta come transitoria. Restano inoltre fan-out e fetch eccessivi dello Scout community (41 fetch completati) e dello Scout official (16), non contenuti dalle istruzioni. **Nessuna correzione architetturale o retry aggiunta.**

### 2.3 Dump ingestion

| Versione | Esito | Wall s | Sessioni (spawn) | Input | Cache read | Totale prompt | Output | Reasoning | Tool ok/err |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| Legacy M9 | Completato e validato | 135,2 | 2 (1) | 91.269 | 1.263.104 | 1.354.373 | 8.095 | 10.183 | 57/2 |
| V2 M9 | rc1, incompleto | 212,6 | 5 (4) | 134.592 | 1.506.878 | 1.641.470 | 8.065 | 10.505 | 64/8 |
| **V2 M9.02** | **Timeout 300 s, incompleto** | **300,11** | **5 (4)** | **181.035** | **1.904.128** | **2.085.163** | **17.023** | **24.460** | **145/8** |

- **Verifiche M9.01:** feature flag attivati via CLI senza reinstall e health **healthy** prima/dopo; staging **centralizzato** in `<run>/xdg-config/opencode/msfs-cache/user/staging/`; snapshot runtime **invariato** (0 file aggiunti/modificati/rimossi), nessuna `runtime/.cache_staging`; cache invariata e validatore `OK`; dump grezzo e progetto intatti. Fase 0–2 completate (declog, split, Triage, inventory con 2 candidati + off-topic escluso) e due Research avviati.
- **Errore/residuo:** il declog ha creato il file `extracts\dump_declog.txt` con backslash letterale nel nome (bug residuo di rendering del placeholder adiacente a `<stem>` su Linux, non coperto dal test M9.01); lo split ha funzionato ma un Research ha ricevuto `File not found` sul path atteso `extracts/dump_declog.txt`. I due Research (m1 e m2) hanno eseguito ~203 s ciascuno con molti lookup/evidence/glob/grep/read e errori websearch/webfetch, senza inviare alcun `result_submit`; root/Updater/Research sono stati interrotti al timeout di 300 s (`Step interrupted`/aborted, non WebSocket). Restano 3 file transienti in **user staging** (incluso il nome con backslash), non nel runtime; il cleanup non è avvenuto per timeout.
- **Qualità:** nessuna entry aggiunta, cache invariata e valida; pipeline non completata. Rispetto a V2 M9 il difetto di staging nel runtime e l'assenza dei flag sono risolti, ma il tempo è +41,2%, il totale prompt +27,0% e l'esito passa da incompleto a timeout. Resta il bug di rendering del separatore prima di `<stem>` e la latenza/ricerca non terminata.

### 2.4 Pianificazione tecnica

| Versione | Esito | Wall s | Sessioni (spawn) | Input | Cache read | Totale prompt | Output | Reasoning | Tool ok/err |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| Legacy M9 | Completato | 126,5 | 1 (0) | 35.843 | 309.120 | 344.963 | 3.014 | 8.347 | 30/1 |
| V2 M9 | Timeout 300 s | 300,1 | 3 (2) | 72.613 | 516.224 | 588.837 | 12.266 | 12.591 | 43/0 |
| **V2 M9.02** | **Completato (`plan_ready`)** | **97,26** | **2 (1)** | **39.333** | **116.264** | **155.597** | **3.443** | **8.860** | **14/0** |

- **Deleghe/qualità:** orchestratore legge il progetto, esegue `version_gate` una volta (1.7.3 vs 1.8.2) e delega direttamente a `plan-msfs`; nessun Research intermedio. Planner completa in ~75,6 s con piano conciso: gate fail-closed `NOT_READY` per local older, confronto numerico, gestione versioni malformate/remoto non disponibile, conflitto di scope `AGENTS.md` vs test `READY` dichiarato, nessuna modifica a progetto o cache. Nessun errore, 14 tool totali.
- **Confronto:** vs V2 M9 wall −67,6%, totale prompt −73,6%, tool 14 vs 43, completo vs timeout; vs legacy wall −23,1%, totale prompt −54,9%, tool 14 vs 30. Correzione M9.01 **validata**.

## 3. Sintesi dei miglioramenti e delle regressioni

- **Validati:** version gate deterministico (nessuno Scout/fetch), feature flag/health senza reinstall, staging centralizzato e runtime non contaminato nel dump, pianificazione con delega diretta e nessuna pre-verifica sequenziale.
- **Non risolti:** errori di trasporto `Session WebSocket closed` nella ricerca complessa (3/3 Scout), fan-out/fetch eccessivo e mancata sigillazione/restituzione del parziale; timeout del dump per Research lunghi/non terminati; bug residuo del backslash nel path renderizzato prima di `<stem>` su Linux; nessuna prova che i risultati parziali vengano propagati quando manca un `result_submit` riuscito.
- **Nessuna modifica** a benchmark M9 originale, cache operativa, Triage, configurazioni globali o architettura; nessun retry automatico.

## 4. Raccomandazione Go/No-Go aggiornata

- **Cutover locale Linux completo: NO-GO** — i percorsi ricerca complessa e dump ingestion non sono ancora affidabili/completi e il bug di rendering staging va corretto.
- **Pilota locale Linux ristretto: GO condizionato ampliato** a: cache lookup/consultazione read-only; determinazione versione SDK tramite `version_gate` deterministico; aggiornamenti Contract-A ordinari già validati in M9; pianificazione tecnica tramite `plan-msfs` con delega diretta. Restano esclusi dal pilota ricerca complessa multi-fonte/Scout, dump ingestion e cutover strutturale; feature flag abilitati solo tramite comando documentato e health verificato.
- **Release multipiattaforma: NO-GO** invariato — Windows reale, TUI/Desktop e consenso strutturale interattivo restano `UNVERIFIED`.
- **Prima di un nuovo GO:** correggere il rendering del separatore staging prima di `<stem>` e aggiungere test sul comando renderizzato; investigare la causa runtime/provider dei `Session WebSocket closed` (non assumerla transitoria) e il fan-out/limiti Scout; ridurre/chiudere entro budget i Research del dump evitando loop di lettura/evidenza; verificare che risultati parziali siano sigillati e propagati o dichiarati esplicitamente assenti. Eventuali re-test richiedono autorizzazione separata del Product Owner.

## 5. Stato finale

- Quattro invocazioni autorizzate esaurite; sandbox temporanea con credenziali rimossa; nessuna modifica globale.
- Cache operativa invariata `55455c412cfa002043d90a4f2066cb74325402df` = fixture; validatore `OK`; Triage invariato `eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5`.
- `docs/BENCHMARK.md` preservato senza modifiche; nuovi risultati in questo documento.
- Nessun commit, merge, push o cutover; modifiche M9/M9.01/M9.02 non committate.
