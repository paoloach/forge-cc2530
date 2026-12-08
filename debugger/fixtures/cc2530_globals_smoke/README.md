# Fixture globale XDATA

La fixture usa una globale `volatile unsigned char` in XDATA all'indirizzo
`0x0100`. Parte da reset, assegna 1 e poi 2 e rimane nel ciclo. Lo stub
`?FUNC_ENTER_XDATA` è sufficiente solo per questa funzione non rientrante;
non sostituisce il runtime di produzione. Non usa intenzionalmente periferiche.

```sh
python3 tools/build_cc2530_globals_fixture.py /tmp/cc2530-globals-fixture
python3 tools/test_cc2530_globals_fixture.py /tmp/cc2530-globals-fixture --simulate
```

Il test si ferma prima della prima assegnazione, esegue un passo, legge 1,
scrive 7 tramite `Symbols`, rilegge 7, avanza e legge 2; a ogni valore confronta
anche la lettura diretta dell'indirizzo XDATA `0x0100`. Per l'hardware occorre
prima programmare la stessa immagine e verificarla interamente come descritto
in `fixtures/cc2530_source_smoke/README.md`; `cc-tool` richiede una copia
del file `.ihx` con estensione `.hex`. Poi eseguire:

```sh
python3 tools/test_cc2530_globals_fixture.py /tmp/cc2530-globals-fixture --library /tmp/libcc2530_probe.so
```

Il test controlla gli hash del manifest, ma l'apertura hardware confronta solo i byte
presenti nell'HEX e non verifica la corrispondenza del CDB con la flash. La
prova sul simulatore non dimostra l'esito sul dispositivo.
