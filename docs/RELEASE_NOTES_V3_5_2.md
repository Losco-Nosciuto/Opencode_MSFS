# OpenCode MSFS V3.5.2 — Release Notes

**Tipo:** consolidamento distributivo, senza modifiche funzionali.

## Cosa cambia

- `main` contiene esclusivamente il prodotto V3, le dipendenze effettive, la documentazione pertinente e i test V3.
- Rimossi dall’albero corrente V1/V2 storico, agenti legacy, vecchio plugin, esperimenti e documentazione pre-V3; tutto resta recuperabile dalla storia Git e dai riferimenti di archivio (`v1.0.0-historical`, `legacy/v1`, `archive/pre-v3-slim`, `feature/architecture-v2`).
- Restano nel repository il seed iniziale `MSFS2024_informations.json` e la guida schema `utilities/MSFS2024_informations.guide.json`, necessari all’installer V3.
- README e INSTALL aggiornati per riflettere la struttura pulita e i riferimenti archivio.
- Inclusa l’icona 256×256 nel README.
- Versione plugin e manifest GUI aggiornati a `3.5.2`.

## Cosa non cambia

- Motore, quattro tool, Knowledge Cache, SQLite, installer, attivazione progetto, RPC, GUI Desktop, localizzazione IT/EN e sicurezza restano invariati.
- Nessuna modifica ai tag di rilascio esistenti, ai branch storici o al branch MCP.
- Windows resta **UNVERIFIED**; macOS non verificato; TUI, Web e server remoti fuori perimetro.

## Installazione e aggiornamento

```sh
python -m msfs_engine.v3 install --dry-run
python -m msfs_engine.v3 install --yes
python -m msfs_engine.v3 install-health
```

La Knowledge Cache esistente non viene sovrascritta. Dopo l’aggiornamento Desktop, approvare il plugin aggiornato se richiesto e ricaricare/riavviare OpenCode.
