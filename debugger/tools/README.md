# Verifica SmartRF04EB / CC2530

`cc2530_probe_check.c` verifica il controllo di base di un CC2530 tramite la
sonda USB SmartRF04EB `11a0:eb20`. Servono un compilatore C, `pkg-config`, gli
header e la libreria `libusb-1.0`, e accesso al dispositivo USB.

```sh
cc -std=c11 -Wall -Wextra -Werror -O2 -o /tmp/cc2530_probe_check tools/cc2530_probe_check.c tools/cc2530_probe.c $(pkg-config --cflags --libs libusb-1.0)
/tmp/cc2530_probe_check
```

## Funzioni verificate

Il programma esegue una sequenza automatica e si ferma al primo errore:

- identifica il target con `GET_CHIP_ID` e legge il debug status;
- legge il PC completo a 16 bit con `GET_PC`, il banco `FMAP` con `GET_BM` e i
  registri A, B, SP, PSW, DPS, DPTR0/DPTR1 e R0–R7;
- legge CODE tramite `MOVC`, DATA/SFR tramite accesso diretto, IDATA tramite
  R0 e XDATA tramite `MOVX`;
- confronta CODE `0x0000` con il banco flash 0 mappato in XDATA e CODE
  `0x8000` con `FMAP=1` contro il banco flash 1 mappato in XDATA;
- verifica che le letture e i cambi temporanei di `MEMCTR.XBANK` preservino il
  contesto CPU modificato dalle istruzioni di debug;
- esegue `STEP_INSTR` e, se il vettore di reset è un `LJMP`, confronta il PC
  completo con la destinazione;
- imposta il breakpoint hardware 0 sulla destinazione del salto, parte da reset,
  verifica l'arresto con `HALT_STATUS=1` e disabilita il breakpoint;
- prova `RESUME` e `HALT`, controllando il bit `CPU_HALTED`.

La verifica è riferita al firmware con vettore `02 09 b0`: dopo un passo il PC
atteso è `09b0`. Il test del breakpoint parte da reset invece di riprendere
sull'indirizzo dove il breakpoint è appena stato impostato.

## Protocollo USB accertato

Gli endpoint della sonda sono bulk OUT `0x02` e bulk IN `0x82`. Per i comandi
usati dal programma, il primo byte del pacchetto USB è:

```text
header = 0x1f + 0x30 * numero_byte_input + 0x20 * (numero_byte_output - 1)
```

Seguono il comando target e gli eventuali byte di input. In particolare:

- `1f 28` restituisce soltanto il primo byte del PC;
- `3f 28` restituisce i due byte `PCH PCL` in un'unica risposta;
- `3f 68` restituisce chip ID e revisione;
- `DEBUG_INSTR` con 1/2/3 byte di istruzione usa rispettivamente header
  `4f`/`7f`/`af` e restituisce ACC;
- `SET_HW_BRKPNT` usa header `af`, comando `3f` e tre byte di configurazione,
  restituendo il debug status.

Questa è la codifica della sonda SmartRF04EB usata, non il formato seriale
programmatore–target descritto direttamente dalla guida CC253x.

## Effetti sul target e limiti

La prova resetta più volte il target in debug mode e termina con un reset
normale, anche in caso di errore gestito. Il firmware in esecuzione viene
interrotto e riavviato. Non vengono scritte né cancellate pagine flash;
`MEMCTR` viene modificato temporaneamente e ripristinato. Un'interruzione
forzata o un guasto USB potrebbe impedire il reset finale: in quel caso
riavviare manualmente il target.

Il programma è una verifica ripetibile delle primitive hardware, non un
debugger interattivo. Non gestisce ancora simboli o sorgenti C, scrittura
generale di registri/RAM, sessioni interattive oppure un backend GDB. Il debug
sorgente è quello del server MCP (`MCP.md`).
È stato verificato il breakpoint 0; il comando implementa anche gli indici 1–3,
che richiedono una verifica dedicata.

## Console interattiva sperimentale

`cc2530_debug.c` mantiene aperta la connessione USB e usa il backend condiviso
`cc2530_probe.c` / `cc2530_probe.h`, come il programma di verifica. Il backend
per ora gestisce una sola sessione per processo e il programma di verifica usa
anche alcune primitive interne esposte nell'header.

```sh
cc -std=c11 -Wall -Wextra -Werror -O2 -o /tmp/cc2530_debug tools/cc2530_debug.c tools/cc2530_probe.c $(pkg-config --cflags --libs libusb-1.0)
/tmp/cc2530_debug
```

All'avvio il target viene resettato e arrestato in debug. `help` elenca i
comandi: `status`, `regs`, `mem`, `step`, `continue`, `halt`, `break`,
`delete`, `reset` e `quit`. Tutti i numeri degli argomenti sono esadecimali,
compreso il numero di byte. Per esempio, con il firmware verificato:

```text
status
mem code 0 3
break 0 09b0
continue
status
delete
step
quit
```

`continue` restituisce subito il controllo, anche se il processore è ancora in
esecuzione: usare `status` per verificare l'arresto e `halt` per fermarlo.
Letture, passo e modifiche al breakpoint richiedono la CPU arrestata.
`mem code` legge lo spazio CODE nella mappatura FMAP corrente, non un indirizzo
flash lineare; `data` è l'accesso diretto DATA/SFR, `idata` quello indiretto,
`xdata` segue la mappatura XDATA corrente. Una lettura SFR o XDATA può avere
effetti specifici della periferica. Le letture sono limitate a 0x40 byte e
non attraversano il limite dello spazio di indirizzamento.

È disponibile soltanto il breakpoint hardware 0; `break BANCO INDIRIZZO`
sostituisce quello precedente. Per indirizzi sotto `8000` indicare banco 0;
il banco corrente visualizzato da `status` è FMAP, anche per PC sotto `8000`.
Impostare un breakpoint sul PC corrente e riprendere può non arrestare subito;
per la prova partire da reset e raggiungerlo da un altro indirizzo. `reset`
disabilita il breakpoint prima del reset in debug. `quit`, EOF e Ctrl+C
richiedono un reset normale all'uscita; guasti USB o terminazione forzata
possono impedirlo. Non vengono programmati né cancellati dati flash.

La console è stata provata sul CC2530: letture CODE/DATA/IDATA/XDATA,
registri, passo da `0000` a `09b0`, breakpoint 0 a `09b0`, ripresa, arresto,
reset con breakpoint attivo e Ctrl+C. Non gestisce ancora simboli, sorgenti,
scritture generali, notifica asincrona dell'arresto o i breakpoint 1–3.
Non è un backend per GDB.

## Verifica dei quattro breakpoint hardware

La prova seguente richiede che il vettore di reset contenga un `LJMP` a un
indirizzo diverso da zero. Resetta il dispositivo per ciascuno slot, lo arma
sulla destinazione del salto, verifica l'arresto e lo disabilita; termina con
reset normale. Non scrive né cancella flash.

```sh
cc -std=c11 -Wall -Wextra -Werror -O2 -o /tmp/cc2530_breakpoints_check tools/cc2530_breakpoints_check.c tools/cc2530_probe.c $(pkg-config --cflags --libs libusb-1.0)
/tmp/cc2530_breakpoints_check
```

Su questo CC2530 gli slot 0–3 hanno arrestato separatamente a `09b0`, stato
`2a`. Non verifica ancora breakpoint simultanei, indirizzi nel banco superiore
oppure il comportamento di ripresa sul PC già raggiunto.

## Verifica delle scritture RAM

Il backend supporta scritture con CPU arrestata in IDATA `00..ff` e nella SRAM
XDATA `0000..1fff` del CC2530F256. Le due aree sono alias per IDATA e XDATA
`1f00..1fff`. Il backend rifiuta intervalli fuori RAM e verifica capacità
flash/SRAM del dispositivo prima delle scritture XDATA; non scrive flash né
registri di periferica. Se una scrittura comprende R0 del banco registro
attivo, il valore richiesto rimane scritto e il resto del contesto CPU viene
ripristinato. In caso di errore USB un intervallo può essere parzialmente
scritto: l'errore viene propagato e il suo contenuto va verificato.

La prova automatica seguente **modifica temporaneamente una sola cella fisica**,
IDATA `e0` / XDATA `1fe0`, salva prima il valore, verifica le scritture da
entrambi gli alias e verifica il ripristino; termina con reset normale. Un
guasto USB o una terminazione forzata può impedirne il ripristino.

```sh
cc -std=c11 -Wall -Wextra -Werror -O2 -o /tmp/cc2530_ram_write_check tools/cc2530_ram_write_check.c tools/cc2530_probe.c $(pkg-config --cflags --libs libusb-1.0)
/tmp/cc2530_ram_write_check
```

La logica a livello istruzione, inclusa la scrittura che attraversa la cella
di R0 attiva, può essere controllata senza collegare la sonda:

```sh
cc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -g -o /tmp/test_cc2530_ram_write tools/test_cc2530_ram_write.c tools/cc2530_probe.c $(pkg-config --cflags --libs libusb-1.0)
/tmp/test_cc2530_ram_write
```

## Traduzione degli indirizzi

`cc2530_address.c` traduce CODE/FMAP in flash lineare per CC2530F256 e
viceversa. Il mapping diretto rifiuta l'area SRAM quando MEMCTR.XMAP è attivo;
la conversione inversa restituisce la mappatura canonica e, se usa la finestra
superiore, richiede XMAP disabilitato. Non è la codifica dei breakpoint. Il test
percorre tutti i 256 KiB e controlla i limiti e l'alias del banco zero:

```sh
cc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -o /tmp/test_cc2530_address tools/test_cc2530_address.c tools/cc2530_address.c
/tmp/test_cc2530_address
```
