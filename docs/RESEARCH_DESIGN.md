# DRAFT — Contratto di ricerca e verifica (CP03.02: Research e Source Scout)

**Stato: DRAFT, non vincolante — in attesa della revisione congiunta.**
**Data: 19 dicembre 2026 · Baseline: [`docs/AUDIT.md`](AUDIT.md), [`docs/BEHAVIORAL_AUDIT.md`](BEHAVIORAL_AUDIT.md), [`docs/CACHE_UPDATE_DESIGN.md`](CACHE_UPDATE_DESIGN.md).**

Questo documento progetta responsabilità, contratti, coordinamento e passaggio dei risultati per **MSFS-Research-SubAgent** e **MSFS-Source-Scout**. Non implementa, non modifica agenti, utility o configurazioni e non ripete il contratto di applicazione della cache già definito in `CACHE_UPDATE_DESIGN.md`. Triage resta invariato salvo evidenze; Writer e motore Python restano i proprietari dell'integrazione e dell'applicazione descritti nel documento CP03.01.

**Aggiornamento CP04.00:** recepite integralmente le raccomandazioni di `PERMISSION_DESIGN.md` §8: l'assenza di evidenza non è prova di impossibilità; ipotesi, workaround e proposte sperimentali sono ammessi se esplicitamente etichettati; `outcome` distingue anche `experiment-failed` come esito semantico fuori dalla cache; formato cache e definizioni degli status restano invariati. Implementazione nelle milestone contratti/prompt di [`ROADMAP.md`](ROADMAP.md).

## 1. Principi e confini

### 1.1 Tre livelli applicati alla ricerca

| Livello | Responsabilità |
|---|---|
| **Decisione semantica — Research/Scout** | Formulare la domanda, scegliere e interpretare le fonti, etichettare status/confidence, riconoscere silenzio, conflitto, limiti e necessità di escalation; produrre risultati strutturati |
| **Esecuzione deterministica — utility Python** | Fornire viste e candidati dalla cache, schema/guida in forma macchina, version gate SDK su richiesta effettiva, registro delle evidenze e degli artifact, validazione dei payload, deduplica per locator/hash, round-trip dei riferimenti |
| **Coordinamento deterministico — utility Python** | Contare budget e tentativi, tracciare work item e stati, riusare artefatti/risposte già acquisite nella stessa run, determinare quando un item è coperto o richiede escalation, serializzare/parallelizzare i brief senza polling degli agenti |

Gli agenti non devono: leggere ripetutamente guida e cache intere, ricalcolare il version gate, copiare lunghi payload tra Research, Updater e Writer, gestire a mano file `ready`, eseguire cicli di attesa, deduplicare per stringa l'intera conversazione. Possono però accedere direttamente alle informazioni che servono alle loro decisioni semantiche: Research e Scout non dipendono da riepiloghi dell'Updater.

### 1.2 Confini invariati

- **Triage** continua a leggere estratti senza cache, verifica o ricerca; non viene modificato.
- **Research** non applica modifiche alla cache, non scrive entry finali, UUID nuovi, relazioni o Edition Trail e non delega ad altri agenti. Può citare UUID di entry esistenti come riferimenti in `cacheObservations`/evidence; la generazione di nuovi UUID resta riservata al processo di integrazione Writer/utility di CP03.01. `research-result` è il risultato strutturato di verifica, non un `change-set`: il Writer lo legge, decide l'integrazione e produce il change-set applicabile.
- **Source Scout** verifica esclusivamente la fonte assegnata, non consulta altre rung, non scrive e non delega.
- **Updater** classifica A/B/C, sceglie quando serve escalation/consultazione utente, coordina le deleghe e riceve solo riferimenti, conteggi, flag e sintesi; non sintetizza fonti né riscrive risultati.
- **Writer** legge direttamente i `research-result` referenziati per deduplica e integrazione e li trasforma nel `change-set` di CP03.01; l'integrazione non fa parte di Research.
- **Utility** non formula domande, non giudica l'attendibilità di una fonte e non sostituisce la ricerca con un ranking semantico opaco. Un indice/cache deterministico propone locator e candidati, non decide la verità. I servizi riusabili (lookup cache, version gate, lookup fonti) restano primitivi indipendenti: `plan-msfs` potrà usarli in lettura senza essere costretto al workflow di aggiornamento cache né a spawnare Research/Writer.

## 2. Matrice delle responsabilità

Legenda natura: **S** semantica; **D** deterministica; **M** mista con confine esplicito.

| Responsabilità | Oggi | Proposta | Natura | Garanzie da preservare | Rischio/regressione |
|---|---|---|---|---|---|
| Classificare richiesta/ambito e decidere se serve ricerca, aggiornamento o semplice risposta | Updater | **Updater** | S | Contratti A/B/C; decisione utente | Nessuna; non spostare in utility la scelta del significato |
| Formulare domanda di ricerca e verificare i fatti | Research/Scout | **Research** (e **Scout** per il proprio rung) | S | Catena delle fonti, status onesti, fonti reali | Delegare all'utility la formulazione o l'interpretazione delle prove |
| Version gate SDK lazy e condiviso | Updater legge `version.txt` + release notes e passa testo; S08 lo ripete 3 volte | **Utility** esegue il gate automaticamente al primo uso che lo richiede e lo condivide per il resto della run; gli agenti ricevono `versionGateRef`; fast path cache-only non contatta il remoto | D | Un solo gate per run; confronto tra versione SDK installato, versione docs locale quando identificabile, versione online e disponibilità effettiva delle singole risorse; nessun gate duplicato | La versione SDK non certifica implicitamente la freschezza di ogni documento/sample; parsing/offline fallito = `unavailable`, mai “pari”; configurazione anche Wine/Proton |
| Leggere guida, schema e regole a ogni sessione | Research/Writer/Scout (letture ripetute) | **Utility** espone schema/regole in forma macchina e un riassunto delle invarianti; il testo integrale resta consultabile su richiesta | M | La guida resta legge; validazione conforme alla versione | Un riassunto incompleto può far violare il contratto: deve essere generato dalla stessa versione usata dal validatore |
| Recuperare conoscenza dalla cache per la ricerca | Ogni agente legge/grep su cache intera o slice, ripetendo guide/cache tra padre e figli | **Utility** fornisce `cache-lookup` strutturato su scansione deterministica in memoria dei 65 record attuali: candidati per categoria/query, entry completa solo quando serve, citazioni `category N — title`, impronte e `viewRef`; interfaccia sostituibile in futuro, senza FTS/DB subito; **Research/Updater** valutano semanticamente i candidati | M | Cache come punto di consultazione primario per efficienza; citazioni reali; nessuna lettura indiscriminata; nessuna modifica | Un candidato non è automaticamente un hit sufficiente; un lookup troppo rigido può nascondere entry; un lookup semantico opaco deciderebbe al posto dell'agente |
| Recuperare documenti SDK e fonti remote | Scout/Research con `read`/`grep`/`webfetch`/`websearch` ripetuti | **Agenti** scelgono fonte e query; **Utility** conserva per la run sorgenti acquisite, consultazioni ed evidenze per locator/hash e riusa artefatti già acquisiti; per verificare il riuso usa i metadati/hash del registro senza riscaricare | M | Citazione precisa `file:line`/URL; contenuto non alterato; tre stati distinti: fonte acquisita, fonte consultata, evidenza semanticamente verificata | Caching di pagine remote può invecchiare; serve timestamp/TTL e refresh esplicito; non nascondere contenuti auto-generati |
| Definire gerarchia, autorità e sufficienza delle prove | Research raccoglie fonti; Scout riporta un solo rung; numerazione diversa tra prompt | **Research/Scout** mantengono ordine di consultazione `cache` → `sdk-sources` → `sdk-docs-samples` → `official-remote` → `community` e autorità dell'evidenza distinta dalla rung di consultazione; **Utility** conserva `rung`, locator, evidenceRef | S + D | Ordine della catena; DevSupport ufficiale; quote brevi; sufficienza valuta applicabilità MSFS2020/2024, versione SDK pertinente, contraddizioni/superamenti, condizioni e limiti del claim | La cache, consultata per prima, può derivare da fonti di autorità diversa; gli alias numerici legacy seguono il contratto originario di ciascun agente, senza conversione globale; utility non deduce “fonte migliore” da URL |
| Decidere status, statusValues, confidence, note e esiti `unknown`/`silent` | Research/Scout | **Research/Scout** | S | Scala guide; `fact (cited)` solo con citazione reale; `inferred`/`unknown` distinti; confidence solo se la fonte la esprime | Gli esiti sono distinti: fonte silenziosa (accessibile ma senza risposta) ≠ fonte non accessibile ≠ ricerca incompleta ≠ errore tecnico; l'utility valida enum ma non certifica verità |
| Percorsi adattivi e cache hit sufficiente | Regole simili ma non identiche tra Planner/Research/Scout | **Updater** sceglie fast path (lookup utility, nessuno spawn Research obbligatorio), standard path (Research per verifica semantica) o deep path (Research+Scout per evidenze complesse). La valutazione del candidato resta semantica: mai hit automatico da lookup | S/M | Evitare costo fisso di Research su task banali; non elevare `unknown` o candidato a fatto; policy status forti da verificare | Policy troppo stretta causa fan-out inutile; troppo larga declassa accuratezza; il fast path non deve diventare giudizio implicito dell'utility |
| Decidere, autorizzare e attivare escalation Source Scout | Updater/Research con regole euristiche | **Research propone** l'escalation; **Updater autorizza e coordina** la delega; **Utility** traccia deterministicamente motivo, riferimenti, stati e budget, senza assumere capacità di dispatch/scheduling/ripresa subagenti V2 non ancora verificate | M | Fan-out solo per motivo, un solo Brief per fonte, tetto concorrenza; escalation ordinaria entro limiti autorizzati senza ulteriore intervento umano | Evitare fan-out automatico per ogni entry e attese dell'ultimo elemento; non attribuire all'utility capacità runtime non provate |
| Consolidare risultati di più Scout | Updater/Research | **Research** consolida i `scout-result` referenziati in un unico `research-result` (approvato); Updater non fa sintesi; Scout non parla direttamente al Writer | S | Ordine di priorità delle fonti, autorità, conflitti visibili, provenienza per finding | Giro di consolidamento aggiuntivo previsto solo per escalation; tempi/step misurati |
| Eseguire ricerche/letture duplicate nella stessa run | Agenti separati ripetono fetch/grep/guida | **Utility** deduplica per locator/hash normalizzato, riusa sorgenti/evidenze/brief e mostra `alreadyKnownRef` con timestamp; **agenti** possono rifiutare il riuso se serve freschezza | M | Nessuna citazione duplicata; hash identifica l'artifact acquisito senza riscaricare; trasparenza del riuso e distinzione acquisita/consultata/verificata | Riuso di contenuto obsoleto o di fonte cambiata; serve TTL/refresh esplicito e registrazione dell'ora |
| Scrivere file ready/JSON intermedi e trasmetterli integralmente | Research/Writer; Updater riceve/ritrasmette | **Utility** registra `research-result` e `scout-result` come artifact strutturati; Writer riceve riferimento e lo legge direttamente; Updater riceve solo sintesi/flags | D per trasporto; S per contenuto | Output completo e citabile; nessun troncamento; niente perdita di fonti | Non esporre solo un sommario al Writer; l'accesso diretto al dettaglio resta obbligatorio per deduplica e status |
| Misurare il budget di consultazioni | Ricercatori leggono il proprio contatore; Scout `~3` per brief | **Utility** registra consultazioni/evidenze per brief e segnala `budgetReached`; i valori storici (~5 Research, ~3 Scout) restano parametri da calibrare con benchmark, non limiti rigidi indipendenti dalla complessità; l'agente decide stop/unknown | D + S | Nessun loop; nessuna attesa artificiale; contabilizzazione tramite tool nativi subordinata alla verifica V2 | Il conteggio non deve abolire la scelta di fermarsi; un limite fisso può tagliare ricerche complesse o sprecare budget su quelle semplici |
| Scrivere cache, entry, UUID, relazioni, edition trail | Research/Writer/Updater | **Nessuna capability** per Research/Scout; resta Writer ordinario e Updater strutturale in CP03.01 | S/D | Separazione decisione/applicazione; nessun accesso in scrittura | Il contratto deve rifiutare output che tentano campi di cache; verifica permessi in fase dedicata |
| Servizi deterministici riusabili da `plan-msfs` | Planner usa cache/SDK/web con letture proprie | **Utility** offre lookup cache, version gate e registro fonti come primitive indipendenti in lettura; il Planner può usarle senza workflow di aggiornamento cache, Research o Writer | D + M | Il riuso non impone un workflow né cambia il comportamento del Planner; nessun LLM/fornitore fisso | Un servizio accoppiato al workflow di cache penalizzerebbe il Planner; verificare che il riuso resti opzionale e testabile |
| Conservare risultati e diagnostica per audit/replay | File ready/ready viewer e conversazioni | **Utility** conserva artifact/evidence con ID, hash, versione guida, timestamp, `research-result` immutabile e ricevute concise | D | Riproducibilità, provenance, niente perdita dati tra sessioni | Retention/privacy e dimensioni; nessun contenuto personale o credenziale |

## 3. Contratti proposti

### 3.1 Separazione tra contributo semantico e metadati software

Gli agenti forniscono un **draft semantico versionato** (`draftVersion: 1` e `contract` es. `research-result`/`scout-result`): domanda/finding, claim draft, fonti/evidenze con locator e citazione breve, `status`/`statusValues`, `confidence` solo se dichiarata, note/limiti, esito di conflitto/silenzio, scelta tra opzioni di escalation. L'utility valida il draft e genera un **envelope immutabile** con `contractVersion: 1`, `workItemId`, `requestId`, `resultId`, `scoutResultId`, `versionGateRef`, `evidenceRef`, `viewRef`, hash/digest, timestamps, conteggi di budget, riferimenti a guide/schema, nomi file/staging, ricevute e diagnostica. Il draft non contiene mai questi metadati generati; la versione del contratto e la versione dello schema guida sono registrate nell'envelope. Nessun agente compila manualmente hash, UUID, timestamp o percorsi di artifact.

### 3.2 `research-request` / contesto preparato

Input semantico fornito dall'Updater: `question`, `scope`, `requestContract` (A/B/C; per A il testo esatto resta nella richiesta di cache), `itemRef`, eventuali `constraints` (data range, fonti richieste/escluse, cache-only), percorso scelto (`standard` o `deep`; il fast path avviene prima dello spawn Research). Il motore allega automaticamente: `viewRef` della cache, schema/guida corrente, budget, eventuali `evidenceRef` già presenti nella run. Il `versionGateRef` è risolto automaticamente al primo uso effettivo che lo richiede e riusato per la run; un fast path o percorso cache-only non contatta necessariamente il remoto. Il contesto restituito all'agente è **limitato**: regole e schema rilevanti, candidati cache con titolo/stato/citazione e gate solo se necessario, non l'intero file JSON.

Regole: non si passa testo del dump o conversazione completa; Research non riceve autorità A come proprio giudizio, solo il claim da citare se serve. `cache-only` non autorizza a inventare: un mancato hit resta `unknown`.

### 3.3 `research-result` (uguale al contratto CP03.01, arricchito dai riferimenti)

```json
{
  "contract": "research-result",
  "draftVersion": 1,
  "requestRef": "work-item-03",
  "findings": [
    {
      "claimDraft": "Illustrative claim verified against the local SDK and official docs.",
      "evidence": [
        {"rung": "sdk-sources", "source": "local SDK file.py:54", "snippet": "example excerpt"},
        {"rung": "official-remote", "source": "official docs URL", "snippet": "example excerpt"}
      ],
      "status": "`fact (cited)`",
      "statusValues": ["fact (cited)"],
      "confidence": null,
      "notes": "No source-stated confidence.",
      "flags": []
    }
  ],
  "contradictions": [],
  "cacheObservations": [{"entryId": "00000000-0000-0000-0000-000000000000", "title": "Example candidate", "relation": "candidate-update"}],
  "openQuestionCandidates": [],
  "limitations": ["Example payload only."],
  "scoutRefs": []
}
```

`research-result` è il risultato di verifica (draft semantico validato e sigillato dall'utility in envelope): non contiene `entry` finale, `id` di nuove entry, `category` definitiva, `related`/`crossReferences` applicabili, trail o operazioni di scrittura, che spettano al Writer nella costruzione del `change-set`. Può contenere UUID di entry **esistenti** come riferimenti in `cacheObservations`/evidence (`entryId`); la generazione di nuovi UUID resta riservata al processo di integrazione. Le `cacheObservations` sono suggerimenti, non deduzione finale. Se un risultato deriva da fonti multiple, ogni finding conserva l'elenco evidence completo con `rung`; un conflitto non viene appiattito in una sola fonte. Confidence è `low`/`high`/`null` solo se esplicitamente dichiarata.

### 3.4 `scout-request` e `scout-result`

`scout-request` semantico: `question`, `sourceRung` esplicito con etichetta canonica (`cache`, `sdk-sources`, `sdk-docs-samples`, `official-remote`, `community`), `parentRef`, `scope` minimo e motivo dell'escalation. L'utility normalizza le etichette; i vecchi numeri 1–5 restano alias di lettura interpretati secondo il contratto originario di ciascun agente, mai una conversione globale ambigua. Allega `versionGateRef` solo se/quando il rung lo richiede, `evidenceRef` già presenti e budget.

```json
{
  "contract": "scout-result",
  "draftVersion": 1,
  "requestRef": "scout-04",
  "sourceRung": "official-remote",
  "outcome": "findings",
  "findings": [
    {
      "claim": "Example finding from the assigned source.",
      "evidence": [{"source": "official docs URL", "snippet": "example excerpt"}],
      "status": "`fact (cited)`",
      "statusValues": ["fact (cited)"],
      "confidence": null,
      "notes": ""
    }
  ],
  "contradictionsWithinSource": [],
  "limitations": ["Only the assigned source was checked."]
}
```

`outcome` distingue esplicitamente: `findings` (risposta trovata), `silent` (fonte accessibile ma senza risposta pertinente), `source-unavailable` (fonte non accessibile), `incomplete` (budget/ricerca non conclusi), `technical-error` (errore tecnico); `experiment-failed` è un esito semantico del draft/proposta fuori dalla cache (CP04.00), non uno status nuovo della cache. Solo `silent` è una risposta negativa della fonte; gli altri non vanno presentati come silenzio. `unknown` non significa impossibilità. Scout non scrive cache, non genera nuovi UUID e non produce entry; il consolidamento delle fonti in un `research-result` è semantico e spetta a Research (approvato).

### 3.5 Evidenze e artifact

`source-evidence` è un record gestito dall'utility con `locator` canonico (`category + entryId/title`, `file:line`, URL), tipo di fonte, `rung`, timestamp di acquisizione, versione SDK/guida se pertinente, hash del contenuto/snippet; agenti possono creare una proposta di evidenza con citazione breve ma non uno status autorevole “certificato”. Il record conserva la citazione per il Writer; l'utility può rilevare lo stesso locator/hash e restituire `alreadyKnownRef`, ma non decide se due tesi sono semanticamente equivalenti.

### 3.6 Ricevute verso gli agenti e passaggio al Writer

- **Research → Writer**: l'utility registra `research-result` immutabile e restituisce `resultRef`; il Writer apre direttamente il risultato completo tramite il motore, non tramite l'Updater. Il Writer vede evidenze, contraddizioni, limiti e osservazioni cache.
- **Scout → Research**: i `scout-result` sono referenziati in `scoutRefs`; Research li legge direttamente, conserva autorità/ordine delle fonti e produce il risultato consolidato. L'Updater non riscrive i finding.
- **Updater**: riceve ricevute concise con `resultRef`, `itemRef`, conteggi finding/conflitti/limiti, flag `needsEscalation`, `cacheSufficient`, esito esplicito (`findings`/`silent`/`source-unavailable`/`incomplete`/`technical-error`/`needsDecision`) e eventuale azione suggerita; dettaglio completo su richiesta. Non riceve il JSON integrale né la conversazione di ricerca.
- **Errori**: codice stabile, campo/path, messaggio breve, `detailsRef`; es. `E_PAYLOAD_SCHEMA`, `E_UNSUPPORTED_STATUS`, `E_BUDGET_REACHED`, `E_SOURCE_ACCESS`, `E_VERSION_GATE_UNAVAILABLE`, `E_CACHE_VIEW_STALE`. Errori di fonte/accesso non diventano automaticamente `unknown` silenzioso: il risultato dichiara limitazione e motivo.

## 4. Recupero dalla cache, version gate e riduzione della duplicazione

### 4.1 Perché e come efficientare la cache

Evidenze comportamentali: 142 letture della cache tra tutti gli agenti; guide/cache rilette in 6–8 sessioni per famiglia in S12/S13; 344 read extra sullo stesso percorso nella stessa sessione; Research 74 read (55 troncati), Scout 59 read (35 troncati). Il problema non è solo il numero di agenti ma la rilettura non coordinata di guide, cache e fonti.

Proposta deterministica:

1. **Schema/guida come contratto macchina**: l'utility deriva riassunto operativo + validatore dalla versione corrente della guida. Research/Scout possono consultare il testo integrale su richiesta, ma non devono rileggere 20–30 KB a ogni sessione. Il payload invalido restituisce solo regola e campo interessati.
2. **Cache lookup strutturato**: per i 65 record attuali si parte da una ricerca deterministica in memoria (filtri per categoria/titolo/ID/tag e scansione testuale) dietro un'interfaccia sostituibile in futuro se i benchmark dimostreranno necessità di FTS, database o indici persistenti. Risultato paginato con candidati compatti (titolo, stato, motivo del match, citazione), `includeFull` solo su richiesta, `categoryTitle`, filtri `statusValues`, tetto risultati e `viewRef`; non usa embedding né giudizi semantici impliciti. Non sostituire la burocrazia degli agenti con quella del software.
3. **Condivisione tra padre e figli**: il contesto preparato per l'item include `cacheViewRef` e candidati già filtrati per il quesito; l'Updater non ritrasmette la cache al Writer; Writer e Research accedono alla vista/entry con ID e possono richiedere la versione integrale. Ogni entry restituita cita `category N — title` e ID.
4. **Nessuna cache stale**: le viste hanno hash/versione della cache; una vista superata restituisce `E_CACHE_VIEW_STALE` e il motore fornisce una nuova vista, non un risultato silenziosamente vecchio. Il Writer in CP03.01 applica contro la propria vista; Research non applica modifiche.

### 4.2 Version gate SDK lazy e condiviso

- **Un solo proprietario deterministico, su richiesta effettiva**: il motore esegue il gate automaticamente al primo uso che lo richiede (Research/Scout su rung SDK/docs, o Planner via servizio riusabile) e lo condivide per il resto della run. Se il task si risolve con la sola cache, non contatta la documentazione remota. Configura il percorso SDK (`Documentation`, `Samples`, file versione) con configurazione centralizzata compatibile Windows/Linux, inclusi prefix Wine/Proton; confronta le versioni con ordinamento semver esplicito e produce `versionGateRef`.
- **Distinzioni obbligatorie**: il gate registra separatamente versione dell'SDK installato, versione della documentazione locale quando identificabile, versione pubblicata online e disponibilità effettiva delle singole risorse/documenti/samples. La versione SDK non certifica implicitamente la freschezza di ogni documento o sample; un gate “pari” non dichiara disponibile una pagina mancante.
- **Distribuzione e fallback**: `versionGateRef` è automaticamente accessibile a Research/Scout senza rileggere `version.txt` o ripetere il fetch; Scout non riesegue il gate; l'Updater non lo ricalcola. Timeout, offline, pagina non raggiungibile o parsing fallito → stato `unavailable` con motivo, mai “equal” inventato; la scelta di usare documentazione locale in assenza di gate è semantica e tracciata. TTL per run e refresh per nuova run/config.
- **Regressioni coperte**: SDK locale più nuovo, online più nuovo, pari, file mancante, docs locali non identificabili, risorsa mancante, release note irraggiungibile/malformata, TTL/refresh, configurazione Windows/Linux e Wine/Proton; nessuna dipendenza da modello/provider.

### 4.3 Riuso di fonti, evidenze e richieste

- **Tre stati distinti**: `source-acquired` (artifact acquisito e registrato), `source-consulted` (letto/valutato da un agente), `evidence-verified` (evidenza semanticamente collegata a un finding). L'utility conserva locator canonico, hash, timestamp e stato; l'agente è proprietario della verifica semantica.
- **Hash senza nuovo download**: stessa URL normalizzata/`file:line`/entry ID + hash del contenuto già acquisito → stesso `evidenceRef`/`alreadyKnownRef` senza riscaricare la risorsa; il riuso si basa sui metadati/hash del registro. Una richiesta può forzare `refresh: true` se la fonte può essere cambiata; timestamp/TTL espliciti.
- **Brief e risposte condivisi**: due Scout non ricevono lo stesso source brief due volte se l'Updater/Research riusa il reference; un esito già noto non viene richiesto di nuovo senza nuova informazione/versione; il riuso di evidenze non equivale ancora a verifica semantica.
- **Tetti e paginazione**: lookup cache, snippet e risposte hanno limiti di token/righe; l'agente richiede solo i dettagli mancanti. Diagnostica completa su richiesta.
- **Cosa resta semantico**: decidere se un candidato è sufficiente, se due fonti si equivalgono, se una contraddizione è reale e se un risultato è applicabile/valido per il compito. L'utility può mostrare duplicati testuali/hash, non equivalenti semantici.

## 5. Ricerca, escalation e parallelismo

### 5.1 Percorsi adattivi e sufficienza semantica

Non ogni item richiede uno spawn Research. L'Updater sceglie il percorso in base alla richiesta, e l'utility fornisce i mezzi deterministici:

- **Fast path**: lookup cache tramite utility, senza spawn obbligatorio di Research; un agente con responsabilità semantica valuta il candidato e, se basta, chiude senza ricerca esterna. Un candidato restituito dal lookup non è automaticamente un hit sufficiente; la valutazione resta semantica. Se il candidato non basta o serve integrazione/verifica, si passa allo standard.
- **Standard path**: Research quando serve verifica semantica; consulta prima la cache e, se sufficiente, produce il risultato citabile; altrimenti segue la catena con snippet brevi, locator reali e batch di ricerche indipendenti nello stesso turno. Ricava il contesto dal motore; il version gate scatta solo se il percorso lo richiede.
- **Deep path**: Research più Source Scout quando complessità, conflitto o alto impatto giustificano fonti indipendenti (§5.2).

La sufficienza di un'evidenza non dipende solo dallo status. Distinguere sempre **ordine di consultazione** (la cache è il primo punto per efficienza) da **autorità dell'evidenza** (una entry cache può derivare da fonti con autorità diverse). La valutazione considera: applicabilità a MSFS 2020 o 2024, versione SDK pertinente quando nota, contraddizioni o informazioni superate, condizioni e limiti di validità del claim. Per una policy preliminare (da confermare con benchmark), `fact (cited)`/`empirical` sono forti per il claim che citano, `user-typed (authoritative)` soddisfa solo il mantenimento di una dichiarazione A e non una verifica esterna, mentre `fact (memory)`, `inferred` e `unknown` richiedono verifica mirata per un nuovo claim salvo richiesta esplicita cache-only. Negli status composti un elemento debole non viene nascosto da uno forte.

### 5.2 Criteri di escalation e ruoli

L'escalation è una decisione semantica motivata, registrata dall'utility (`escalationReason`); non è il default per entry. Si attiva solo quando almeno una condizione è vera:

- Research restituisce `unknown`/nessuna evidenza sufficiente o evidenze conflittuali tra loro;
- il claim è ad alto impatto (cambio di comportamento/API/SDK, procedura distruttiva, conflitto con entry forte);
- l'utente o l'Updater chiede esplicitamente verifica profonda o più fonti indipendenti;
- una decisione dipende da due o più fonti primarie indipendenti e una singola consultazione seriale non basta;
- una fonte locale/remota è ambigua e serve un controllo mirato su un rung specifico.

Non si attiva se un singolo lookup/lettura mirata può risolvere, se il fast path/cache hit è già sufficiente, o “per ogni entry” per abitudine. **Ruoli distinti**: Research propone l'escalation; Updater autorizza e coordina la delega; l'utility gestisce deterministicamente riferimenti, stati e budget. L'escalation ordinaria entro i limiti già autorizzati non richiede necessariamente un ulteriore intervento umano. Il motivo e le fonti da consultare sono nel brief; non si ripete un rung già coperto con esito positivo salvo nuova evidenza.

### 5.3 Parallelismo preservato senza spreco

- **Un solo Research per item** nel percorso standard; più item concorrenti sono coordinati dall'utility (stato, conteggi, limiti) senza polling LLM. Il fast path non spawna Research; il deep path aggiunge Scout solo se autorizzato.
- **Fan-out Scout per fonte** solo per un'escalation approvata: un brief per fonte (2–5), esecuzione parallela dove le fonti sono indipendenti, salvando i `scout-result`; non un fan-out 5×N automatico. Tetto di concorrenza e coda sono coordinati deterministicamente; nessuna attesa dell'“ultimo elemento” o soglia numerica che blocchi item singoli.
- **Routing**: Research/Updater decide quali fonti includere in base al motivo (2–5, saltando un rung già coperto). Scout non può passare ad altre fonti; un esito `silent` è una risposta valida e distinta da unavailable/incomplete/error.
- **Consolidamento (approvato)**: dopo i brief, **Research** legge i `scout-result` referenziati, conserva ordine/priorità e autorità delle fonti e produce il `research-result` finale con provenienza per finding. L'Updater non sintetizza e il Writer non certifica la ricerca.
- **Confine runtime V2**: non si assume ancora che l'utility possa eseguire direttamente dispatch, scheduling o ripresa dei subagenti OpenCode V2; queste capacità richiedono verifica effettiva del runtime. Nel contratto l'utility traccia riferimenti, stati e budget; l'orchestrazione effettiva resta soggetta a quella verifica.
- **Fallimenti**: `provider.auth`/timeout/diniego di un figlio non diventano una verità: l'utility registra l'esito `source-unavailable`/`technical-error`/`incomplete` per brief; l'agente decide se continuare con le fonti disponibili o dichiarare limite. I 11 errori auth storici v2.0.14 sono un problema di provider/permessi, non un modello da riprodurre.

### 5.4 Budget, stop e ritorno

I valori storici (Research ~5 consultazioni per item; Scout ~3 per brief) restano **parametri iniziali da sottoporre a benchmark**, non limiti rigidi indipendenti dalla complessità del task. L'utility conta le operazioni e restituisce `budgetRemaining`/`budgetReached`; l'agente decide se fermarsi con `unknown`/limite o proporre escalation. La contabilizzazione attraverso tool nativi OpenCode è subordinata alla verifica dell'integrazione V2. Non ci sono retry in loop: un errore di accesso identico senza nuova informazione non viene ritentato e il motore riusa l'errore registrato nella run. L'Updater non fa polling: riceve una ricevuta/evento con esito distinto (`findings`, `silent`, `source-unavailable`, `incomplete`, `technical-error`, `needsDecision`).

## 6. Integrazione con CP03.01 e ciclo dei risultati

```mermaid
flowchart LR
    U[Updater: classifica e decide item] -->|fast path| F[Utility: cache lookup]
    F -->|candidato valutato semanticamente| U
    U -->|standard/deep: workItemRef + scope| M[Utility: contesto, cache view, version gate lazy]
    M --> R[Research]
    R -->|cache lookup + verifica/gate se serve| M
    R -->|research-result| S[(Artifact store)]
    R -. escalation proposta .-> U
    U -->|autorizza e coordina; brief per fonte| S1[Source Scout]
    M --> S1
    S1 -->|scout-result ref| S
    S -->|refs da consolidare| R
    R -->|research-result finale ref| U
    U -->|solo ref + flags| W[Writer]
    S -->|accesso diretto completo| W
    W -->|change-set| X[Utility CP03.01 apply]
```

- Il Writer legge il `research-result` completo direttamente dal motore; l'Updater non lo rimbalza. Il `change-set` di CP03.01 resta l'unico input di applicazione; Research/Scout non hanno capability di apply.
- Compatibilità locale con `docs/CACHE_UPDATE_DESIGN.md` verificata sui campi condivisi: `research-result` conserva `contract`, `requestRef`, `findings`, `contradictions`, `cacheObservations`, `limitations`; `draftVersion`/`rung`/`outcome` sono estensioni semantiche del draft che l'utility sigilla nell'envelope `contractVersion: 1`. Ogni futura modifica a uno dei due documenti richiede ri-verifica incrociata.
- I riferimenti `resultRef`/`scoutRef` sono immutabili e versionati; un aggiornamento della ricerca crea un nuovo result con parent/ref, non sovrascrive silenziosamente quello già letto dal Writer. Se il Writer ha già preparato un change-set su una vista precedente, l'apply CP03.01 rileva la vista stantia e richiede reintegrazione.
- L'Edition Trail e la cronologia della cache appartengono a Writer/utility di applicazione; Research conserva la propria cronologia di richieste, gate, evidenze e risultati nel journal/artifact store, con retention da definire.
- Un item risolto in fast path non deve obbligatoriamente produrre un `research-result` né spawnare Research; se invece è un item di ricerca, anche un esito `cache-sufficient` produce un risultato citabile. Un item `unknown` produce limiti espliciti, non una entry per forza.
- **Riuso da `plan-msfs`**: i servizi di lookup cache, version gate e lookup fonti sono progettati come primitive indipendenti in lettura; il Planner può invocarli senza creare work item, spawnare Research/Scout o scrivere la cache. Il contratto `research-result` del flusso cache non impone al Planner il proprio workflow; eventuali estensioni condivise saranno opzionali e verificate separatamente.

## 7. Test, benchmark e decisioni aperte

### 7.1 Test di regressione

- **Provenienza e sufficienza**: ogni finding conserva rung/status/sources/quote/authority, contraddizioni e limiti; Scout non esce dal proprio rung; ordine di consultazione distinto da autorità; test su applicabilità 2020/2024, versione SDK, informazioni superate, condizioni/limiti; alias numerici legacy interpretati per contratto originario.
- **Percorsi adattivi**: fast path con lookup e valutazione semantica senza spawn Research; candidato non automaticamente sufficiente; standard path attiva Research solo se necessario; deep path solo con motivazione; nessun costo fisso di Research su casi banali.
- **Cache lookup**: ricerca deterministica in memoria sui 65 record attuali, senza FTS/DB iniziale; hit per ID/titolo/categoria/tag/query; assenza di hit non diventa fatto; paginazione e `viewRef` stantia; Research/Writer aprono l'entry completa quando serve; Updater riceve solo riferimenti/flags; interfaccia sostituibile testata con backend fittizio.
- **Version gate lazy**: solo cache → nessuna chiamata remota; primo uso SDK/docs esegue un solo gate condiviso; locale/online uguale, locale più nuovo, online più nuovo; SDK/docs locali/online e disponibilità risorsa distinte; SDK mancante, docs non identificabili, release note malformata/offline → unavailable; TTL/refresh; test Windows/Linux e Wine/Proton; nessuna dipendenza da modello/provider.
- **Escalation e consolidamento**: Research propone, Updater autorizza/coordina, utility traccia; fast path sufficiente non avvia Scout; escalation ordinaria entro limiti non richiede intervento umano extra; un brief per fonte; nessun fan-out per ogni entry; `outcome` distingue `findings`/`silent`/`source-unavailable`/`incomplete`/`technical-error`; Research consolida con priorità/autorità; fallimenti figli non diventano verità; budget senza loop.
- **Incertezza e ipotesi (CP04.00)**: assenza di evidenza non diventa impossibilità; ipotesi/workaround/PoC esplicitamente etichettati e separati dai fatti; `experiment-failed` come esito semantico fuori cache; `unknown`/`inferred`/`_notes` e formato/status cache invariati.
- **Parallelismo/coordinamento**: più Scout indipendenti in parallelo; coda e tetto rispettati; ultimo item completabile senza soglia artificiale; l'Updater non fa polling; le assunzioni su dispatch/scheduling/ripresa subagenti da parte dell'utility restano esplicitamente non verificate finché il runtime V2 non è testato.
- **Contratti e coerenza**: risultato conforme a schema CP03.01; draft semantico versionato distinto dall'envelope generato; `research-result` distinto da `change-set`; UUID esistenti ammessi come riferimenti, nuovi UUID/entry/operazioni rifiutati; messaggi lunghi e citation snippet non troncati nell'artifact; output concisi e dettagli su richiesta.
- **Compatibilità e riuso**: Planner/Scout e Triage esistenti non cambiano semantica; il riuso di lookup/gate da Planner non impone Research/Writer né workflow di cache; guida/versione schema allineate al validatore; verifica incrociata con `CACHE_UPDATE_DESIGN.md` locale.

### 7.2 Benchmark

Task ripetibili: fast path con cache hit forte, standard path con `unknown` reale, deep path con conflitto tra fonti, evidenza locale SDK, fonte `silent` vs `source-unavailable`/`incomplete`/`technical-error`, SDK aggiornabile/offline e cache-only senza gate remoto, risultato che il Writer deve integrare. Misurare per item completato: percorso scelto e Research/Scout spawnati; step; tool call e lookup cache/read/fetch/search; contesto passato tra Updater/Research/Scout/Writer (payload integrali vs soli ref); token input/output/reasoning/cache read e compattazioni; riletture della guida/cache; fetch/ricerche duplicate e riuso per hash; version gate eseguiti e chiamate remote evitate; budget; errori/permessi/retry; interventi manuali; numero/complessità istruzioni nei prompt; qualità (citazioni, status corretti, conflitti preservati, assenza di invenzioni) e integrità cache secondo CP03.01. Confrontare baseline storica solo come contesto; nessuna riduzione quantitativa promessa prima dei test.

### 7.3 Decisioni da verificare

- **Policy di sufficienza delle evidenze**: confermare status forti, `fact (memory)`/`inferred`/composti/`user-typed (authoritative)` e cache-only, integrate con applicabilità 2020/2024, versione SDK, contraddizioni/superamenti e limiti; ogni scelta influenza falsi fan-out e accuratezza.
- **Assunzioni runtime OpenCode V2**: verificare nella fase dedicata cosa l'utility può realmente fare per dispatch, scheduling, ripresa subagenti, count tramite tool nativi, visibilità e azioni di permesso; fino ad allora il contratto descrive riferimenti/stati/budget, non capacità di orchestrazione assunte.
- **Lookup cache in memoria**: confermata la scansione deterministica in memoria sui 65 record attuali con interfaccia backend sostituibile; restano da definire limiti di snippet, paginazione, forma di `viewRef` e criteri benchmark per un eventuale backend futuro (nessun FTS/DB/indice persistente in v1).
- **Cache delle fonti remote e TTL**: durata, privacy, storage di snapshot/evidence, regole di refresh, comportamento offline e siti che cambiano; non deve diventare una copia permanente non controllata.
- **Version gate online**: sorgenti ammesse e parsing dell'adapter, timeout/TTL, comportamento se la release note cambia formato, identificazione della versione docs locale e disponibilità risorse; configurazione SDK su Windows/Linux e Wine/Proton.
- **Criteri di escalation**: confermare soglie qualitative per fast/standard/deep, numero massimo di fonti per tipo di claim e policy per claim alto impatto; evitare checklist rigida che sostituisca il giudizio. Ruoli proposti: Research propone, Updater autorizza/coordina, utility traccia.
- **Budget**: calibrare con benchmark i parametri storici (~5 Research, ~3 Scout) invece di renderli limiti rigidi; definire chi può autorizzare un'estensione e come contare consultazioni multiple/riuso artifact quando l'integrazione V2 sarà verificata.
- **Interfaccia agentica**: come esporre i servizi deterministici tramite il plugin OpenCode V2/CLI/MCP raccomandato in CP03.01; schemi concisi, visibilità per agente, `viewRef`/evidenceRef opachi e verifiche enforcement V2.
- **Retention e privacy**: durata di research-result/scout-result/evidence/journal, cosa mostrare all'utente, minimizzazione di contenuti remoti e nessuna conservazione di credenziali.
- **Documentazione e riuso**: aggiornare guida/schema e prompt solo dopo approvazione; Triage invariato; confermare in una fase dedicata l'eventuale consumo dei servizi da `plan-msfs` senza workflow cache.

## Riepilogo

I percorsi sono adattivi: fast path con lookup cache e valutazione semantica senza spawn Research obbligatorio, standard con Research, deep con Research e Source Scout. Research decide e verifica; Scout verifica un solo rung su richiesta motivata; Research consolida i risultati Scout; l'utility fornisce contesto, lookup deterministico in memoria, version gate lazy e condiviso, registro di fonti acquisite/consultate/verificate, evidenze referenziate e tracciamento di stati/budget; Writer legge direttamente i risultati completi e integra secondo CP03.01; Updater decide semantica, autorizza/coordina escalation e riceve solo riferimenti. Le assunzioni su dispatch/scheduling/ripresa V2 restano esplicite e da verificare. Questo documento è DRAFT e richiede la revisione congiunta prima di qualsiasi implementazione.
