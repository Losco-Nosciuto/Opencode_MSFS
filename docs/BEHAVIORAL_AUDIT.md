# OpenCode MSFS — Behavioral Audit (CP02)

**Analisi empirica del database storico · 17 dicembre 2026 · baseline audit statico [`docs/AUDIT.md`](AUDIT.md)**

## Sintesi per la revisione

Il database recuperato contiene il perimetro atteso del progetto: **63 sessioni** (15 principali, 48 figlie dirette), **2.600 messaggi**, **4 sessioni con agente finale Cache Updater** e nessun collegamento padre/figlio o fork con sessioni esterne al progetto. I token registrati nei rollup di sessione sono **11.075.714 input**, **1.862.738 output**, **542.942 reasoning** e **190.332.248 cache read**; `cache_write` e `cost` sono sempre zero e quindi non offrono una stima economica. I token delle sessioni figlie non sono inclusi nei rollup dei padri: sono stati sommati una sola volta per famiglia.

La sessione singola più onerosa è **S08 (`msfs-cache-updater` v2.0.15)**: 222 messaggi, 199 step assistant, 315 tool call, 5 compattazioni automatiche e 907.915 input / 297.646 output / 17.216.512 cache read. Non è un singolo compito: contiene 9 richieste utente e otto edizioni concluse; la sessione supera il limite di step una volta e viene ripresa dall'utente. La sessione Updater con la famiglia più costosa in input/reasoning è invece **S13 (`v2.2.5`)**, dove 14 figlie arrivano a 8 esecuzioni concorrenti e un Writer va in esaurimento step senza scrivere la cache; il padre lo sostituisce, lasciando una discrepanza nel trail della cache.

I colli di bottiglia osservati hanno cause diverse:

- **attesa umana**, non elaborazione: in S13 l'attesa della risposta a due chiamate `question` del Writer copre circa l'11h09m di un orizzonte di 11h32m (96,6%); in S08 i gap tra prompt coprono circa 4h09m su 5h12m;
- **context e compattazione**: in S08 5 compattazioni assorbono il 22,6% degli input e il 3,8% degli output della sessione; la cache viene riletta 36 volte nella stessa sessione e 56 letture su 94 sono troncate;
- **limite di step e intervento manuale**: la frase di esaurimento step compare in 8 sessioni (9 messaggi), incluse S08, S12 e il Writer di S13; S12 richiede due riprese e il Writer di S13 termina con zero scritture, lasciando che l'Updater applichi direttamente il batch;
- **frizione dei permessi/tool**: 37 errori diretti `permission.rejected` su `shell`, soprattutto in v2.0.x e v2.2.5 precedenti alle correzioni del 7 novembre; il Writer di S13 tenta ricerche tool/browser/MCP e crea un helper di 1.059 caratteri anziché scrivere la cache;
- **trasparenza e coordinamento**: 43 chiamate `subagent` dirette producono 48 sessioni figlie; 5 figlie Scout di S05 non hanno una chiamata `subagent` corrispondente nei messaggi conservati. La riga di Edition trail inserita da S13 non è presente nella cache corrente, pur essendo presenti le cinque entry aggiunte.

Queste evidenze **non vanno attribuite automaticamente alla versione corrente**: i dati più pesanti provengono da v2.0.15, v2.0.14 e v2.2.5, cioè prima o durante le modifiche documentate nel changelog del 5–7 novembre (delega della ricerca source-C, writer flush, budget a 80 step, disciplina allowlist, `--ids-write`, `show_ready.py`). Le uniche sessioni v2.2.6/v2.3.0 sono una sessione build, un probe Writer riuscito e un piccolo planner; non bastano per dichiarare risolti o ancora presenti i problemi della versione corrente.

## 1. Metodologia, fonte e copertura

### Fonte e sola lettura

Il percorso indicato `.../opencode.db` non esiste come file diretto nella directory di recupero; il database con i dati attesi è `original/opencode.db` (933.814.272 byte) con un WAL di 34 MB. Nella stessa directory sono presenti copie `recovered.db` e due `nobara.db` di backup, non usate come fonte. Ho copiato il trio `opencode.db`/`-wal`/`-shm` in `/tmp/opencode/behavioral-db/` e tutte le query sono state eseguite in sola lettura (`mode=ro`, `PRAGMA query_only=ON`) sulla copia; il database originale non è stato aperto in scrittura né modificato. Gli script temporanei sono rimasti in `/tmp/opencode/behavioral/`, fuori dal repository.

Lo schema effettivo è SQLite V2 (`session_v2`, `session_message`, `session_part`, `project`, `session_inbox`, …). Per le 63 sessioni del progetto le parti strutturate (`tool`, `reasoning`, `text`) sono incorporate in `session_message.data.content`; `session_part` non ha righe per il progetto. `cost` è a zero in tutte le sessioni. Il progetto operativo è stato isolato per `worktree = C:/Lavoro/Programming/Opencode_MSFS` e presenza di sessioni; esiste un secondo progetto con lo stesso worktree, `global`, con zero sessioni.

### Conteggi e relazioni

| Controllo | Risultato |
|---|---:|
| Sessioni totali nel database | 163 |
| Sessioni nel progetto MSFS | **63** |
| Sessioni principali / figlie | **15 / 48** |
| Figlie dirette di primo livello | 48 / 48 |
| Messaggi nelle 63 sessioni | **2.600** |
| Sessioni con `agent = msfs-cache-updater` nel rollup | **4** (S04, S06, S08, S13) |
| Sessioni con almeno un turno assistant `msfs-cache-updater` | **5** (anche S12, poi passata a `build`) |
| Sessioni con padre esterno al progetto | **0** |
| Sessioni esterne con padre/fork verso il progetto | **0** |
| `session_inbox` del progetto | 0 righe |
| Figli senza collegamento `subagent` nei messaggi conservati | **5** (tutte Scout di S05, v2.0.14) |

Le 48 figlie sono: 34 `MSFS-Source-Scout`, 10 `MSFS-Research-SubAgent`, 3 `MSFS-Cache-Writer-Subagent`, 1 `general`. I 43 tool call `subagent` diretti risultano 37 completati e 6 in errore; 5 ulteriori figlie Scout sono state create prima del primo messaggio conservato di S05 (min `seq` 201) e non hanno un tool call collegato nei dati: tutte e 10 le Scout di S05 falliscono con `provider.auth` a token zero. Non ci sono relazioni con le altre 100 sessioni del database né con altri progetti MSFS.

### Periodo, versioni e modelli

| Versione | Sessioni | Messaggi | Sessioni principali |
|---|---:|---:|---|
| 2.0.12 | 1 | 153 | 1 |
| 2.0.14 | 30 | 1.099 | 7 (build 1, plan-msfs 3, updater 2, + figlie) |
| 2.0.15 | 1 | 222 | 1 (updater) |
| 2.0.16 | 1 | 17 | 1 (plan) |
| 2.2.5 | 27 | 881 | 4 (build 3, updater 1) |
| 2.2.6 | 2 | 219 | 1 (build) + 1 figlia Writer |
| 2.3.0 | 1 | 9 | 1 (plan-msfs) |

Le sessioni v2.0.x usano tutte `big-pickle` (provider `opencode`); le sessioni v2.2.5–v2.3.0 usano `deepseek-v4.1-flash` (provider `opencode-go`). I messaggi assistant sono 2.161 (2.140 con contatori token; 21 senza, quasi tutti errori/abort). Le sessioni v2.0.x coprono il 21–24 settembre 2026; le v2.2.x il 4–7 novembre; l'ultima sessione v2.3.0 il 18–19 novembre.

## 2. Token: semantica, agenti, sessioni e famiglie

### Semantica e cautele

I tre livelli non vanno sommati in un totale indifferenziato:

1. `tokens.input`, `tokens.output`, `tokens.reasoning`, `tokens.cache.read`, `tokens.cache.write` sono registrati per singolo step assistant; `cache_read` è riportato separatamente e in 2.003 step su 2.140 è maggiore di `input`, quindi non va presentato come input già incluso.
2. I rollup `session_v2` includono i messaggi propri e le **compattazioni automatiche** (24 eventi in 3 sessioni: S01 2, S02 17, S08 5), non includono i token delle figlie. La somma dei rollup delle radici più quelli delle figlie coincide esattamente con la somma delle 63 righe.
3. **Residuo non attribuibile**: i rollup superano la somma dei token presenti nei messaggi assistant+compaction di **84.792 input, 23.621 output, 3.005 reasoning, 1.177.408 cache read**. Il residuo è concentrato in S02 (in parte), S05, S09 e S13, con piccole quote in tutte le radici; tutte le 48 figlie quadrano esattamente. Non è possibile attribuirlo dal solo database (chiamate non persistite, riepiloghi o eventi persi); è esposto separatamente e non attribuito a un agente.
4. `big-pickle` registra `reasoning = 0` anche quando il contenuto `reasoning` è presente e lungo (gli output assistant possono includere quel consumo); `deepseek-v4.1-flash` riporta `reasoning` separato. Per questo output e reasoning **non sono confrontabili come categorie omogenee tra i due modelli**.
5. `cache_write = 0` e `cost = 0` in ogni riga e messaggio: nessuna stima economica o di billing è ricavabile.

### Tabella per agente (solo step assistant, dai messaggi)

| Agente | Sessioni | Step assistant (con token) | Input | Output | Reasoning | Cache read | Tool diretti | Errori tool | Output troncati |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `msfs-cache-updater` | 5 | 362 (362) | 1.879.232 | 385.288 | 76.867 | 35.025.920 | 562 | 41 | 98 |
| `plan-msfs` | 6 | 47 (46) | 215.268 | 43.650 | 26.285 | 1.411.200 | 90 | 7 | 26 |
| `MSFS-Research-SubAgent` | 10 | 147 (147) | 602.036 | 41.628 | 55.609 | 5.213.824 | 225 | 16 | 69 |
| `MSFS-Source-Scout` | 34 | 201 (189) | 849.956 | 61.738 | 32.545 | 3.504.640 | 327 | 34 | 59 |
| `MSFS-Cache-Writer-Subagent` | 3 | 56 (56) | 268.024 | 8.933 | 25.615 | 2.208.256 | 72 | 12 | 6 |
| `build` | 6 | 1.085 (1.079) | 4.862.879 | 922.702 | 242.864 | 117.339.800 | 1.361 | 29 | 173 |
| `plan` | 4 | 261 (259) | 1.168.170 | 297.263 | 77.278 | 23.178.112 | 316 | 10 | 43 |
| `general` | 1 | 2 (2) | 6.500 | 113 | 70 | 6.208 | 1 | 0 | 0 |
| **Totale assistant** | | **2.161 (2.140)** | **9.852.065** | **1.761.315** | **537.133** | **187.887.960** | **2.954** | **149** | **474** |

Riconciliazione con i rollup delle 63 sessioni: assistant `9.852.065 / 1.761.315 / 537.133 / 187.887.960` + compaction `1.138.857 / 77.802 / 2.804 / 1.266.880` + residuo `84.792 / 23.621 / 3.005 / 1.177.408` = **11.075.714 / 1.862.738 / 542.942 / 190.332.248**.

I `build` e `plan` sono agenti generici usati per sviluppo/manutenzione del workspace e del repository; insieme pesano per la maggior parte dei cache read (circa 140,5M su 190,3M) e non rappresentano il runtime dei cinque agenti MSFS specializzati. `S12` contiene anche 100 step di `msfs-cache-updater` prima del passaggio a `build`, quindi la riga `session.agent` non coincide sempre con l'agente dei singoli messaggi: per questo le tabelle per agente usano il campo `agent` del messaggio, mentre quelle per sessione usano il rollup.

### Tabella per famiglia (token propri e famiglia, senza doppio conteggio)

Valori in ordine `input / output / reasoning / cache read`; “famiglia” somma la radice e le sue figlie una volta sola.

| Root | Agente finale / versione | Messaggi root+figlie | Figlie | Token propri | Token famiglia |
|---|---|---:|---:|---|---|
| **S01** `ses_f3b68` | `build` v2.0.12 | 153 | 0 | 646.796 / 117.862 / 75.359 / 10.505.600 | 646.796 / 117.862 / 75.359 / 10.505.600 |
| **S02** `ses_f354d` | `build` v2.0.14 | 893 | 3 | 3.868.295 / 1.053.342 / 62.521 / 60.178.304 | 3.879.430 / 1.053.722 / 62.669 / 60.199.424 |
| **S03** `ses_f3541` | `plan-msfs` v2.0.14 | 9 | 0 | 29.846 / 8.727 / 0 / 96.256 | 29.846 / 8.727 / 0 / 96.256 |
| **S04** `ses_f3501` | `msfs-cache-updater` v2.0.14 | 8 | 1 | 6.623 / 431 / 0 / 25.088 | 13.556 / 592 / 0 / 25.088 |
| **S05** `ses_f319a` | `plan-msfs` v2.0.14 | 38 | 10 | 51.417 / 21.569 / 33 / 334.400 | 51.417 / 21.569 / 33 / 334.400 |
| **S06** `ses_f3174` | `msfs-cache-updater` v2.0.14 | 142 | 10 | 289.151 / 48.452 / 19.534 / 3.607.552 | 615.069 / 81.773 / 29.371 / 4.691.904 |
| **S07** `ses_f3122` | `plan-msfs` v2.0.14 | 9 | 0 | 22.837 / 6.679 / 0 / 98.816 | 22.837 / 6.679 / 0 / 98.816 |
| **S08** `ses_f30a9` | `msfs-cache-updater` v2.0.15 | 222 | 0 | 907.915 / 297.646 / 0 / 17.216.512 | 907.915 / 297.646 / 0 / 17.216.512 |
| **S09** `ses_f2b04` | `plan` v2.0.16 | 17 | 0 | 30.570 / 11.839 / 0 / 251.648 | 30.570 / 11.839 / 0 / 251.648 |
| **S10** `ses_e59c3` | `build` v2.2.5 | 63 | 0 | 43.393 / 7.535 / 10.895 / 1.315.584 | 43.393 / 7.535 / 10.895 / 1.315.584 |
| **S11** `ses_e5712` | `build` v2.2.5 | 291 | 0 | 868.590 / 51.747 / 117.970 / 36.813.952 | 868.590 / 51.747 / 117.970 / 36.813.952 |
| **S12** `ses_e5518` | `build` v2.2.5 | 226 | 9 | 797.187 / 41.204 / 40.613 / 13.911.936 | 1.241.717 / 67.447 / 80.738 / 16.246.400 |
| **S13** `ses_e54ae` | `msfs-cache-updater` v2.2.5 | 301 | 14 | 426.608 / 30.128 / 44.590 / 3.700.864 | 1.353.758 / 82.193 / 108.255 / 11.164.544 |
| **S14** `ses_e4974` | `build` v2.2.6 | 219 | 1 | 1.338.660 / 51.584 / 55.965 / 31.250.392 | 1.349.510 / 51.826 / 56.029 / 31.279.704 |
| **S15** `ses_e119e` | `plan-msfs` v2.3.0 | 9 | 0 | 21.310 / 1.581 / 1.623 / 92.416 | 21.310 / 1.581 / 1.623 / 92.416 |

I 48 figli sono tutti di primo livello; la somma delle 15 famiglie coincide con i totali globali, senza attribuire due volte i token di una figlia al padre. La quota delle famiglie S04/S06/S08/S13 (le quattro con agente finale Updater) è molto diversa: S04 è un test, S06 è un vecchio flusso con 10 Scout, S08 è un'unica sessione lunga multi-edizione, S13 è una famiglia con 14 figlie e un Writer bloccato.

## 3. Tempi, attesa umana e sovrapposizione

Le metriche temporali sono derivate dai timestamp dei messaggi e delle parti assistant (`created`, `streamed`, `completed`), non dal solo `time_updated` di sessione: quest'ultimo viene aggiornato anche da notifiche o riaperture e può ingannare. Le definizioni usate sono:

- **orizzonte root**: dal primo all'ultimo timestamp dei messaggi della sessione principale;
- **stream modello somma/unione**: somma di `streamed - created` per tutti gli assistant della famiglia (approssimazione del tempo di generazione/streaming; include latenza provider; valore “somma” può superare il tempo parete quando più sessioni lavorano insieme) e relativa unione degli intervalli; 13 assistant senza `streamed` usano `completed - created` come fallback;
- **post-stream locale**: `completed - streamed` per gli assistant senza `question`/`subagent` (tool locali, web, edit);
- **attesa question**: unione degli intervalli tra `streamed` e `completed` degli assistant che contengono un tool `question`; è il tempo di risposta dell'utente, non del modello;
- **attesa subagent**: intervallo post-stream dei messaggi che contengono `subagent`; è un'attesa del padre che può sovrapporsi al lavoro della figlia e non è sommata al lavoro locale;
- **gap umani idle**: distanza tra l'ultima attività della radice e il successivo messaggio `user` (esclude i messaggi di sistema generati contestualmente); include pause, assenze e riprese, non è “tempo di pensiero” puro.

| Root | Orizzonte messaggi root | Row span DB | Stream somma / unione | Max stream | Tool/post locale | Attesa question | Gap umani idle | Figli / max concorrenti |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **S01** | 1h31m | 1h27m | 35m21s / 35m21s | 1 | 23s | 21m42s (4) | 32m04s | 0 / 0 |
| **S02** | 48h09m | 43g 3h38m | 4h03m / 4h03m | 1 | 7m33s | 29m52s (9) | 43h15m | 3 / 1 |
| **S03** | 4m06s | 3m29s | 1m47s / 1m47s | 1 | 0s | 0s | 2m18s | 0 / 0 |
| **S04** | 6s | 3m46s | 5s / 5s | 1 | 0s | 0s | 0s | 1 / 1 |
| **S05** | 3m31s | 6m30s | 3m33s / 3m30s | 5 | 1s | 0s | 0s | 10 / 5 |
| **S06** | 35m15s | 25m25s | 39m00s / 26m49s | 5 | 1m44s | 0s | 7m48s | 10 / 5 |
| **S07** | 2m23s | 5s | 2m17s / 2m17s | 1 | 5s | 0s | 0s | 0 / 0 |
| **S08** | 5h12m | 5h08m | 57m36s / 57m36s | 1 | 1m55s | 0s | 4h09m | 0 / 0 |
| **S09** | 5m03s | 41g 3h41m | 1m54s / 1m54s | 1 | 1s | 0s | 2m03s | 0 / 0 |
| **S10** | 15m32s | 16m22s | 5m02s / 5m02s | 1 | 9m29s | 0s | 45s | 0 / 0 |
| **S11** | 22h50m | 22h59m | 26m57s / 26m57s | 1 | 1m08s | 0s | 22h22m | 0 / 0 |
| **S12** | 1h49m | 13h35m | 20m33s / 16m40s | 4 | 2m36s | 0s | 1h32m | 9 / 4 |
| **S13** | 11h32m | 11h39m | 28m34s / 16m09s | 8 | 1m15s | 11h09m (2) | 7m08s | 14 / 8 |
| **S14** | 6h32m | 7h11m | 1h19m / 1h19m | 1 | 58s | 2m52s (1) | 5h08m | 1 / 1 |
| **S15** | 57s | 29h31m | 56s / 56s | 1 | 0s | 0s | 0s | 0 / 0 |

Osservazioni:

- **S13**: l'orizzonte di 11h32m non è elaborazione. Le due `question` del Writer (40.051,9s + 88,2s) coprono 40.140s, il 96,6% dell'orizzonte; la parte di stream modello unione è 16m09s (somma tra sessioni 28m34s) e il post locale è 1m15s. La max concorrenza di stream è 8; le 14 figlie sono distribuite in ondate (8 Scout, poi 5 Research, poi 1 Writer) e il tetto delle finestre figlie è 8.
- **S08**: l'orizzonte di 5h12m è composto per circa 18,4% da stream modello (57m36s), 0,6% da post locale (1m55s), 79,9% da gap umani (4h09m), con circa 3m di overhead non classificato. Il gap più lungo è di 2h32m tra la fine della risposta delle 20:02:58 UTC e il prompt delle 22:35:04 UTC. Non esiste concorrenza: nessuna figlia.
- **S06** e **S12**: la somma degli stream supera l'unione (S06 39m00s vs 26m49s, S12 20m33s vs 16m40s), effetto delle figlie parallele; il risparmio di parete non è stimabile in assenza di un controfattuale seriale, ma la sovrapposizione è reale (max 5 e max 4 stream).
- I `row span` di S02 (43g), S09 (41g) e S15 (29h) sono molto maggiori dell'orizzonte dei messaggi: sono aggiornamenti differiti della riga di sessione, non sessioni active per settimane. Per questo la tabella usa l'orizzonte dei messaggi.
- I tempi non sono completamente additivi: gli intervalli delle figlie si sovrappongono a quelli dei padri; l'attesa `question` può essere inclusa nell'attesa `subagent` del padre (S13) e gli utenti possono intervenire durante un turno (S08 turno 3→4). La tabella riporta quindi misure distinte, non una somma forzata.

## 4. Deleghe, tool call e concorrenza

### Deleghe

- **43 chiamate `subagent` dirette**: 23 Scout completate + 6 Scout in errore, 10 Research completate, 3 Writer completate, 1 `general` completato.
- **48 sessioni figlie**: 34 Scout, 10 Research, 3 Writer, 1 `general`; tutte hanno `parent_id` uguale a una delle 15 radici. Le 5 Scout in più di S05 sono create prima del primo messaggio conservato e non collegate a un tool call.
- Per famiglia: S02 3 figlie (2 Scout +1 general, una Scout fallita); S04 1 Research; S05 10 Scout (tutte fallite, zero token); S06 10 Scout; S12 9 figlie (4 Research +4 Scout +1 Writer); S13 14 figlie (8 Scout +5 Research +1 Writer); S14 1 Writer di probe. S01, S03, S07, S08, S09, S10, S11, S15 nessuna figlia.
- Concorrenza massima di stream assistant: S13 8, S06 5, S05 5 (ma solo errori a token zero), S12 4, S14 2 (padre + probe), altre 1. Nessuna violazione osservata del cap esplicito di 8 Research simultanee; non si può dire se il cap sia stato verificato formalmente dal runtime.
- Esito dei subagenti dipende dalla versione/provider: in v2.0.14 11 Scout falliscono `provider.auth` (free tier), incluse 10/10 di S05; un altro Scout v2.0.14 fallisce `provider.invalid-output` con un retry registrato. Non sono errori di logica dei prompt MSFS.

### Tool call dirette (2.954) e annidate

| Tool diretto | Chiamate | Completate | Errori | Output troncati |
|---|---:|---:|---:|---:|
| `shell` | 830 | 784 | 46 | 4 |
| `read` | 667 | 650 | 17 | 385 |
| `grep` | 465 | 457 | 8 | 64 |
| `edit` | 387 | 366 | 21 | 0 |
| `webfetch` | 160 | 114 | 46 | 12 |
| `glob` | 118 | 117 | 1 | 9 |
| `write` | 109 | 107 | 2 | 0 |
| `websearch` | 99 | 99 | 0 | 0 |
| `execute` | 53 | 53 | 0 | 0 |
| `subagent` | 43 | 37 | 6 | 0 |
| `question` | 16 | 15 | 1 | 0 |
| `skill` | 6 | 6 | 0 | 0 |
| `opencode/models` | 1 | 0 | 1 | 0 |
| **Totale** | **2.954** | **2.805** | **149** | **474** |

In aggiunta, le 53 chiamate `execute` hanno eseguito **57 operazioni annidate** registrate in `metadata.toolCalls`: 27 `fetch`, 18 `search`, 5 `browser.tabs.open` (errore), 2 `browser.tabs.list` (errore), 2 `opencode.models`, 1 `opencode.list_mcp_resources`, 1 `cheatengine.ping` (errore). Non sono messaggi assistant separati e non vanno sommati ai 2.954 tool diretti come se fossero step del modello; sono però attività reali di discovery/lettura e spiegano parte delle chiamate `execute`.

Errori e troncamenti per agente sono nella tabella token. In sintesi: errori tool 149 (5,0% delle chiamate dirette), output troncati 474 (16,0%); il `read` concentra 385 troncamenti su 667 chiamate, il `grep` 64 su 465. I `write`/`edit` non hanno output troncato (0), ma tutti i 21 errori `edit` sono di matching/anchor o no-op.

## 5. Letture ripetute, ricerche duplicate, errori, retry e loop

### Letture ripetute

- **667 read** dirette; 323 coppie uniche (sessione, percorso normalizzato); 85 coppie vengono lette più di una volta nella stessa sessione, per **344 letture oltre la prima** (429 chiamate coinvolte). La lettura di slice diverse dello stesso file non è un duplicato byte-identico: è rilettura dello stesso percorso.
- Duplicati esatti degli stessi argomenti **nella stessa sessione**: 33 chiamate extra in 21 gruppi, in 3 sessioni (S02, S08, S12). Su tutto il progetto, ignorando la sessione, gli stessi argomenti ripetuti producono 91 chiamate extra in 40 gruppi (inclusi riusi tra sessioni/famiglie). I casi più visibili sono S02 build (29 letture del file agente updater, 16 di plan-msfs, ecc.), S08 (`msfs2024_informations.json` 36 letture di range diversi, nessun range identico) e S12 (14 letture della cache; 6 letture della guida nelle figlie).
- S08: 36 letture di `MSFS2024_informations.json` nella stessa sessione (35 oltre la prima), 4 letture della guida, 3 di `version.txt`; 56 read su 94 sono troncati. Le 36 letture della cache hanno range diversi, ma il pattern è rilettura ripetuta per edit successivi, non riuso di una mappa.
- Famiglie con letture condivise tra più sessioni: S06 12 read della cache in 3 sessioni; S12 22 read della cache in 6 sessioni e guida in 6 sessioni; S13 27 read della cache in 7 sessioni e guida in 8 sessioni. Parte di ciò è strutturale (guida e cache first in ogni figlia nuova), ma è costo di contesto da misurare.
- S02 e S11/S14 `build` hanno anch'esse letture ripetute massicce (es. S02 29 letture del prompt updater e 16 di plan-msfs), perché sono sessioni di sviluppo degli agenti: non vanno confuse con l'esecuzione dei prompt MSFS.

### Ricerche duplicate

Usando un confronto esatto normalizzato su query/path/pattern:

- `websearch`: **0 duplicati esatti** in 99 chiamate, né nella stessa sessione né nella stessa famiglia.
- `grep`: 465 chiamate; **2 chiamate extra duplicate** nella stessa sessione (stesso path/pattern) e 2 extra a livello famiglia, entrambe relative a `ids_after.json` nelle sessioni S06/S08 (v2.0.x).
- `webfetch`: 160 chiamate; **18 chiamate extra duplicate** nella stessa sessione (12 gruppi) e **24 extra a livello famiglia** (inclusi cross-sessione); esempi: 4 fetch dello stesso URL di documentazione in S02, 3 fetch dello stesso thread DevSupport in una Scout di S06. Gli errori HTTP (32 con status non 2xx/404 + 14 altri errori web) possono causare ritentativi.
- `glob`: 4 chiamate extra duplicate in 4 gruppi nella stessa sessione.
- La duplicazione **semantica** (query diverse per lo stesso concetto) non è determinabile in modo affidabile senza valutazione semantica; i numeri sopra sono un limite inferiore, non una stima di tutte le ricerche ridondanti.

### Errori, permessi, retry e loop

- Errori tool diretti: 149; classificazione: **37 permessi** (`shell`), 46 `webfetch` (32 HTTP/404 + 14 altri errori web), 21 anchor/no-op `edit`, 13 `read` su file binari (snapshot ID UTF-16), 6 `free tier` su `subagent`, 6 altre esecuzioni `shell`, 5 altre `grep` + 3 regex invalide, 3 `shell` abortite, 3 `read` not found, 2 altre `write`, 1 `question` abortita, 1 tool sconosciuto, 1 altra `read` e 1 altra `glob` (totale 149).
- Errori assistant: 17 (11 `provider.auth` free tier, 5 `aborted`/step interrupted, 1 `provider.invalid-output` con 1 retry registrato). Gli 11 errori auth sono tutti in sessioni v2.0.14 Scout; non sono errori di contenuto.
- **Permessi per famiglia**: S13 18, S08 10, S12 7, S06 1, S05 1 = 37. I comandi rifiutati sono tipicamente `Get-Content`/`Set-Content`/`Get-ChildItem`/`Test-Path`/`python -c`/`$p=...`/`cmd`/`echo` fuori allowlist, non il comando canonico `validate_cache.py`. In S13 il Writer tenta 7 comandi `shell` rifiutati, poi 10 `execute` di discovery tool/browser/MCP, e crea `split_claims.py` nella staging per aggirare il limite di lettura; questo è il comportamento che il changelog del 7 novembre cita come causa della regola “niente script per aggirare l'allowlist”.
- **Ripetizioni di fallimenti identici**: 8 chiamate fallite extra in 5 gruppi; esempi S06-c Scout 3 fetch dello stesso URL fallito, S08 3 `read` di `ids_before.json` e 3 di `ids_after.json` tutti falliti perché binari, S01 build 2 edit anchor falliti, S13-c Scout 2 fetch 404. Ci sono 32 sequenze di errori consecutivi ≥2; la più lunga è 5 (S05, cinque spawn falliti per free tier), seguita da 4 errori consecutivi in Scout/Writer/Updater (soprattutto S13-c e S08).
- **Esaurimento step**: la frase di massimo step compare in **8 sessioni / 9 messaggi** (S06-c Scout v2.0.14, 1; S08 Updater v2.0.15, 1; S11 build v2.2.5, 1; S12 Updater/root v2.2.5, 2; due Scout S13 v2.2.5, 1 ciascuna; un Research S13 v2.2.5, 1; Writer S13 v2.2.5, 1). La discrepanza rispetto al precedente conteggio di 7 sessioni derivava dall'aver contato due occorrenze distinte come se fossero sessioni distinte: S12 contribuisce con 2 messaggi, le altre 7 sessioni con 1 messaggio ciascuna. In S08 il limite viene raggiunto al turno “Living World/custom animals” dopo 40 step assistant; l'utente risponde “Continue” e la sessione prosegue con un nuovo budget. In S12 due stop per limite vengono ripresi con prompt manuale. Questi episodi precedono o accompagnano le modifiche del changelog (40→60→80 step); **non provano** che i budget attuali a 80 siano insufficienti.

## 6. Operazioni deterministiche, scritture, validazione e lavoro completato

### Operazioni canoniche osservate

| Operazione via `shell` | Chiamate | Agenti principali | Esito |
|---|---:|---|---|
| `validate_cache.py` (normale) | 75 | build 23, updater 45, plan 4, writer 3 | 73 completed (70 exit 0, 3 exit 1), 2 errore tool |
| `--ids` / `--ids-write` / `--ids-diff` | 39 / 3 / 3 | updater 30 `--ids`, build 3+3 write/diff | 38 completed; 1 errore; 3 exit 1 complessivi tra i flag `--ids` |
| `Copy-Item` (backup) | 31 | build 19, updater 12 | 30 completed, 1 error |
| `Remove-Item` | 69 | updater 53, build 15, writer 1 | tutte completed |
| `Rename-Item` | 4 | build 3, writer 1 | tutte completed |
| `get_entry_id.py` | 24 | updater 19, research 5 | 22 completed, 2 error |
| `show_ready.py` | 12 | build 12 | 8 exit 0, 4 exit 1; nessun uso diretto da Writer nei dati |
| `split_extracts.py` / declog | 1 / 0 | build | un solo split, nessun declog nel perimetro |
| `git` | 119 | build 115, plan 3, research 1 | 117 completed; non sono operazioni di cache |

Le chiamate `edit` alla cache sono **100**: updater 84 (74 completate, 10 errori), build 13 (tutte completate), Writer 3 (2 completate, 1 errore); **nessun `write` diretto alla cache** (i `write` sono staging/json o helper). Gli edit ad staging sono 37 completati +2 errori Research; un solo file non-JSON: `split_claims.py` del Writer S13 (1.059 caratteri). Le sessioni v2.0.x usano `validate_cache.py --ids > ids_before.json` (redirezione PowerShell) e poi tentano di leggere gli snapshot con `read`, che li dichiara binari (13 errori `binary_read`), oppure con `Get-Content`/`Set-Content`/`python -c` rifiutati; S08 arriva anche a usare `open(..., encoding='utf-16')`. Questo è evidenza storica diretta del problema corrigato dal changelog con `--ids-write`/`--ids-diff` e UTF-8.

### Le quattro sessioni Updater (rollup `agent`) e S12

| Sessione (v) | Ruolo e struttura | Token rollup propri (in/out/rea/cache) | Tool diretti | Esito osservato |
|---|---|---:|---:|---|
| **S04** v2.0.14 | test lancio agente, 1 figlia Research | 6.623 / 431 / 0 / 25.088 (famiglia 13.556 / 592 / 0 / 25.088) | 1 | Risposta “OK”; nessuna scrittura/validazione; 2 step assistant |
| **S06** v2.0.14 | plan-msfs 3 step + updater 41; 10 Scout (5+5), nessuna Research/Writer | 289.151 / 48.452 / 19.534 / 3.607.552 (famiglia 615.069 / 81.773 / 29.371 / 4.691.904) | 200 famiglia | 2 righe Edition trail (displaced texture + FakeTerrain), 5 entry aggiunte Sep23; 10 edit cache riusciti, 6 validazioni exit0, 2 backup; 19 read troncati; 1 errore permesso; 2.115s orizzonte, 5 Scout concorrenti |
| **S08** v2.0.15 | 9 prompt utente, 8 turni conclusi; 199 step +5 comp; nessuna figlia | 907.915 / 297.646 / 0 / 17.216.512 | 315 | 8 edizioni riportate e presenti; 36 edit cache (34 ok, 2 errori), 28 chiamate validate/ids (27 exit0, 1 exit1), 8 backup, 27 remove, 11 write staging; 10 errori permesso, 56 read troncati; 1 stop per step cap |
| **S13** v2.2.5 | plan-msfs 19 + updater 20; 14 figlie (8 Scout+5 Research+Writer) | 426.608 / 30.128 / 44.590 / 3.700.864 (famiglia 1.353.758 / 82.193 / 108.255 / 11.164.544) | 435 famiglia | 5 entry aggiunte presenti; Writer fallisce per step cap con zero scritture; padre applica 6 edit cache e inserisce la riga di trail; **riga assente nella cache corrente**; 2 question del Writer con 11h09m di attesa; 18 errori permesso famiglia |
| **S12** v2.2.5 (agente finale build) | parte updater 100 step + build 12; 9 figlie (4 Research+4 Scout+Writer) | proprio 797.187 / 41.204 / 40.613 / 13.911.936; famiglia 1.241.717 / 67.447 / 80.738 / 16.246.400 | 291 famiglia | 2 stop per step cap; Writer esegue 2 edit di riparazione (4 shell negate), validazione finale exit0; commit/push dal build; lavoro completato con ripresa manuale; 7 errori permesso famiglia |

Il **lavoro effettivamente completato** è stato verificato incrociando output dei tool, rollup, righe Edition trail e presenza degli ID nella cache corrente: cinque ID di S13 (`ef24eb5c`, `1da5602f`, `e408359e`, `1f33b26f`, `3e54ce18`) sono presenti; sono presenti anche gli ID di S08/S06 (`d32b62db`, `f5abbe84`, `dcdda7d6`, ecc.) e del batch character animation di S12 (`38d8c6f1`, `a788efd9`, `acce152b`). Tuttavia la riga di trail che S13 ha inserito (tool `edit` seq 533, `summary` con il batch cinque entry) non è più nell'attuale `editionTrail.rows`: è un'evidenza empirica di tracciabilità incompleta e di possibile perdita/riscrittura concorrente o successiva; il database non permette di attribuire la causa. La cache corrente valida con 65 entry e 0 unresolved, non dimostra da sola che ogni edizione storica sia tracciata.

## 7. Approfondimento S08: cause dell'elevato consumo

S08 (titolo “GLTF separate animation files research”, v2.0.15, 2026-09-23 17:36:17–22:48:53 UTC) è la sessione singola con più step, più tool call, più output e più cache read tra le quattro Updater. Non è un singolo task: contiene più richieste concatenate nella stessa conversazione, senza delega a Research/Writer (il protocollo del 21–23 settembre è precedente alla delega source-C del 5 novembre).

| Turno/sezione (delimitata da messaggio user) | Step assistant | Comp. | Tool | Input | Output | Cache read | Note |
|---|---:|---:|---:|---:|---:|---:|---|
| 1 GLTF animazioni separate | 19 | 0 | 46 | 63.895 | 37.028 | 1.248.512 | prima edizione |
| 2 animazioni multiple/random | 28 | 1 | 47 | 92.288 | 51.745 | 2.001.408 | compattazione |
| 3 obiezione utente Scenery/animazioni | 5 | 0 | 9 | 21.800 | 9.574 | 460.032 | turno parziale interrotto dal prompt successivo |
| 4 correzione Scenery animation | 35 | 1 | 43 | 125.306 | 51.063 | 2.768.128 | 6 errori tool, 1 comp. |
| 5 noBlend/windsock | 13 | 0 | 13 | 5.848 | 10.699 | 1.305.088 | risposta breve |
| 6 Living World/animali | 40 | 1 | 64 | 206.633 | 50.967 | 3.837.952 | **limite step raggiunto**, poi ripresa |
| 7 continuazione + open question | 21 | 1 | 33 | 154.931 | 19.647 | 2.021.120 | include 2h35m di attesa umana tra fine turno e prompt successivo |
| 8 QGIS XYZ/Bing/CGL | 22 | 0 | 43 | 95.988 | 43.259 | 2.121.984 | |
| 9 proiezione/ritocco GeoTIFF | 16 | 1 | 17 | 141.071 | 23.488 | 1.451.776 | |
| **Totale messaggi** | **199** | **5** | **315** | **907.760** | **297.470** | **17.216.000** | rollup di sessione: 907.915 / 297.646 / 0 / 17.216.512 (residuo +155 / +176 / 0 / +512) |

Cause dimostrabili/fortemente correlate:

1. **Multi-task e contesto persistente**: nove prompt, otto conclusioni, 199 step assistant. Il costo non è una singola anomalia: ogni edizione riparte dallo stesso contesto lungo, che cresce e viene compattato cinque volte. Le compattazioni aggiungono 204.868 input (22,6% del totale input di sessione), 11.371 output (3,8%), 266.752 cache read; sono chiamate modello che non producono direttamente l'entry ma solo riassunto del contesto.
2. **Rilettura e troncamento**: 94 `read`, di cui 56 output troncati (59,6%), 36 letture della cache, 4 guida, 3 `version.txt`, 36 `edit` della cache; 56 `grep` (10 troncati). Il pattern mostra il modello che ricostruisce lo stesso JSON a fette, con letture ripetute e molto contesto in cache read (17,2M, media ~86k per step assistant).
3. **Old protocol senza delegazione**: nessuna Research/Writer; l'Updater esegue in linea 14 `websearch` +7 `webfetch` +1 `execute`, scrive 11 chunk staging e applica 34 edit riusciti. Il changelog del 5 novembre introduce la delega Research e il Writer per source-C: **non si può concludere che il costo di S08 sarebbe uguale con la versione corrente**.
4. **Attrito sugli ID/gate**: 10 errori `permission.rejected` su shell, 6 errori `read` su file ID binari (`ids_before`/`ids_after`; 7 errori `read` totali), 28 chiamate validate/ids, 8 backup, 27 rimozioni. Il vecchio uso di `--ids > file` e di comandi PowerShell non allowlisted produce tentativi e riletture; la correzione `--ids-write` e la disciplina allowlist sono del 5–7 novembre.
5. **Limite di step**: al turno 6 l'agente raggiunge il massimo dopo 40 step assistant (messaggio `maximum steps`), l'utente risponde “Continue” e il budget viene riaperto. Non è un guasto del modello, ma un costo evitabile di ripresa e un sintomo del vecchio budget 40, poi alzato dal changelog.
6. **Costo per modello**: `big-pickle` non separa `reasoning`; gli step con output più alto hanno lunghi contenuti `reasoning` e l'output registrato include verosimilmente quella quota. Non si può attribuire il numero 297.646 output a solo testo visibile o a sole modifiche JSON.

S08 ha comunque completato il lavoro: gli otto report finali riportano edizioni applicate e validate, la cache corrente contiene gli ID citati (es. `d32b62db`, `dcdda7d6`), edizione `2026-09-23`/`2026-09-24` e trail coerenti; uno dei 28 comandi validate/ids ha exit 1 ed è stato corretto con exit 0 successivo.

## 8. S13 e altre evidenze comportamentali

**S13 (v2.2.5, 2026-11-05 10:52–22:24 UTC)** mostra il percorso nuovo di delega e il suo punto di rottura:

- `plan-msfs` produce il piano e avvia 8 Scout; poi il passaggio a `msfs-cache-updater` avvia 5 Research e un Writer; massimo 8 stream simultanei, 14 figlie totali.
- Il Writer S13 esegue 40 step, legge guida e cinque ready-file, ma a causa di permessi shell rifiutati e della lettura troncata:
  - 7 chiamate `shell` in errore `permission.rejected`;
  - 10 chiamate `execute` per cercare tool/browser/MCP (inclusi tentativi a vuoto su browser e `cheatengine.ping`);
  - crea `split_claims.py` nella staging e chiede all'utente di eseguirlo con due `question`: attese 40.051,9s e 88,2s; alla fine termina a **maximum steps con zero scritture in cache e nessuna ready consumata**;
  - il padre registra “Writer hit its step cap with zero writes — cache untouched. I'll apply the batch myself now”, applica 6 edit mirati, 1 backup, 1 validazione e 11 rimozioni di cleanup; non rispetta la separazione “parent non scrive” in Fase 3.
- L'inserimento del padre include una riga di Edition trail con `summary` delle cinque entry; la cache corrente contiene le cinque entry ma non quella riga. È una discrepanza di tracciabilità osservata, coerente con D10, non spiegabile dal solo DB.
- Il tempo parete di S13 non è un benchmark di costo computazionale: circa l'11h09m su 11h32m è attesa umana dentro i `question`; senza quella, la famiglia ha circa 16m di stream modello in unione (28m di somma tra sessioni) e 1m15s di post locale.

**S12 (v2.2.5)** conferma i limite di step e l'attrito storico: 100 step Updater, due stop per “maximum steps” a 08:55 e 09:49, ripresa con prompt manuale delle 09:37, poi 12 step build per commit/push; 7 errori di permesso nella famiglia; il Writer di riparazione compie 2 edit di cache riusciti (correzione di sequenze di line break nel JSON) e una validazione finale OK. Il lavoro è presente nella cache e nel commit finale, ma solo grazie a ripresa/intervento.

**S14 (v2.2.6, 7 novembre)** contiene una figlia Writer di soli 6 messaggi/4 step usata come probe: `write` di un ready di prova, `Rename-Item` a `flushed_probe.json`, `Remove-Item`, risposta “RENAME=completed / CLEANUP=completed”, nessun errore di permesso. È l'unico campione dopo le correzioni del 7 novembre e non copre un batch reale o un file lungo.

**S06 e S05 (v2.0.14)** mostrano il vecchio modello: S06 usa 10 Scout divisi in due fan-out (5 da `plan-msfs`, 5 dall'Updater) e 200 tool, con due righe di trail e validazioni exit0; S05 fallisce completamente il fan-out (10 Scout, 11 errori auth/provider, zero token) e termina con errore/abort. Sono evidenze di comportamento storico/provider, non di regressione della versione corrente.

**Build/plan**: S02 (build, v2.0.14) ha 881 messaggi, 17 compattazioni, 3,88M input e 60,2M cache read; è una sessione di sviluppo del workspace, non un'esecuzione dei cinque agenti MSFS. La sua crescita di contesto e le 29 letture del prompt updater spiegano perché i totali globali sono dominati da `build`/`plan`; non vanno usati come costo tipico del Cache Updater.

## 9. Correlazione con l'audit statico (`docs/AUDIT.md`)

| Criticità statica | Evidenza comportamentale osservata | Certezza e limite |
|---|---|---|
| **D1** marker/gate e flusso Writer | S13 Writer va in step cap prima di editare/rinominare; il padre prende il controllo e applica direttamente. Non è osservato un `flushed` prematuro, perché il Writer non è arrivato al rename; il caso prova però che il fallimento a metà pipeline richiede intervento fuori protocollo. | Evidenza parziale; il difetto di confine marker/gate resta da testare con crash simulato. |
| **D2** nomi condivisi/backup/snapshot ID | S06/S08 usano `validate_cache.py --ids > ids_before.json` e poi `read`/PowerShell; 13 errori `binary_read` e 10 permessi in S08. Il changelog del 7 novembre sostituisce il gate con `--ids-write`/`--ids-diff`. Nessuna collisione di nome o backup fra sessioni concorrenti è osservata (S12 e S13 non si sovrappongono: S12 termina 10:40, S13 inizia 10:52). | Evidenza storica forte per il gate; collisioni e rollback restano non osservati. |
| **D3** sequenza, cleanup, step cap | S13: Writer termina a max step con “zero writes”, padre applica dopo; S13 inserisce trail non più presente; S12 due stop step e ripresa manuale; 8 sessioni (9 messaggi) con messaggio max step. | Evidenza comportamentale diretta della fragilità; la sequenza esatta dei gate non è verificata per ogni ramo. |
| **D4** validatore parziale | 75 chiamate `validate_cache.py`: 70 exit0, 3 exit1, 2 errore tool; nessuna cache malformata è risultata `OK`. Le strutture parziali accettate dal validatore non sono emerse come caso reale. | Nessuna confutazione empirica; il problema di copertura statica resta valido. |
| **D5** UUID legacy/titolo | 24 chiamate `get_entry_id.py`, 22 successi, 5 entry S13 presenti; nessuna rigenerazione di ID legacy osservata. | Il campione non esercita i 10 ID non riproducibili; non conclude nulla contro D5. |
| **D6** contratto ready/delta | Writer S13 legge 5 ready-file, ma non riesce a completare per troncamenti/limiti/tool discovery; crea un helper e chiede intervento. Non è osservato un merge errato di delta, ma il percorso di applicazione viene bloccato. | Evidenza di frizione, non prova di ambiguità di campo. |
| **D7** contratto A e delega | S08 gestisce correzioni source-A in vecchia modalità diretta; nessuna sessione mostra un claim A passato a Research e modificato dal figlio. | Non esercitato; rimane rischio da testare. |
| **D8/D9** declog, splitter, originali | Nessuna chiamata declog e una sola `split_extracts.py` (in build) nel perimetro; il campione è quasi tutto source C/A, non dump B. | Non valutabile empiricamente in questi 63 record. |
| **D10** trail e riferimenti | S13: la riga di trail con `summary` delle cinque entry è stata scritta (edit seq 533) e non è nella cache corrente; le entry ci sono. S08/S06 hanno righe presenti. | Evidenza diretta di discrepanza di tracciabilità; causa ultima non determinabile dal DB. |
| **D11** `show_ready.py`/troncamento | Writer S13 si scontra con il limite di linea (read trunc); crea `split_claims.py` e chiede all'utente di eseguirlo; 385 read troncati in totale. `show_ready.py` è usato solo in build (12 chiamate), non dai Writer del campione (v2.2.5). | Evidenza forte per il problema di lettura; l'efficacia della correzione attuale non è testata su batch reale. |
| **D12** catena/status duplicati | Guide/cache rilette in 6–8 sessioni per famiglia in S12/S13; version gate 3 letture in S08 contro 1 in S12/S13. Non emerge una classificazione errata di status, ma il costo di contesto ripetuto è misurabile. | Duplicazione operativa confermata; equivalenza semantica degli status non valutata. |
| **D13–D16** portabilità/permessi/V2 | Sessioni storiche Windows con `Copy-Item`, `Rename-Item`, `Get-Content`, `Set-Content`, `Get-ChildItem`, `$p=...`, `cmd`, `python -c`; 37 errori permesso e tentativi di aggiramento; Writer S13 cerca tool browser/MCP; S14 v2.2.6 usa Rename/Remove con successo. | Dimostra dipendenza Windows e frizione allowlist nel passato; nessun dato Linux, nessuna prova sui permessi V2 correnti. |
| **I1/I4/O1/O2** riletture, coordinamento, lavoro meccanico | 344 read extra sullo stesso percorso, 91 duplicati esatti su tutto il progetto (33 nella stessa sessione), 28 validate/ids in S08, 37 errori permesso, 57 operazioni annidate, 100 edit cache manuali; 3 sessioni Writer (riparazione, fallimento con sostituzione del padre, probe). | Evidenza quantitativa di lavoro ripetuto/meccanico; il nesso causale con i token totali è correlazionale, non sperimentale. |
| **I2/I3** fan-out, budget, loop | Max 8 stream in S13, 8 sessioni/9 messaggi a max step, 32 sequenze di errori, 1 retry provider; nessun `websearch` duplicato esatto. | Fan-out e step cap osservati; non c'è controfattuale seriale per dire che il fan-out sia stato inefficiente in token. |

## 10. Limitazioni dell'analisi

1. **Perimetro**: solo 63 sessioni del progetto; le altre 100 sessioni del DB e i due progetti MSFS diversi non sono stati analizzati. Non ci sono legami padre/fork esterni, ma non si può escludere che l'utente abbia copiato manualmente contesto da sessioni esterne.
2. **Recupero incompleto**: S05 mostra cinque figlie create alle 13:16:28 prima del primo messaggio conservato delle 13:19:02 (min seq 201) e nessuna chiamata `subagent` collegata; i dati del progetto sembrano incompleti per eventi precedenti o il DB conserva solo una proiezione. Cinque figlie non collegate non hanno token, ma la loro esistenza prova un buco di copertura.
3. **Snapshots testuali assenti**: il DB non conserva il prompt effettivo né il contenuto della cache a ogni data; `instruction_state` contiene solo contesto core. La correlazione con il changelog è temporale per versione/data, non prova che il prompt esatto corrispondesse alla voce del changelog.
4. **Token non omogenei**: `big-pickle` non espone reasoning separato, `deepseek` sì; non si può confrontare output/reasoning tra i modelli, né sommare input, output, reasoning e cache read in un unico totale. `cache_write` e `cost` sono zero in tutte le righe. Il residuo di rollup non attribuibile (84.792/23.621/3.005/1.177.408) non ha una spiegazione nel DB.
5. **Tempi**: non esistono timestamp per singolo tool; `completed - streamed` raggruppa tool, latenza e attese; `question` può includere altre operazioni locali nello stesso step; `streamed - created` approssima la generazione ma include latenza provider. I gap umani sono pause tra messaggi, non tempo di riflessione misurato. Le righe `session_v2.time_updated` possono essere aggiornate giorni dopo (S02, S09, S15).
6. **Lavoro completato**: la presenza degli ID e delle righe di trail nella cache corrente e gli exit code dei validatori provano che quelle modifiche esistono oggi, non che il contenuto di ogni entry sia vero o che tutte le prove citate siano corrette; non ci sono diff Git per sessione (S02/S12 build includono commit/push non ricostruiti completamente).
7. **Privacy**: il documento riporta solo aggregati, ID di sessione brevi, percorsi di progetto normalizzati e brevi estratti di stato; nessuna credenziale, username, chat completa o dato personale.

## 11. Metriche proponibili per i benchmark futuri

Per ogni esecuzione (e per famiglia, contando una sola volta le figlie) registrare:

- **Token e modello**: input, output, reasoning separato solo se il provider lo fornisce, cache read/write, compattazioni (numero e token), modello/provider, versione prompt, commit della cache; non usare `cost=0` come assenza di costo.
- **Tempo**: orizzonte root, stream modello somma/unione, post-stream locale, attesa question, attesa subagent, gap umani, tempo di coda; distinguere sempre parete, lavoro parallelo e attesa umana.
- **Deleghe**: chiamate `subagent` richieste/completate/fallite, figlie create/orfane, max stream concurrent, massimo Research simultanee, durata per figlia, tasso di risposta `silent`/`unknown`.
- **Tool e contesto**: chiamate dirette e annidate per tool, output troncati, read ripetuti per percorso/sessione/famiglia, signature di ricerca duplicate, profondità di slice, numero di riletture della guida/cache per famiglia, dimensione massima di contesto.
- **Affidabilità**: errori per categoria (permessi, auth, HTTP, anchor, binari, timeout), retry, sequenze di errori, step cap, stop/ripresa, domande all'utente, interventi manuali, esiti finali dei gate (`exit` 0/1), eventuali ripristini.
- **Output di lavoro**: entry aggiunte/aggiornate, righe di trail, cross-reference, differenze nel JSON, validazione finale `OK`, entrate mancanti nel trail, file staging residui, relazione fra entry e trail; verificare la corrispondenza tra report dell'agente e cache finale.
- **Benchmark controllati**: fissare task ripetibili (source-C batch 1/5, correzione A, dump B corto, riparazione anchor, file lungo con troncamento) e confrontare seriale vs fan-out, delega Writer vs applicazione diretta, versioni di prompt/modello con la stessa cache e lo stesso SDK; misurare costo per task completato e per validazione superata, non solo token o durata.
