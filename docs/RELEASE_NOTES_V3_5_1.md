# OpenCode MSFS V3.5.1 — Release Notes

## Da V1 a V3: cosa cambia per l’utente

V1 era un workspace basato su cache JSON, agenti specialistici e utilità locali. V3 mantiene la stessa conoscenza e disciplina delle evidenze, ma la rende un prodotto locale più semplice e sicuro da usare con OpenCode.

| | V1 | V3.5.1 |
|---|---|---|
| Conoscenza | File JSON curato manualmente | Database SQLite locale con ricerca, revisioni e integrità verificabile |
| Accesso dagli agenti | Lettura diretta dei file e utilità | Quattro tool OpenCode: ricerca, lettura, info e proposta di aggiornamento |
| Installazione | Copia file e configurazione manuale | Installer globale con health check, backup, rollback e disinstallazione |
| Attivazione | Configurazione per progetto | Attivazione esplicita del progetto, reversibile e conservativa |
| Agenti | Agenti MSFS dedicati | Agenti OpenCode standard; gli agenti MSFS non sono più necessari |
| Aggiornamenti | Modifica manuale della cache | Proposte validate, approvazione amministrativa esplicita e ricevute |
| Interfaccia | Solo file e CLI | Indicatore nativo opzionale in OpenCode Desktop con azioni sul progetto |

La cache V1 resta la sorgente iniziale: su un’installazione nuova viene importata una sola volta in SQLite. Installazioni e aggiornamenti V3 non sovrascrivono mai un database utente esistente.

## Novità di V3.5.1

- **Indicatore nativo in OpenCode Desktop:** pillola “OpenCode MSFS” nella titlebar, visibile solo con un progetto corrente.
- **Stati chiari:** verde = progetto attivo e strumenti operativi; rosso = progetto disattivato; giallo = errore, installazione incompleta, conflitto o ricarica necessaria.
- **Popover azioni:** stato leggibile, anteprima delle modifiche, attivazione/disattivazione del progetto e ricarica solo quando necessaria.
- **Sicurezza:** anteprima e rivalidazione delle precondizioni; backup e rifiuto dei conflitti ereditati dall’installer; controllo fail-closed che impedisce l’uso di tool residui dopo la disattivazione.
- **Localizzazione IT/EN:** interfaccia tradotta con sistema i18n nativo di OpenCode, fallback inglese e selezione automatica dalla lingua dell’app.
- **Metadati nativi:** nome, versione e descrizione visibili in Impostazioni › Estensioni › Plugin.
- **Robustezza multi-progetto:** le azioni RPC usano il progetto della finestra corrente.
- **Documentazione aggiornata:** README e guida di installazione includono feedback Desktop, autorizzazioni, aggiornamento e troubleshooting.

## Installazione e aggiornamento

```sh
python -m msfs_engine.v3 install --dry-run
python -m msfs_engine.v3 install --yes
python -m msfs_engine.v3 install-health
```

In OpenCode Desktop, dopo l’aggiornamento, approvare il plugin e le capability GUI `server-rpc` e `server-write` quando richiesto. Se l’indicatore non compare subito, ricaricare o riavviare OpenCode. La Knowledge Cache esistente viene preservata.

## Compatibilità e limiti

- Linux: implementato e verificato, incluso il collaudo manuale Desktop su OpenCode 2.6.6.
- Windows: code path implementati, esecuzione reale **UNVERIFIED**.
- macOS: non verificato.
- TUI, Web e GUI su server remoti: fuori dal perimetro V3.5.1.
- La GUI Desktop usa l’API sperimentale di OpenCode; eventuali problemi GUI non compromettono plugin server e tool.

## Versione storica V1

V1 resta consultabile e scaricabile come versione storica tramite tag `v1.0.0-historical`, branch `legacy/v1` e relativa release, senza impatto sul percorso V3.
