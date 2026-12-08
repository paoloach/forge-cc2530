# Fixture per prova sorgente sul CC2530

Questa fixture minima salta dal vettore di reset alla funzione `main` a
`0x0100`, esegue due NOP su righe C distinte e rimane in un ciclo. Non usa
periferiche né effettua scritture volontarie. Il suo scopo è rendere verificabile
una sessione di debug con compilatore e linker del progetto; non rappresenta
GenericApp o un firmware di produzione.

## Preparazione senza sonda

Con i binari release di `icc8051`, `a8051` e `xlink` già costruiti:

```sh
python3 tools/build_cc2530_source_fixture.py /tmp/cc2530-source-fixture
```

La directory deve **non esistere già**; lo script non la cancella né la
sovrascrive. La fixture usa `--debug -On`, modello CODE `near` e il sottoinsieme
attuale `void main(void)`. Il risultato contiene `main.c`, `main.ihx`,
`main.cdb`, oggetti, il sidecar assembler e `manifest.json` con SHA-256. Lo
script verifica che l'HEX contenga esattamente il vettore e le istruzioni
attese e che il CDB associ le prime due righe a `0x0100` e `0x0101`.
Per controllare poi breakpoint, passi e registri in simulatore (`Engine` e `s51`,
gli stessi moduli del server MCP):

```sh
python3 tools/test_cc2530_source_fixture_hw.py /tmp/cc2530-source-fixture --simulate
python3 tools/test_cc2530_registers.py /tmp/cc2530-source-fixture --simulate
```

I test confrontano gli hash di sorgente, HEX e CDB con il manifest; il primo
verifica il breakpoint a `main.c:3`, i passi alle righe 4 e 5 e `continue`. La
generazione e questi controlli non accedono alla sonda.

L'HEX è **sparso**: contiene soltanto 7 byte. L'apertura hardware del debugger
verifica soltanto i byte presenti, perciò non dimostra l'identità di tutto il
firmware né la corrispondenza fra CDB e target; è necessario usare la coppia
HEX/CDB prodotta insieme e verificare separatamente il contenuto complessivo.

## Prima di qualsiasi scrittura

La prova reale richiede una decisione esplicita sul firmware e sui dati attuali:
la cancellazione di massa distrugge tutta la flash, comprese eventuali pagine
NVM Zigbee e l'indirizzo MAC secondario memorizzato in flash. L'eventuale
programmazione **non è stata eseguita** da questa procedura di preparazione.

Il `cc-tool` installato può leggere l'intera flash con `-r`, ma entra in debug,
arresta/resetta il target e lo riavvia all'uscita. I seguenti comandi sono
soltanto una procedura da valutare, non sono stati eseguiti qui:

```sh
umask 077
mkdir /percorso/backup-privato
cc-tool -n CC2530 -t
cc-tool -n CC2530 -r /percorso/backup-privato/flash1.bin
cc-tool -n CC2530 -r /percorso/backup-privato/flash2.bin
cc-tool -n CC2530 -i /percorso/backup-privato/info.bin
cc-tool -n CC2530 -a > /percorso/backup-privato/mac.txt
python3 tools/check_cc2530_flash_backups.py /percorso/backup-privato/flash1.bin /percorso/backup-privato/flash2.bin
```

Per il CC2530F256 rilevato, lo strumento offline richiede due dump identici da
262144 byte, calcola SHA-256 e rifiuta il ripristino automatico se gli ultimi
16 byte indicano lock bit impostati. Conservare i dump come dati privati: possono
contenere credenziali o dati di rete. Una coppia di dump uguali non dimostra che
il ripristino riuscirà né cattura lo stato volatile o dispositivi esterni. La
pagina informazioni è separata dalla flash di programma: il manuale CC253x la
descrive come area di sola lettura con l'indirizzo IEEE primario; il dump flash
include invece l'eventuale indirizzo secondario nelle ultime posizioni. Le
modifiche automatiche agli indirizzi MAC vanno evitate finché non sia chiarito il
loro uso nel dispositivo specifico.

Il confronto tra dump deve essere effettuato dopo ogni lettura necessaria;
il firmware riparte fra i comandi e potrebbe cambiare la propria NVM, quindi
una differenza richiede indagine prima di qualunque cancellazione.

## Sequenza da approvare separatamente

Dopo un backup verificato e la conferma esplicita per cancellare e ripristinare
il contenuto del chip, la sequenza tecnica è la seguente. Il 2026-12-05 i
passi 1–3 sono stati eseguiti con successo sul dispositivo di test; il
ripristino del passo 4 non è stato eseguito.

1. Creare una copia identica con estensione `.hex` e programmare quella:
   ```sh
   cp /tmp/cc2530-source-fixture/main.ihx /tmp/cc2530-source-fixture/main.hex
   cc-tool -n CC2530 -e -w /tmp/cc2530-source-fixture/main.hex -v read
   ```
   L'installazione di `cc-tool` usata qui rifiuta l'estensione `.ihx` con
   `unknown file type`; il contenuto resta Intel HEX e la copia non altera
   il file usato dal debugger o il suo hash nel manifest.
2. Controllare il risultato effettivo della verifica nel testo prodotto e
   leggere l'intera flash in un **nuovo** file binario con `cc-tool -n CC2530 -r`.
   Eseguire `python3 tools/check_cc2530_fixture_flash.py` passando l'HEX della
   fixture e quel dump: il confronto verifica l'intera flash contro l'immagine
   sparsa con tutti gli altri byte `0xff`.
3. Eseguire il controllo automatizzato con la libreria della sonda. Lo script
   controlla gli hash nel manifest, imposta `break main`, esegue due passi C e
   verifica i PC `0100`, `0101` e `0102`; imposta poi un breakpoint sulla riga 5 e
   verifica `continue`. L'apertura verifica i byte presenti nell'HEX e la chiusura
   resetta il target:
   ```sh
   cc -std=c11 -Wall -Wextra -Werror -fPIC -shared -O2 -o /tmp/libcc2530_probe.so tools/cc2530_probe.c $(pkg-config --cflags --libs libusb-1.0)
   python3 tools/test_cc2530_source_fixture_hw.py /tmp/cc2530-source-fixture --library /tmp/libcc2530_probe.so
   ```
   Per eseguire la stessa sequenza senza sonda, usando `s51`, sostituire
   `--library /tmp/libcc2530_probe.so` con `--simulate`. Registrare risultati
   e reset finale; una prova in simulatore non dimostra quella hardware. La
   versione attuale dello script (basata su `Engine`) è stata eseguita solo in
   simulatore; la prova hardware del 2026-12-05 usava la versione precedente.
4. Ripristinare **l'intero** dump scelto soltanto se la sua integrità e i lock
   bit sono stati valutati: `cc-tool -n CC2530 -e -w /percorso/backup-privato/flash1.bin -v read`.
   Rileggere la flash in un file nuovo e confrontarla byte per byte con il dump
   scelto. Poiché il firmware riparte al termine di `cc-tool`, eventuali
   scritture di NVM possono causare differenze e richiedono diagnosi.

Nel sorgente locale di `cc-tool` 0.26, `-v` è ammesso solo insieme a `-w`,
quindi non costituisce una verifica di sola lettura. Inoltre la funzione di
verifica stampa `Failed`, ma il percorso di ritorno può comunque terminare con
stato zero: non considerare il solo exit code come conferma. Il driver CC253x
costruisce un'immagine continua dall'indirizzo zero all'ultimo indirizzo
specificato, riempiendo i buchi con `0xff`; `-w` non è una patch sicura sulle
sole posizioni elencate nell'HEX. `-e` esegue una cancellazione completa della
flash e azzera i bit di protezione.

Una scrittura può fallire anche con backup disponibili. La scrittura della
fixture è stata verificata, ma non è stata dimostrata la ripristinabilità del
backup su questa scheda. In caso di lock bit o differenze
nei backup, fermarsi e chiarire il contenuto prima di procedere.
