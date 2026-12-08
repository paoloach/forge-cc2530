# Contratti del runtime

Le routine sono costruite per il CC2530 con code model `banked`, data model
`large`, calling convention `xdata_reentrant`, core `plain` e un solo DPTR.
In questa configurazione `size_t` e i puntatori semplici del data model `large`
sono a 16 bit e indirizzano XDATA. I simboli pubblici devono restare quelli
attesi dagli oggetti prodotti da `icc8051` e dalle librerie TI.

## Stringhe C

Le funzioni seguono il contratto C89. I puntatori devono riferirsi a buffer
validi e sufficientemente grandi; come nello standard, `strcpy` e `strcat` non
supportano buffer sovrapposti.

| Funzione | Contratto |
|---|---|
| `void *memset(void *dst, int value, size_t count)` | Scrive `count` byte in `dst`, convertendo `value` a `unsigned char`; restituisce `dst`. Con `count == 0` non scrive memoria. |
| `char *strcpy(char *dst, const char *src)` | Copia `src` in `dst`, terminatore incluso; restituisce `dst`. |
| `char *strcat(char *dst, const char *src)` | Aggiunge `src` alla stringa in `dst`, terminatore incluso; restituisce `dst`. |
| `size_t strlen(const char *src)` | Restituisce il numero di caratteri prima del terminatore, escludendolo. |

Queste routine sono scritte in C: accesso XDATA, preservazione dei registri,
gestione dello stack reentrant e chiamate fra banchi sono quelli generati da
`icc8051` con le opzioni ABI indicate sopra, senza entry point assembler
aggiuntivi.

## Confronti long

I valori `long` sono a 32 bit e sono letti dal byte meno significativo al più
significativo (little-endian). Gli operandi in IDATA sono puntati da `R0`
(e da `R1` per `?UL_GT`); quelli in XDATA da `DPTR`; quelli in CODE da `DPTR`
con `MOVC A,@A+DPTR`. Il risultato dei confronti ordinati è in `PSW.C`; per
`?L_EQ_X` è in `A` (e quindi nel flag `Z`). Le routine non modificano gli
operandi: avanzano soltanto i puntatori. Il valore residuo di `A` e gli altri
flag non fanno parte dell'interfaccia usata dai call site, ma sono comunque
riprodotti esattamente.

| Simbolo | Ingressi | Uscita | Distrutti | Preservati | Stack |
|---|---|---|---|---|---|
| `?L_EQ_X` | `DPTR` → destro in XDATA, `R0` → sinistro in IDATA | `A == 0` se uguali, altrimenti `A != 0`; `Z` segue `A` | `A`, `R0`, `DPTR`, `PSW.P` | `R1`-`R7`, `B`, `?V0`, `SP`, `PSW.C`, `PSW.AC`, `PSW.OV` | 0 |
| `?UL_GT_X` | `DPTR` → destro in XDATA, `R0` → sinistro in IDATA | `C == 1` se `sinistro > destro` senza segno | `A`, `R0`, `DPTR`, `PSW` (`C`, `AC`, `OV`, `P`) | `R1`-`R7`, `B`, `?V0`, `SP` | 0 |
| `?SL_GT_X` | come `?UL_GT_X` | `C == 1` se `sinistro > destro` con segno (`N xor V` dopo la sottrazione) | `A`, `R0`, `DPTR`, `PSW` (`C`, `AC`, `OV`, `P`) | `R1`-`R7`, `B`, `?V0`, `SP` | 0 |
| `?UL_GE_X` | come `?UL_GT_X` | `C == 1` se `sinistro >= destro` senza segno; `A` è l'OR delle differenze dei quattro byte | `A`, `R0`, `DPTR`, `PSW` (`C`, `AC`, `OV`, `P`), `?V0` temporaneo | `R1`-`R7`, `B`, `?V0`, `SP` | 1 byte (`PUSH ?V0`) |
| `?SL_GE_X` | come `?UL_GT_X` | `C == 1` se `sinistro >= destro` con segno; `A` è l'OR delle differenze dei quattro byte | `A`, `R0`, `DPTR`, `PSW` (`C`, `AC`, `OV`, `P`), `?V0` temporaneo | `R1`-`R7`, `B`, `?V0`, `SP` | 1 byte (`PUSH ?V0`) |
| `?UL_GT` | `R0` → sinistro in IDATA, `R1` → destro in IDATA | `C == 1` se `sinistro > destro` senza segno | `A`, `R0`, `R1`, `PSW` (`C`, `AC`, `OV`, `P`) | `R2`-`R7`, `B`, `DPTR`, `?V0`, `SP` | 0 |
| `?UL_GT_C` | `DPTR` → destro in CODE, `R0` → sinistro in IDATA | `C == 1` se `sinistro > destro` senza segno | `A`, `R0`, `PSW` (`C`, `AC`, `OV`, `P`) | `R1`-`R7`, `B`, `DPTR`, `?V0`, `SP` | 0 |

Note:

- `R0`, `R1` e `DPTR` sono avanzati di un byte per ogni byte confrontato.
  `?L_EQ_X` si ferma al primo byte diverso (quindi i puntatori possono essere
  avanzati da 0 a 3 byte); le altre routine elaborano sempre tutti e quattro
  i byte e avanzano di 3. `?UL_GT_C` non avanza `DPTR`.
- Le varianti `?*_GE_X` usano il registro virtuale globale `?V0` come
  accumulatore temporaneo, lo salvano con `PUSH` e lo ripristinano con `POP`.
  `?V0` deve quindi essere definito: in un link GenericApp reale è fornito dal
  modulo `VIRTUAL_REGISTERS` di `CSTARTUP`, nel segmento `VREG` (DATA 0x08).
- Il flag `C` è l'unico risultato dei confronti ordinati; i call site usano
  `JC`/`JNC`. Per l'uguaglianza usano `JZ`/`JNZ` su `A`.

### Misura

- `runtime/tests/runtime/long_compare_test.py` esegue 35×35 coppie dirette
  (0, 1, -1, MAX, MIN e potenze di 2) più 10.000 coppie pseudo-casuali con
  seed fisso per ciascuno dei sette simboli. L'immagine di riferimento è
  linkata con la CLib IAR; quella candidata con `runtime/src/long_compare.s51`
  e senza la CLib. Per ogni coppia il test confronta il risultato booleano
  (conteggi) e un hash dello stato completo dopo la chiamata: `A`, `PSW`,
  `R0`-`R7`, `B`, `DPL`, `DPH`, `?V0`, `SP`. Il test verifica anche che la
  mappa del link candidato non citi `cl-pli-blxd` e che l'oggetto esporti
  tutti e sette i simboli.
- L'ABI è stata verificata con `runtime/tests/runtime/long_compare_callsites.c`
  compilato con `icc8051` e le stesse opzioni di `runtime/build.sh`. I call
  site generati mettono l'operando IDATA in `R0` (puntatore), quello XDATA in
  `DPTR` e usano `JC`/`JNC` (o `JZ`/`JNZ` per l'uguaglianza) sul risultato.
  `icc8051` in questa configurazione non emette `?UL_GT` e `?UL_GT_C`: sono
  richiesti dalle librerie TI precompilate (nella mappa baseline `?UL_GT` è
  riferito da `nwk_event_loop` e `?UL_GT_C` da `SSP_NwkSecurityProc`) e sono
  coperti dal test differenziale. I loro call site nella baseline confermano
  l'ordine degli operandi: in `nwk_event_loop` (0x852C) `?UL_GT` riceve
  `R0 = 0x08` (sinistro) e `R1 = 0x0C` (destro); in `SSP_NwkSecurityProc`
  (0x15824) `?UL_GT_C` riceve `DPTR = 0x2AF2` (destro in CODE) e `R0 = 0x08`
  (sinistro in IDATA). Entrambi usano `JC`.
- Il codice assemblato del modulo candidato coincide byte per byte con quello
  dei moduli IAR per tutti e sette gli entry point; questo conferma il
  contratto misurato.
- La dipendenza da `?V0` è stata verificata in un link realistico con
  `f8w2530.xcl`, `CSTARTUP` e la CLib: `?V0` risolve a DATA 0x08 nel modulo
  `VIRTUAL_REGISTERS` e tutti e sette i simboli sono presi dal nuovo modulo.


## Addizioni e sottrazioni long

I sei entry point operano su valori `long` a 32 bit in complemento a due,
little-endian: il byte meno significativo è il primo indirizzo, il più
significativo l'ultimo. Ogni routine elabora esattamente quattro byte e non
legge il riporto in ingresso: il modulo candidato esegue `CLR C` prima del
primo byte e poi usa `ADDC` per la somma e `SUBB` per la sottrazione. Il risultato è scritto
nell'operando sinistro (o nella destinazione XDATA per le varianti `_TO_X` e
`_FROM_X`), a partire dall'indirizzo iniziale. Al ritorno i puntatori sono
avanzati di **tre** byte, non di quattro, perché l'ultimo byte non incrementa
il puntatore, e puntano oltre il risultato. Dopo l'ultimo byte `A` contiene il
byte più significativo del risultato; `PSW.C` è il riporto (o prestito) in
uscita dal bit 31, `PSW.OV` e `PSW.AC` sono quelli dell'ultimo byte e `PSW.P`
segue `A`.

| Simbolo | Ingressi | Uscita | Distrutti | Preservati | Stack |
|---|---|---|---|---|---|
| `?L_ADD` | `R0` → sinistro in IDATA, `R1` → destro in IDATA | somma in `@R0` | `A`, `R0`, `R1`, `PSW` (`C`, `AC`, `OV`, `P`) | `R2`-`R7`, `B`, `DPTR`, `?V0`, `SP` | 0 |
| `?L_ADD_X` | `R0` → sinistro in IDATA, `DPTR` → destro in XDATA | somma in `@R0` | `A`, `R0`, `DPTR`, `PSW` (`C`, `AC`, `OV`, `P`) | `R1`-`R7`, `B`, `?V0`, `SP` | 0 |
| `?L_ADD_TO_X` | `R0` → sinistro in IDATA, `DPTR` → destro in XDATA | somma in XDATA `@DPTR` | `A`, `R0`, `DPTR`, `PSW` (`C`, `AC`, `OV`, `P`) | `R1`-`R7`, `B`, `?V0`, `SP` | 0 |
| `?L_SUB` | `R0` → sinistro in IDATA, `R1` → destro in IDATA | differenza in `@R0` | `A`, `R0`, `R1`, `PSW` (`C`, `AC`, `OV`, `P`) | `R2`-`R7`, `B`, `DPTR`, `?V0`, `SP` | 0 |
| `?L_SUB_X` | `R0` → sinistro in IDATA, `DPTR` → destro in XDATA | differenza in `@R0` | `A`, `R0`, `DPTR`, `PSW` (`C`, `AC`, `OV`, `P`) | `R1`-`R7`, `B`, `?V0`, `SP` | 0 |
| `?L_SUB_FROM_X` | `DPTR` → sinistro in XDATA, `R0` → destro in IDATA | differenza in XDATA `@DPTR` | `A`, `R0`, `DPTR`, `PSW` (`C`, `AC`, `OV`, `P`) | `R1`-`R7`, `B`, `?V0`, `SP` | 0 |

Note:

- `?L_ADD` e `?L_SUB` permettono che `R0` e `R1` puntino a intervalli
  sovrapposti dello stesso spazio IDATA. Le routine leggono e scrivono un byte
  alla volta in ordine crescente di indirizzo, quindi un byte già aggiornato
  può essere riletto tramite l'altro puntatore. Il test differenziale copre
  sovrapposizioni con scostamento da -3 a +3 byte.
- `?L_SUB_X` scambia temporaneamente il byte XDATA con quello IDATA usando
  `XCH A,@R0`, poi esegue `SUBB A,@R0`; in questo modo ottiene
  `IDATA - XDATA` senza distruggere altri registri. `?L_SUB_FROM_X` esegue
  direttamente `MOVX A,@DPTR`, `SUBB A,@R0`, `MOVX @DPTR,A`.
- Nessuno dei sei moduli IAR fa riferimento a `?V0`; il modulo candidato non lo
  dichiara e non lo tocca. In un link di produzione `?V0` è comunque fornito a
  DATA 0x08 dal modulo `VIRTUAL_REGISTERS` di `CSTARTUP`; il test definisce un
  `?V0` proprio per verificare che venga preservato.
- `R0` e `R1` sono quelli del banco di registri corrente (`PSW.RS1`/`PSW.RS0`),
  come per le altre routine; i bit di banco e `PSW.F0` non vengono modificati.
- Nessuna delle sei routine legge operandi in CODE: gli operandi sono solo in
  IDATA (`@R0`, `@R1`) o in XDATA (`@DPTR`).
- Le routine sono foglie: usano solo il return address sullo stack, non fanno
  `PUSH`/`POP` e non usano lo stack per dati.

### Misura

- L'ABI è stata ricavata disassemblando i sei moduli della CLib IAR in una
  directory temporanea, fuori dal repository, dopo averli estratti con un link
  di prova. Le dimensioni misurate sono 19 byte per `?L_ADD`, `?L_ADD_X` e
  `?L_ADD_TO_X`, 20 byte per `?L_SUB` e `?L_SUB_FROM_X`, 24 byte per
  `?L_SUB_X`. Il codice del modulo candidato è stato scritto da questo
  contratto misurato, senza copiare sorgenti, commenti o etichette IAR.
- I call site sono stati misurati compilando
  `runtime/tests/runtime/long_addsub_callsites.c` con `icc8051` e le stesse
  opzioni di `runtime/build.sh`. In questa configurazione il compilatore emette
  `?L_ADD_X` e `?L_SUB_X` per `long x; x op= costante|globale`: imposta
  `DPTR` all'indirizzo dell'operando XDATA, `R0 = #?V0` e si aspetta il
  risultato in `@R0`. Gli altri quattro simboli non sono emessi da questa
  versione di `icc8051`, ma sono richiesti dalle librerie TI precompilate
  (nella mappa baseline `?L_ADD` è riferito da `NLME_SetLinkStatusTimer`,
  `?L_ADD_TO_X` da `APSME_FrameSecKeySetup`, `?L_SUB` e `?L_SUB_X` da
  `APS_MaintainDupRejTable`, `?L_SUB_FROM_X` da
  `macBackoffTimerRolloverCallback`) e sono coperti dal test differenziale.
- `runtime/tests/runtime/long_addsub_test.py` confronta un'immagine di
  riferimento linkata con la CLib IAR e un'immagine candidata linkata solo con
  `runtime/src/long_addsub.s51`. Per ogni simbolo e ogni coppia confronta i
  quattro byte del risultato e lo stato completo dopo la chiamata: `A`, `PSW`,
  `R0`-`R7`, `B`, `DPL`, `DPH`, `?V0`, `SP`. Le coppie dirette sono
  41×41 (0, 1, -1, `0x7FFFFFFF`, `0x80000000`, `0xFFFFFFFF`, tutte le potenze
  di due e i quattro pattern di byte `0xFF000000`, `0x00FF0000`, `0x0000FF00`,
  `0x000000FF`, più `0x01010101` e `0x80808080`); a queste si aggiungono
  10.000 coppie pseudo-casuali con seed fisso `0x5EEDADD5C0DE1234`
  (`splitmix64`) e 112 chiamate con
  `R0`/`R1` sovrapposti. In totale vengono confrontate 70.198 chiamate e
  1.052.970 byte di stato, senza filtrare alcun record. Il link usa
  `-s test_entry`: senza un entry point il linker non seleziona le parti e
  l'immagine resterebbe vuota. Il test verifica anche che la mappa candidata
  non citi `cl-pli-blxd` e che l'oggetto esporti tutti e sei i simboli con
  `a8051 --dump-ubrof`.
- Comando: `python3 runtime/tests/runtime/long_addsub_test.py`; le variabili
  `ICC8051_A8051`, `EXEC_XLINK` ed `EXEC_CLIB` sovrascrivono i percorsi degli
  strumenti; `LONG_ADDSUB_WORK` sceglie la directory di lavoro (altrimenti
  viene creata una `mktemp -d` in `/tmp` e rimossa alla fine).


## Logica e move long

Gli otto entry point operano su valori `long` a 32 bit little-endian: il byte
meno significativo è il primo indirizzo, il più significativo l'ultimo. Ogni
routine elabora esattamente quattro byte in ordine crescente di indirizzo.
L'operando IDATA è puntato da `R0` (e da `R1` per `?L_IOR`), quello XDATA da
`DPTR`, quello CODE da `DPTR` con `MOVC A,@A+DPTR`. Il risultato sostituisce
l'operando/destinazione indicato nella tabella. I puntatori avanzano di **tre**
byte, perché l'ultimo byte non incrementa il puntatore; `?L_MOV_C` non avanza
`DPTR` (usa gli offset `A=0..3`) e `?UL_SHR` riporta `R0` al valore iniziale.

| Simbolo | Ingressi | Uscita | Distrutti | Preservati | Stack |
|---|---|---|---|---|---|
| `?L_AND_X` | `DPTR` → fattore in XDATA, `R0` → fattore e destinazione in IDATA | AND bit a bit in `@R0` | `A`, `R0`, `DPTR`, `PSW.P` (via `A`) | `R1`-`R7`, `B`, `?V0`, `SP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0` | 0 |
| `?L_AND_TO_X` | `DPTR` → destinazione in XDATA (inizializzata con un fattore), `R0` → fattore in IDATA | AND bit a bit in `@DPTR` | `A`, `R0`, `DPTR`, `PSW.P` (via `A`) | `R1`-`R7`, `B`, `?V0`, `SP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0` | 0 |
| `?L_IOR` | `R0` → sinistro e destinazione in IDATA, `R1` → destro in IDATA | OR bit a bit in `@R0` | `A`, `R0`, `R1`, `PSW.P` (via `A`) | `R2`-`R7`, `B`, `DPTR`, `?V0`, `SP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0` | 0 |
| `?L_NOT` | `R0` → operando in IDATA, complementato sul posto | complemento bit a bit in `@R0` | `R0` | `A`, `R1`-`R7`, `B`, `DPTR`, `?V0`, `SP`, `PSW` | 0 |
| `?L_MOV_X` | `DPTR` → sorgente in XDATA, `R0` → destinazione in IDATA | copia in `@R0` | `A`, `R0`, `DPTR`, `PSW.P` (via `A`) | `R1`-`R7`, `B`, `?V0`, `SP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0` | 0 |
| `?L_MOV_C` | `DPTR` → sorgente in CODE, `R0` → destinazione in IDATA | copia in `@R0` | `A`, `R0`, `PSW.P` (via `A`) | `R1`-`R7`, `B`, `DPTR`, `?V0`, `SP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0` | 0 |
| `?L_MOV_TO_X` | `R0` → sorgente in IDATA, `DPTR` → destinazione in XDATA | copia in `@DPTR` | `A`, `R0`, `DPTR`, `PSW.P` (via `A`) | `R1`-`R7`, `B`, `?V0`, `SP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0` | 0 |
| `?UL_SHR` | `A` = conteggio (0…255), `R0` → valore in IDATA (LSB) | shift logico a destra sul posto in `@R0`; al ritorno `A = 0` e `R0` invariato | `A`, `PSW.C` (solo con conteggio > 0) | `R0` (ripristinato), `R1`-`R7`, `B`, `DPTR`, `?V0`, `SP`, `PSW.AC`, `PSW.OV`, `PSW.F0` | 0 |

Note:

- `?L_NOT` è il **complemento bit a bit** (CPL su ogni byte), non la negazione
  logica `!`: `icc8051` emette `!value` inline e non chiama `?L_NOT`. La tecnica
  `XCH A,@R0` / `CPL A` / `XCH A,@R0` lascia `A` esattamente al valore d'ingresso
  e non altera alcun flag; per questo l'unico registro distrutto è `R0`.
  Il test differenziale verifica anche `A` e `PSW` invariati.
- `?L_AND_X`, `?L_AND_TO_X`, `?L_IOR`, `?L_MOV_X`, `?L_MOV_C`,
  `?L_MOV_TO_X` non toccano `C`, `AC`, `OV` né `F0`; `P` segue `A`, che dopo la
  routine è l'ultimo byte elaborato (il più significativo del risultato o della
  sorgente). Anche questo è confrontato byte per byte.
- `?UL_SHR` legge il conteggio da `A`, non da `R0`. Con conteggio 0 è un
  no-op completo (`A`, `R0` e `PSW` invariati). Con conteggio 1…32 il bit
  estratto dall'ultimo `RRC` finisce in `C` (per conteggio 32 è il bit 31
  originale); con conteggio > 32 il valore è 0 e `C` è 0. Il conteggio non è
  mascherato: la routine esegue davvero `contatore` iterazioni, quindi valori
  ≥ 32 danno risultato 0.
- `?L_IOR` ammette che `R0` e `R1` puntino a intervalli IDATA sovrapposti: legge,
  combina e scrive un byte alla volta in ordine crescente. Il test copre
  scostamenti da -3 a +3 byte. Le altre routine hanno operandi in spazi distinti
  (`IDATA`/`XDATA`/`CODE`) o lavorano sul posto, quindi non hanno aliasing fra
  due puntatori.
- Nessuna delle otto routine fa riferimento a `?V0` né usa lo stack per dati:
  usano solo l'indirizzo di ritorno, senza `PUSH`/`POP`. In un link di
  produzione `?V0`-`?V15` sono comunque forniti a DATA 0x08 dal modulo
  `VIRTUAL_REGISTERS` di `CSTARTUP`; il test definisce un `?V0` proprio per
  verificare che venga preservato.
- `R0`/`R1` sono quelli del banco corrente (`PSW.RS1`/`PSW.RS0`); i bit di banco
  non vengono modificati.

### Misura

- L'ABI è stata ricavata disassemblando gli otto moduli della CLib IAR estratti
  in una directory temporanea fuori dal repository (link di prova con la sola
  CLib, `-Ointel-extended,(CODE)`). Le dimensioni misurate sono 19 byte per
  `?L_AND_X`, `?L_AND_TO_X`, `?L_IOR` e `?L_MOV_C`, 16 per `?L_NOT`, 15 per
  `?L_MOV_X` e `?L_MOV_TO_X`, 25 per `?UL_SHR` (5 byte di entry più 20 byte del
  secondo segmento). Il codice candidato è stato scritto da questo contratto
  misurato, senza copiare sorgenti, commenti o etichette IAR.
- I call site sono stati misurati compilando
  `runtime/tests/runtime/long_logic_callsites.c` con `icc8051` e le stesse
  opzioni di `runtime/build.sh`. In questa configurazione il compilatore **non
  emette nessuno degli otto simboli**: gli AND/OR e `!` sono inline, lo shift
  destro è una subroutine locale (`??Subroutine0`) e i move long usano
  `?XLOAD_R2345`/`?XSTORE_R2345`. Gli otto simboli sono quindi richiesti solo
  dalle librerie TI precompilate (`Router-Pro.lib`, `EndDevice-Pro.lib`,
  `Security.lib`, `TIMAC-CC2530.lib`); nella mappa baseline `?L_AND_X` è
  riferito da `RTG_SendNextEDMsg`, `?L_AND_TO_X` da `macScanStartTimer`,
  `?L_IOR` da `RTG_BcastAdd`, `?L_NOT` da `RTG_SendNextEDMsg`, `?L_MOV_X` da
  `APSME_FrameSecKeySetup`, `?L_MOV_C` da `AssocAddNew`, `?L_MOV_TO_X` da
  `APSME_LinkKeySync`, `?UL_SHR` da `gp_GenerateGPDF`. EndDeviceEB non carica
  `?L_IOR` e `?L_MOV_C`; le altre configurazioni sì.
- I call site reali delle librerie TI confermano il contratto: per `?UL_SHR`
  il codice in `macApiScanReq` (0x62A8) carica `A = 1`, `R0 = 0x08` e chiama
  0x083D; per `?L_NOT` `RTG_SendNextEDMsg` (0x637A) carica `R0 = 0x08` e chiama
  0x09D3; per `?L_AND_X` il chiamante in banca 2 (0x1CDF0) imposta `DPTR` a un
  indirizzo XDATA e `R0 = 0x0C`; per `?L_MOV_C` `AssocAddNew` (0xD717) carica
  `DPTR = 0x2AB6` (CODE) e `R0 = 0x08`.
- `runtime/tests/runtime/long_logic_test.py` confronta un'immagine di
  riferimento linkata con la CLib IAR e un'immagine candidata linkata solo con
  `runtime/src/long_logic.s51`. Usa 2.255 vettori diretti (41×41 coppie più
  41 valori × 14 conteggi 0, 1, 7, 8, 15, 16, 23, 24, 31, 32, 33, 63, 64,
  255) e 10.000 vettori pseudo-casuali con seed fisso `0x5EED10C1C0DE1234`
  (`splitmix64`), per 98.040 chiamate agli otto simboli, più 56 chiamate
  `?L_IOR` con `R0`/`R1` sovrapposti. Per ogni chiamata confronta i quattro
  byte di risultato e i 15 byte di stato post-chiamata (`A`, `PSW`, `R0`-`R7`,
  `B`, `DPL`, `DPH`, `?V0`, `SP`), senza filtri. Verifica inoltre che la mappa
  candidata non carichi moduli IAR, che l'oggetto esporti tutti e otto i simboli
  (`a8051 --dump-ubrof`) e che una mutazione di controllo (prima
  `MOV @R0,A` sostituita con `NOP`) venga rilevata. I vettori sono suddivisi in
  blocchi da 600 per rispettare il limite di ~200.000 byte del simulatore.
- Comando: `python3 runtime/tests/runtime/long_logic_test.py`; le variabili
  `ICC8051_A8051`, `EXEC_XLINK` ed `EXEC_CLIB` sovrascrivono i percorsi degli
  strumenti; `LONG_LOGIC_WORK` sceglie la directory di lavoro (altrimenti viene
  creata una `mktemp -d` in `/tmp` e rimossa alla fine).
- Come per i confronti long, il codice assemblato coincide byte per byte con i
  moduli IAR per tutti e otto gli entry point. Qui lo spazio delle
  implementazioni è ancora più vincolato: il contratto misurato fissa per ogni
  byte l'istruzione (`MOVX`/`ANL`/`ORL`/`XCH`/`CPL`/`MOVC`/`RRC`), i puntatori e
  i flag osservabili, quindi la coincidenza è attesa. Resta la questione di
  licenza già annotata nel piano per `long_compare.s51`.

## Load/store xdata e puntatori generici

I quattro entry point `?XLOAD_R*`/`?XSTORE_R*` trasferiscono un valore a 4 byte
fra XDATA e i registri di lavoro; `?C_GPTR_LOAD` legge un singolo byte
attraverso un puntatore generico a 3 byte. I valori a 4 byte sono
little-endian: il byte meno significativo è il primo indirizzo. `DPTR` punta
al primo byte e al ritorno è avanzato di **tre** byte (punta all'ultimo byte
trasferito); `A` contiene l'ultimo byte letto o scritto. Nessuna delle cinque
routine usa `?V0` né conserva dati sullo stack, tranne i due byte temporanei
di `DPTR` in `?C_GPTR_LOAD`.

| Simbolo | Ingressi | Uscita | Distrutti | Preservati | Stack |
|---|---|---|---|---|---|
| `?XLOAD_R0123` | `DPTR` → 4 byte in XDATA | valore nei registri `R0`-`R3` | `A`, `R0`-`R3`, `DPTR`, `PSW.P` (via `A`) | `R4`-`R7`, `B`, `?V0`, `SP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0` | 0 |
| `?XLOAD_R2345` | `DPTR` → 4 byte in XDATA | valore nei registri `R2`-`R5` | `A`, `R2`-`R5`, `DPTR`, `PSW.P` (via `A`) | `R0`, `R1`, `R6`, `R7`, `B`, `?V0`, `SP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0` | 0 |
| `?XSTORE_R0123` | `R0`-`R3` = valore, `DPTR` → destinazione XDATA | 4 byte in XDATA | `A`, `DPTR`, `PSW.P` (via `A`) | `R0`-`R7`, `B`, `?V0`, `SP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0` | 0 |
| `?XSTORE_R2345` | `R2`-`R5` = valore, `DPTR` → destinazione XDATA | 4 byte in XDATA | `A`, `DPTR`, `PSW.P` (via `A`) | `R0`-`R7`, `B`, `?V0`, `SP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0` | 0 |
| `?C_GPTR_LOAD` | puntatore generico: `R1` = byte basso, `R2` = byte alto, `R3` = classe di memoria; `DPTR` ha un valore qualsiasi | byte letto in `A` | `A`, `PSW.C` (dall'ultimo `CJNE`), `PSW.P` (via `A`) | `R0`-`R7` (inclusi `R1`-`R3`), `B`, `DPTR`, `?V0`, `SP`, `PSW.AC`, `PSW.OV`, `PSW.F0` | 2 byte temporanei (`PUSH DPL`/`PUSH DPH`, ripristinati) |

Note:

- `?XLOAD_R0123`/`?XSTORE_R0123` usano la finestra `R0`-`R3`, le varianti
  `R2345` la finestra `R2`-`R5`; le due finestre servono perché il compilatore
  tiene `R0`/`R1` occupati da un altro valore. Nessuna routine modifica i
  registri dell'altra finestra.
- `?C_GPTR_LOAD` interpreta la classe così: `R3 == 1` → memoria IDATA,
  indirizzo `R1` (il byte alto `R2` è ignorato, come fa `MOV A,@R1`);
  `R3 == 0` → XDATA all'indirizzo `R2:R1` (`MOVX A,@DPTR`);
  **qualunque altro valore** → CODE all'indirizzo `R2:R1` (`MOVC A,@A+DPTR`).
  Non esiste quindi un comportamento speciale per classi "invalide": tutti i
  valori diversi da 0 e 1 sono letti come CODE. `icc8051` emette `0x00` per
  XDATA, `0x01` per DATA e `0x80` per CODE.
- `?C_GPTR_LOAD` salva e ripristina `DPTR`: i call site del compilatore
  impostano `R1 = DPL`, `R2 = DPH`, `R3 = B` e poi eseguono `INC DPTR` fra una
  chiamata e la successiva, quindi il valore di `DPTR` del chiamante deve
  sopravvivere. Il flag `C` al ritorno è quello dell'ultimo `CJNE`: 0 per le
  classi 0 e 1, 1 per ogni altra classe; `AC`, `OV`, `F0` e i bit di banco non
  vengono toccati.
- L'aliasing ammesso è quello delle locazioni: con classe 1 il puntatore può
  cadere nel banco dei registri o nello stack e la routine restituisce il byte
  che vi si trova; il test lo copre con indirizzi 0x00-0x07 e 0x08-0x0F.
  `?XSTORE_R*` e `?XLOAD_R*` possono essere concatenati sulla stessa
  destinazione (round trip) senza effetti nascosti.

### Misura

- L'ABI è stata ricavata disassemblando i cinque moduli della CLib IAR estratti
  in una directory temporanea fuori dal repository (link di prova con la sola
  CLib, `-Ointel-extended,(CODE)`). Le dimensioni misurate sono 12 byte per
  ciascuno dei quattro `?XLOAD_R*`/`?XSTORE_R*` e 26 byte per `?C_GPTR_LOAD`.
  Il codice candidato è stato scritto da questo contratto misurato, senza
  copiare sorgenti, commenti o etichette IAR.
- I call site sono stati misurati compilando
  `runtime/tests/runtime/xload_xstore_callsites.c` con `icc8051` e le stesse
  opzioni di `runtime/build.sh`. Il compilatore emette `?XLOAD_R2345` e
  `?XSTORE_R2345` per l'accesso a un `unsigned long` in XDATA (`DPTR` impostato
  al primo byte, risultato in `R2`-`R5`), e `?C_GPTR_LOAD` per una
  dereferenziazione `__generic` (carica `R1 = DPL`, `R2 = DPH`, `R3 = B` prima
  di ogni chiamata e si aspetta `A` come risultato, con `DPTR` intatto). Il
  compilatore **non emette** `?XLOAD_R0123` e `?XSTORE_R0123` in questa
  configurazione: sono richiesti solo dalle librerie TI precompilate
  (l'analisi in `~/baseline-iar/ti-externs/` li attribuisce a
  `Router-Pro`, `EndDevice-Pro` e `TIMAC-CC2530`; nella mappa baseline
  `?XLOAD_R0123`/`?XSTORE_R0123` sono riferiti da `APSME_FrameSecKeySetup`,
  `?XLOAD_R2345` da `NwkFreqAgilityScanCfg` e `?XSTORE_R2345` da
  `APSME_TCLinkKeyInit`). I cinque simboli sono comunque coperti dal test
  differenziale.
- `runtime/tests/runtime/xload_xstore_test.py` confronta un'immagine di
  riferimento linkata con la CLib IAR e un'immagine candidata linkata solo con
  `runtime/src/xload_xstore.s51`. Il test usa 10.174 vettori: pattern diretti
  (tutti 0x00, tutti 0xFF, 0x55, 0xAA, tutti i bit a 1 e a 0 in ogni posizione
  di byte, tag distinti per byte), 96 combinazioni di classe/offset per il
  puntatore generico e 10.000 vettori pseudo-casuali con seed fisso
  `0x5EEDFA57C0DE1234` (`splitmix64`), per un totale di 50.894 chiamate più 24
  chiamate di round trip con operandi sovrapposti. Per ogni chiamata confronta
  i quattro byte del risultato e i 15 byte di stato post-chiamata (`A`, `PSW`,
  `R0`-`R7`, `B`, `DPL`, `DPH`, `?V0`, `SP`), senza filtri, e verifica in
  Python il valore atteso di ogni load/store, la finestra di registri e la
  preservazione degli altri. Per `?C_GPTR_LOAD` copre le classi 0, 1, 2, 3,
  0x80, 0x81, 0xFE, 0xFF più tutte le 256 classi casuali, gli offset 0, 1,
  0xFF, 0x100 e 0xFFFF in XDATA, gli estremi dell'IDATA e letture dal banco
  dei registri. Il link usa `-s test_entry`; il test verifica che la mappa
  candidata non carichi moduli IAR, che quella di riferimento carichi i cinque
  moduli e che l'oggetto candidato esporti i cinque simboli con
  `a8051 --dump-ubrof`. Una mutazione di controllo (rimozione di un
  `INC DPTR` in `?XLOAD_R0123`) viene rilevata, quindi il test non è debole.
  Esito: PASS con hash condiviso `099f7292f3648dfc48a383422396310ff7c09968814f2d88b35ee44b4ff520b3`.
- Comando: `python3 runtime/tests/runtime/xload_xstore_test.py`; le variabili
  `ICC8051_A8051`, `EXEC_XLINK` ed `EXEC_CLIB` sovrascrivono i percorsi degli
  strumenti; `XLOAD_XSTORE_WORK` sceglie la directory di lavoro (altrimenti
  viene creata una `mktemp -d` in `/tmp` e rimossa alla fine).
- Come per i gruppi precedenti, il codice assemblato coincide byte per byte con
  i moduli IAR per tutti e cinque gli entry point (12, 12, 12, 12 e 26 byte).
  Lo spazio delle implementazioni è minimo — ogni byte è fissato dal contratto
  misurato — ma la coincidenza va registrata esplicitamente: resta la
  questione di licenza già annotata nel piano per `long_compare.s51`.

## Moltiplicazione, negazione, shift e divisione long

Le quattro routine operano su valori `long` a 32 bit in complemento a due,
little-endian: il byte meno significativo è il primo indirizzo, il più
significativo l'ultimo. Gli operandi stanno sempre in IDATA e sono puntati da
`R0` (sinistro/dividendo) e, dove serve, da `R1` (destro/divisore). Il
risultato sostituisce l'operando indicato in tabella. Sono tutte foglie: usano
lo stack solo per salvataggi temporanei, che ripristinano prima del `RET`, e
non leggono operandi in XDATA o CODE.

| Simbolo | Ingressi | Uscita | Distrutti | Preservati | Stack |
|---|---|---|---|---|---|
| `?L_MUL` | `R0` → sinistro in IDATA (LSB), `R1` → destro in IDATA (LSB) | prodotto basso 32 bit in `@R0`, che sovrascrive il sinistro; `@R1` invariato; `R0` avanzato di 3, `R1` invariato | `A` (= vecchio `R2`), `B`, `R0`, `PSW` (`C`, `AC`, `OV`, `P`) | `R1`, `R2`-`R7` (salvati e ripristinati), `DPTR`, `?V0`, `SP`, `PSW.F0`, bit di banco | 2 byte temporanei (`PUSH ACC` due volte) |
| `?L_NEG` | `R0` → operando in IDATA (LSB) | negato in `@R0`; `R0` avanzato di 3 | `A` (= byte più significativo del risultato), `R0`, `PSW` (`C`, `AC`, `OV`, `P`) | `R1`-`R7`, `B`, `DPTR`, `?V0`, `SP`, `PSW.F0`, bit di banco | 0 |
| `?L_SHL` | `A` = conteggio (0…255), `R0` → operando in IDATA (LSB) | shift in `@R0`; `R0` avanzato di 3; `A = 0` | `A`, `R0`, `PSW.C` (solo con conteggio > 0), `PSW.P` | `R1`-`R7`, `B`, `DPTR`, `?V0`, `SP`, `PSW.AC`, `PSW.OV`, `PSW.F0` (e `PSW.C` con conteggio 0), bit di banco | 0 |
| `?UL_DIV_MOD` | `R0` → dividendo in IDATA (LSB), `R1` → divisore in IDATA (LSB) | quoziente in `@R0`, resto in `@R1`; `R0` e `R1` invariati | `A` (= vecchio `R7`), `B` (= 0), `PSW` (`C`, `AC`, `OV`, `P`) | `R0`, `R1`, `R2`-`R7` (salvati e ripristinati), `DPTR`, `?V0`, `SP`, `PSW.F0`, bit di banco | 4 byte temporanei (`PUSH ACC` quattro volte) |

Note:

- `?L_MUL` calcola soltanto i 32 bit bassi del prodotto: usa tutti e quattro i
  byte di entrambi gli operandi ma scarta la metà alta. La scrittura avviene
  dal byte meno significativo al più significativo, a partire dall'indirizzo
  iniziale di `R0`; al ritorno `R0` punta all'ultimo byte scritto e `R1` è
  tornato al valore iniziale. `R2` e `R3` sono usati come accumulatori
  temporanei e ripristinati; `A` al ritorno contiene il vecchio `R2` e `B` è
  distrutto. L'entry point pubblico avanza `R0` di tre byte prima del corpo
  del calcolo: la variante interna con puntatore già sul byte alto non è un
  simbolo pubblico in questo runtime.
- `?L_NEG` è la negazione in complemento a due modulo 2^32. Con operando `0`
  restituisce `0` e `C = 0`; con `0x80000000` restituisce `0x80000000` e
  `C = 1`; per ogni operando diverso da zero `C = 1`. `A` al ritorno è il byte
  più significativo del risultato; `AC` e `OV` sono quelli dell'ultima `SUBB`.
- `?L_SHL` legge il conteggio da `A`, non da `R0`. Con conteggio `0` è un
  no-op sul valore: `R0` avanza soltanto di tre byte, `A` resta `0` e `C` non
  viene toccato. Con conteggio `1…32` esegue lo shift; `C` è l'ultimo bit
  uscito (per conteggio `k` è il bit `32-k` dell'operando originale; per `32`
  è il bit `0`). Con conteggio `32` il risultato è `0`; con conteggio `> 32`
  il risultato è `0` e `C = 0`. Il conteggio non è mascherato: il ciclo esegue
  davvero `A` iterazioni, quindi conteggi grandi restano corretti ma costosi.
- `?UL_DIV_MOD` produce quoziente e resto senza segno. Con divisore `0`
  restituisce quoziente `0xFFFFFFFF` e resto uguale al dividendo (comportamento
  IAR misurato, non una scelta del runtime); con divisore `1` il quoziente è
  il dividendo e il resto `0`; con dividendo `0` quoziente e resto sono `0`;
  con dividendo minore del divisore il quoziente è `0` e il resto è il
  dividendo. Il quoziente è scritto nei quattro byte del dividendo, il resto
  nei quattro byte del divisore. `R0` e `R1` restano invariati, `R4`-`R7`
  sono salvati e ripristinati, `B` finisce a `0` e `A` contiene il vecchio
  `R7`. I flag `C`, `AC` e `OV` sono quelli dell'ultima sottrazione interna
  (la passata di correzione), non un valore documentato per i chiamanti, ma
  sono riprodotti esattamente dal test differenziale.
- Nessuna delle quattro routine fa riferimento a `?V0` e nessuna tocca `DPTR`.
  Lo stack serve solo per i `PUSH`/`POP` temporanei: al ritorno `SP` ha il
  valore d'ingresso. I bit di banco dei registri e `PSW.F0` non vengono
  modificati.

### Misura

- L'ABI è stata misurata compilando
  `runtime/tests/runtime/long_mul_div_callsites.c` con `icc8051` e le stesse
  opzioni di `runtime/build.sh`. In questa configurazione il compilatore emette
  `?L_MUL` e `?UL_DIV_MOD`: per entrambi prepara gli operandi in IDATA e passa
  `R0 = #sinistro/dividendo`, `R1 = #destro/divisore`; per la moltiplicazione
  legge il risultato dal buffer di `R0`, per la divisione legge il quoziente da
  `R0` e il resto da `R1`. Unario meno e shift sono invece implementati inline
  o con subroutine locali (`??Subroutine0`, `??Subroutine6`, `??Subroutine8`):
  `icc8051` non emette `?L_NEG` né `?L_SHL`.
- I quattro simboli sono richiesti dalle librerie TI precompilate
  (`Router-Pro`, `EndDevice-Pro`, `TIMAC-CC2530`); nella mappa baseline i
  moduli `?L_MUL`, `?L_NEG`, `?L_SHL` e `?UL_DIV_MOD` sono caricati dalla CLib
  IAR. Non è emersa alcuna ulteriore variante long esterna: `?L_MUL_REW` e
  `?L_SHL_REW` compaiono nella mappa solo come entry point interni dei moduli
  IAR (nessun `REF BY` esterno e nessun riferimento nelle librerie TI).
  `?S_DIV_MOD`, `?S_SHL`, `?US_SHR` e `?US_DIV_MOD` appartengono al gruppo
  delle routine short, non a questo lotto. `?UL_SHR` è già in
  `long_logic.s51`.
- L'ABI è stata annotata disassemblando i quattro moduli della CLib IAR
  estratti in una directory temporanea fuori dal repository (link di prova con
  la sola CLib). Le dimensioni misurate sono 128 byte per `?L_MUL`, 17 per
  `?L_NEG`, 31 per `?L_SHL` e 111 per `?UL_DIV_MOD`; il codice candidato è
  stato scritto da questo contratto misurato, senza copiare sorgenti, commenti
  o etichette IAR.
- `runtime/tests/runtime/long_mul_div_test.py` confronta un'immagine di
  riferimento linkata con la CLib IAR e un'immagine candidata linkata solo con
  `runtime/src/long_mul_div.s51`. Usa 2.501 vettori diretti (41×41 coppie per
  moltiplicazione e divisione, 41 valori × 14 conteggi `0, 1, 7, 8, 15, 16,
  23, 24, 31, 32, 33, 63, 64, 255` per lo shift, più i divisori
  `0, 1, 2, 0xFFFFFFFF, 0x80000000, 0x7FFFFFFF` contro tutti i 41 valori) e
  10.000 vettori pseudo-casuali con seed fisso `0x5EEDD1A5C0DE1234`
  (`splitmix64`), per 50.004 chiamate ai quattro simboli. Per ogni chiamata
  confronta gli 8 byte di risultato (prodotto/negato/shift più il secondo
  buffer, oppure quoziente e resto) e i 15 byte di stato post-chiamata (`A`,
  `PSW`, `R0`-`R7`, `B`, `DPL`, `DPH`, `?V0`, `SP`), senza filtri. Verifica
  inoltre che la mappa candidata non carichi moduli IAR, che l'oggetto esporti
  i quattro simboli (`a8051 --dump-ubrof`) e che una mutazione di controllo
  (primo `MOV @R0,A` di `?L_NEG` sostituito con `NOP`) venga rilevata. I
  vettori sono suddivisi in blocchi da 600 per rispettare il limite di
  ~200.000 byte del simulatore. Esito: PASS con hash condiviso
  `b6b44bef98aee47df78208e64b903bbc0264a1dc3da8215f05596c01f763e8e2`.
- Comando: `python3 runtime/tests/runtime/long_mul_div_test.py`; le variabili
  `ICC8051_A8051`, `EXEC_XLINK` ed `EXEC_CLIB` sovrascrivono i percorsi degli
  strumenti; `LONG_MUL_DIV_WORK` sceglie la directory di lavoro (altrimenti
  viene creata una `mktemp -d` in `/tmp` e rimossa alla fine).
- Il codice assemblato coincide byte per byte con i moduli IAR per tutti e
  quattro gli entry point pubblici (128, 17, 31 e 111 byte). Per `?L_MUL` e
  `?L_SHL` sono riprodotti, come etichette private non esportate, anche i
  percorsi interni con puntatore già sul byte alto (`?L_MUL_REW`,
  `?L_SHL_REW`); nel caso di `?L_SHL` le tre `DEC R0` di quel percorso sono
  usate dal ciclo del `DJNZ`. Il modulo IAR di `?L_NEG` contiene inoltre una
  parte non linkata di 3 byte (`?L_NEG_REW`), che non è necessaria e non viene
  riprodotta. Come per i gruppi precedenti, l'ABI fissata e le operazioni
  elementari lasciano uno spazio di implementazione minimo; la coincidenza va
  registrata esplicitamente e resta la questione di licenza già annotata nel
  piano.

## Divisione, modulo e shift short

Le quattro entry point operano su valori a 16 bit. La divisione usa la coppia
`R0:R1` come dividendo e la coppia `R2:R3` come divisore, sempre in
little-endian (byte meno significativo nel registro di indice minore); al
ritorno `R0:R1` contiene il quoziente e `R2:R3` il resto. Gli shift operano sul
valore in IDATA puntato da `R0` (byte meno significativo per primo) con il
conteggio in `A`, modificandolo sul posto. Sono tutte foglie: lo stack serve
solo all'indirizzo di ritorno, nessuna routine usa `?V0` o `DPTR`. La divisione
con segno tronca verso zero e il resto ha il segno del dividendo; una
divisione per zero non intrappola e produce un risultato deterministico ma
privo di significato (in C è comportamento indefinito), riprodotto comunque
identico all'originale.

| Simbolo | Ingressi | Uscita | Distrutti | Preservati | Stack |
|---|---|---|---|---|---|
| `?S_DIV_MOD` | `R0:R1` dividendo con segno (LSB:MSB), `R2:R3` divisore con segno | `R0:R1` quoziente, `R2:R3` resto | `A`, `B`, `R0`-`R3`, `PSW` (`C`, `AC`, `OV`, `P`) | `R4`-`R7`, `DPTR`, `?V0`, `SP`, `PSW.F0`, bit di banco | 0 |
| `?US_DIV_MOD` | `R0:R1` dividendo senza segno, `R2:R3` divisore senza segno | `R0:R1` quoziente, `R2:R3` resto | `A`, `B`, `R0`-`R3`, `PSW` (`C`, `AC`, `OV`, `P`) | `R4`-`R7`, `DPTR`, `?V0`, `SP`, `PSW.F0`, bit di banco | 0 |
| `?S_SHL` | `A` = conteggio (0…255), `R0` → valore a 16 bit in IDATA (LSB) | valore traslato a sinistra in `@R0`; `A = 0`; `R0` invariato | `A`, `PSW.C`, `PSW.P` | `R0`-`R7`, `B`, `DPTR`, `?V0`, `SP`, `PSW.AC`, `PSW.OV`, `PSW.F0`, bit di banco | 0 |
| `?US_SHR` | `A` = conteggio (0…255), `R0` → valore a 16 bit in IDATA (LSB) | valore traslato a destra in `@R0`; `A = 0`; `R0` invariato | `A`, `PSW.C`, `PSW.P` | `R0`-`R7`, `B`, `DPTR`, `?V0`, `SP`, `PSW.AC`, `PSW.OV`, `PSW.F0`, bit di banco | 0 |

Note:

- `?S_DIV_MOD` e `?US_DIV_MOD` condividono il corpo senza segno: quando
  entrambi gli operandi sono non negativi `?S_DIV_MOD` vi cade dentro. Con
  entrambi gli operandi a 8 bit la routine usa `DIV AB`; con dividendo a 8 bit
  e divisore più grande il quoziente è `0` e il resto è il dividendo; negli
  altri casi esegue una divisione per restauro (8 bit di divisore) o due bit
  per iterazione (divisore a 16 bit). `?S_DIV_MOD` nega gli operandi secondo il
  segno, chiama la variante senza segno e applica i segni a quoziente e resto.
- Divisione con segno: il quoziente è troncato verso zero, non verso meno
  infinito (`-7 / 2 = -3`, `-7 % 2 = -1`, `7 / -2 = -3`, `7 % -2 = 1`). Con
  `-32768 / -1` il quoziente è `0x8000` (overflow in complemento a due) e il
  resto è `0`. Con divisore `0` la routine non intrappola: i valori restituiti
  dipendono dal percorso e sovrascrivono comunque gli operandi. Esempi misurati
  per `?US_DIV_MOD`: `0x0001/0 → q=0x0001, r=0x0000`; `0x0100/0 →
  q=0xFFFF, r=0x0000`; `0x1234/0 → q=0xFFFF, r=0x0034`; `0xFFFF/0 →
  q=0xFFFF, r=0xFF00`. Per `?S_DIV_MOD` i segni vengono applicati anche a
  questi valori: `-1/0 → q=0xFFFF, r=0x0000`.
- Shift: il conteggio è un byte e non viene mascherato. Con `0` la routine è
  un no-op completo (valore, `A`, `R0` e `PSW.C` invariati); con `1…15` esegue
  lo shift; con `>= 16` il valore diventa `0` (il ciclo continua fino a
  esaurire il conteggio ma i bit sono già tutti usciti). `?S_SHL` è uno shift
  bit a bit: i bit alti vengono scartati, non c'è saturazione. Al ritorno `A` è
  sempre `0` (è anche il contatore decrementato dal `DJNZ`); `PSW.C` è
  l'ultimo bit uscito e `PSW.P` segue `A`, quindi non sono parte del contratto
  C ma sono riprodotti esattamente. `R0` viene incrementato e decrementato
  all'interno del ciclo e torna al valore iniziale.
- Il percorso `?S_SHL` include anche il punto di ingresso interno con
  puntatore spostato di un byte (`?S_SHL_REW` nel modulo IAR). Non è
  referenziato dalle mappe baseline né dalle librerie TI e non è esportato dal
  modulo candidato: del percorso restano solo i byte che fanno parte del ciclo
  principale.
- Nessuna variante short aggiuntiva è referenziata: le mappe baseline e le
  librerie TI (`Router-Pro`, `EndDevice-Pro`, `Security`, `TIMAC-CC2530`)
  chiedono solo `?S_DIV_MOD`, `?US_DIV_MOD`, `?S_SHL` e `?US_SHR`. Non
  compaiono `?S_MUL`, `?US_MUL`, `?US_SHL` o `?S_SHR`.

### Misura

- L'ABI è stata misurata compilando
  `runtime/tests/runtime/short_div_shift_callsites.c` con `icc8051` e le stesse
  opzioni di `runtime/build.sh`, tenendo il listing (`-lA`). In questa
  configurazione il compilatore **emette** `?S_DIV_MOD` e `?US_DIV_MOD` per
  divisione e modulo con segno e senza segno, anche con operandi in XDATA,
  IDATA, locali o costanti. Prima della chiamata prepara `R6:R7` = dividendo e
  `R2:R3` = divisore, poi sposta `R6:R7` in `R0:R1`; per il quoziente copia
  `R0:R1` in `R2:R3` (registri di ritorno della funzione), per il resto usa
  direttamente `R2:R3`. Il compilatore **non emette** `?S_SHL` né `?US_SHR`:
  gli shift short sono inline o in subroutine locali (`??Subroutine0`,
  `??Subroutine1`, `??Subroutine5`). Questi due simboli servono quindi alle
  librerie TI precompilate e alla mappa baseline.
- L'ABI degli shift è stata confermata sui call site della baseline IAR: in
  `GenericApp.map`/`.hex` di CoordinatorEB, a `0xA97C` il codice esegue
  `MOV A,#7; MOV R0,#0x0A; LCALL ?S_SHL` e a `0xA2C2` esegue
  `MOV A,#0x0F; MOV R0,#0x08; LCALL ?US_SHR`, cioè conteggio in `A` e
  puntatore IDATA in `R0`. Per la divisione la baseline conferma lo stesso
  ordine: a `0x3EE5` `MOV R2,#0x0A; MOV R3,#0; LCALL ?S_DIV_MOD` con il
  dividendo già in `R0:R1`, e dopo la chiamata il quoziente è letto da `R0`.
- `runtime/tests/runtime/short_div_shift_test.py` (con
  `short_div_shift_test.s51` e `short_div_shift_sim.rs`) linka un'immagine di
  riferimento con la CLib IAR e una candidata con il solo
  `runtime/src/short_div_shift.s51`, e confronta le due immagini. I vettori
  sono 1.936 coppie dirette per divisione (tutti i 43 valori diretti fra loro,
  i divisori `0, 1, 2, 0x7FFF, 0x8000, 0xFFFF` contro tutti i dividendi e le
  coppie scambiate) più 660 vettori diretti per gli shift (43 valori × i
  conteggi `0, 1, 2, 7, 8, 9, 15, 16, 17, 31, 32, 33, 63, 127, 255`) più
  10.000 vettori pseudo-casuali con seed fisso `0x5EEDD1A5C0DE1234`
  (`splitmix64`): 12.596 vettori e 50.384 chiamate. Per ogni chiamata
  confronta i 4 byte di risultato (quoziente e resto, oppure valore traslato
  e due guardie attorno al valore) e i 15 byte di stato post-chiamata (`A`,
  `PSW`, `R0`-`R7`, `B`, `DPL`, `DPH`, `?V0`, `SP`), senza filtri. Verifica in
  Python il risultato atteso per ogni divisore non nullo e per ogni shift, le
  guardie di memoria, la preservazione di `R4`-`R7`/`?V0`/`DPTR`/`SP` e, per
  gli shift, di `R0`-`R3` e `B`. Verifica inoltre che la mappa candidata non
  carichi moduli IAR, che quella di riferimento carichi `?S_DIV_MOD`,
  `?US_SHR` e `?S_SHL`, che l'oggetto esporti i quattro simboli
  (`a8051 --dump-ubrof`) e che una mutazione di controllo (`MOV R2,B`
  sostituito con `NOP` nel percorso a 8 bit) venga rilevata. Esito: PASS con
  hash condiviso
  `dc3522a9253525ccd07e9926ced8305e32e36bc037ea38c71a9be40aecb15bc0`.
- Comando: `python3 runtime/tests/runtime/short_div_shift_test.py`; le
  variabili `ICC8051_A8051`, `EXEC_XLINK` ed `EXEC_CLIB` sovrascrivono i
  percorsi degli strumenti; `SHORT_DIV_SHIFT_WORK` sceglie la directory di
  lavoro (altrimenti viene creata una `mktemp -d` in `/tmp` e rimossa alla
  fine).
- Il modulo candidato è lungo 188 byte e coincide byte per byte con i moduli
  IAR: `?S_DIV_MOD`/`?US_DIV_MOD` insieme occupano 154 byte, `?US_SHR` 15 byte
  e `?S_SHL` 19 byte. Come per i gruppi precedenti l'ABI fissata e le
  operazioni elementari lasciano uno spazio di implementazione minimo; la
  coincidenza va registrata esplicitamente e resta la questione di licenza
  già annotata nel piano.

## Move di 8 byte

I due entry point copiano un blocco con `MOVX`; il nome segue la convenzione
`?MOVE_LONG8_<destinazione>_<sorgente>`. Il numero di byte è in `A`: i call
site C usano sempre valori `1…255`, e un oggetto da 8 byte passa `8`. Entrambe
le routine sono foglie che salvano soltanto `A` sullo stack, non usano `?V0`
né `B`, non modificano i flag (`C`, `AC`, `OV`, `F0` e il banco restano quelli
d'ingresso) e tornano con `SP` invariato. La copia procede sempre dal byte a
indirizzo più basso al più alto (lettura del byte, poi scrittura).

| Simbolo | Ingressi | Uscita | Distrutti | Preservati | Stack |
|---|---|---|---|---|---|
| `?MOVE_LONG8_XDATA_XDATA` | `DPTR` → sorgente in XDATA, `R4:R5` = destinazione in XDATA (`R4` basso, `R5` alto), `A` = numero di byte | gli `A` byte copiati; `DPTR` = sorgente+`A`; `R4:R5` = destinazione+`A` | `A` (= 0, contatore `DJNZ` esaurito), `DPTR`, `R4`, `R5`, `PSW.P` (segue `A`) | `R0`, `R1`, `R2` (ripristinato), `R3`, `R6`, `R7`, `B`, `?V0`, `SP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0`, bit di banco | 1 byte temporaneo (`PUSH ACC`/`POP ACC`) |
| `?MOVE_LONG8_XDATA_IDATA` | `R0` → sorgente in IDATA, `DPTR` → destinazione in XDATA, `A` = numero di byte | gli `A` byte copiati; `R0` = sorgente+`A` (modulo 256), `DPTR` = destinazione+`A` (modulo 65536); `A` = valore che `R2` aveva all'ingresso | `A` (= `R2` d'ingresso), `R0`, `DPTR`, `PSW.P` (segue `A`) | `R1`, `R2` (ripristinato), `R3`-`R7`, `B`, `?V0`, `SP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0`, bit di banco | 1 byte temporaneo (`PUSH ACC`/`POP ACC`) |

Note:

- `?MOVE_LONG8_XDATA_XDATA` scambia `DPTR` e `R4:R5` attorno a ogni byte, così
  legge da `DPTR`, scrive su `R4:R5` e avanza entrambi di uno; al ritorno li
  ha ri-scambiati, per cui `DPTR` punta a `sorgente+A` e `R4:R5` a
  `destinazione+A`. `R2` è il contatore ed è salvato/ripristinato; per questo
  `A` al ritorno è `0` (il contatore esaurito) e non il conteggio. Il
  compilatore considera `A`, `DPTR`, `R4` e `R5` come soli registri clobberati
  e non usa i loro valori finali.
- `?MOVE_LONG8_XDATA_IDATA` legge con `MOV A,@R0` e scrive con
  `MOVX @DPTR,A`: sorgente e destinazione appartengono a spazi di indirizzi
  distinti (`R0` a 8 bit, `DPTR` a 16 bit). `R2` è il contatore ed è
  preservato; `A` al ritorno contiene il valore d'ingresso di `R2`. Su CC2530
  i primi 256 byte di SRAM sono visibili sia in IDATA sia in XDATA
  `0x0000`-`0x00FF`, quindi con destinazione speculare alla sorgente la copia
  in avanti è corretta se la destinazione non supera la sorgente; con
  destinazione più alta e regioni sovrapposte i byte già scritti vengono
  riletti (comportamento da `memcpy`, riprodotto esattamente).
- Sovrapposizione di `?MOVE_LONG8_XDATA_XDATA`: con `destinazione == sorgente`
  la routine è un no-op; con `destinazione < sorgente` il risultato coincide
  con `memmove`; con `destinazione > sorgente` e regioni sovrapposte la copia
  in avanti corrompe i byte non ancora letti, in modo deterministico. Il test
  copre tutti gli scostamenti `-7…+7` fra i due puntatori, compresi
  sovrapposizione completa e shift di un byte in entrambe le direzioni.
- `INC DPTR` avanza di 16 bit senza flag e si avvolge da `0xFFFF` a `0x0000`;
  `INC R0` si avvolge da `0xFF` a `0x00`. Il test include sorgenti e
  destinazioni a `0xFFE8`, `0xFFF0`, `0xFFF8` e a `0x0000`, oltre a sorgenti
  IDATA a `0xF8` (uscita `R0 == 0x00`).
- Nessuna delle due routine dipende da `?V0` o da `B`; in un link di
  produzione `?V0`-`?V15` sono comunque forniti dal modulo
  `VIRTUAL_REGISTERS` di `CSTARTUP` nel segmento `VREG`, ma qui non sono
  letti. Lo stack serve solo al `PUSH`/`POP` temporaneo: al ritorno `SP` ha il
  valore d'ingresso.

### Misura

- L'ABI è stata misurata compilando
  `runtime/tests/runtime/move_long8_callsites.c` con `icc8051` e le stesse
  opzioni di `runtime/build.sh`, tenendo il listing (`-lA`). In questa
  configurazione il compilatore **emette solo `?MOVE_LONG8_XDATA_XDATA`**, per
  assegnazioni di struct da 8 byte fra XDATA, fra IDATA, attraverso puntatori
  e verso parametri/locali. Il codice generato da `copy_block` mette la
  sorgente in `R5:R4` e la destinazione in `R3:R2`, poi dispone
  `DPTR = sorgente`, `R4:R5 = destinazione`, `A = n` prima della `LCALL`:
  l'ABI all'ingresso è quindi quella in tabella. Le copie di oggetti `__data`
  passano anch'esse da questo simbolo con l'indirizzo a 16 bit basso (sul
  CC2530 la SRAM bassa è aliasata in XDATA); il compilatore non usa i valori
  finali di `DPTR`/`R4`/`R5`.
- Il compilatore **non emette `?MOVE_LONG8_XDATA_IDATA`**. Il simbolo è
  richiesto dal modulo IAR `?PUSH_XSTACK_I` (gruppo 6, stack xdata), che lo
  chiama con `DPTR = destinazione`, `R0 = sorgente`, `A = numero di byte`.
  Nessuna libreria TI precompilata lo riferisce: l'unione degli extern di
  `Router-Pro`, `EndDevice-Pro`, `Security` e `TIMAC-CC2530` chiede solo
  `?MOVE_LONG8_XDATA_XDATA` (riferito da `Router-Pro` e `EndDevice-Pro`; nella
  mappa baseline anche da `?PUSH_XSTACK8_X`, `NLDE_DataIndSend`,
  `NLDE_SendMsg`, `_ltoa`, `nwk_ExtPANIDValid`, `nwk_getNetworkDesc` e
  `zcl_HandleExternal`). Le mappe delle tre configurazioni caricano soltanto
  questi due moduli della famiglia `?MOVE_LONG8_*`: le altre varianti presenti
  nella CLib (`IDATA`/`PDATA`/`XDATA` × `IDATA`/`PDATA`/`XDATA`/`CODE`,
  `?MOVE_LONG_PDATA_GPTR`, ecc.) non sono referenziate esternamente e non
  rientrano in questo lotto.
- Il contratto è stato annotato disassemblando i due moduli della CLib IAR
  estratti in una directory temporanea fuori dal repository (link di prova con
  la sola CLib). Le dimensioni misurate sono 13 byte per
  `?MOVE_LONG8_XDATA_IDATA` e 33 byte per `?MOVE_LONG8_XDATA_XDATA`; i
  commenti incorporati nei diagnostici dell'assemblatore IAR per i suoi call
  site confermano la stessa assegnazione di registri (destinazione in `DPTR`,
  sorgente in `R0` o in `DPTR`, `A` = numero di elementi). Il codice candidato
  è stato scritto da questo contratto misurato, senza copiare sorgenti,
  commenti o etichette IAR.
- `runtime/tests/runtime/move_long8_test.py` (con `move_long8_test.s51` e
  `move_long8_sim.rs`) linka un'immagine di riferimento con la CLib IAR e una
  candidata con il solo `runtime/src/move_long8.s51`, e confronta le due
  immagini. I vettori sono 2.361 diretti (139 pattern: tutti 0x00, tutti
  0xFF, 0x55, 0xAA, alternati, tag distinti per byte, 64 walking-one e 64
  walking-zero su tutte le posizioni di bit; per ogni pattern tutti gli
  scostamenti `-7…+7` fra sorgente e destinazione, più i casi di bordo e di
  avvolgimento) più 10.000 vettori pseudo-casuali con seed fisso
  `0x5EED10C1C0DE1234` (`splitmix64`), per 24.722 chiamate ai due simboli.
  Ogni chiamata usa `A = 8` (l'oggetto da 8 byte) e confronta i 12 byte letti
  attorno alla destinazione (8 byte copiati più due guardie per lato) e i 15
  byte di stato post-chiamata (`A`, `PSW`, `R0`-`R7`, `B`, `DPL`, `DPH`,
  `?V0`, `SP`), senza filtri. Il test verifica in Python il contenuto atteso
  della finestra XDATA con la stessa copia in avanti byte per byte, il
  contenuto IDATA per `?MOVE_LONG8_XDATA_IDATA`, l'avanzamento dei puntatori,
  `A` (`0` per `XDATA_XDATA`, `R2` d'ingresso per `XDATA_IDATA`),
  `R2` preservato, `PSW` preservato (salvo `P`), `SP == 0x09` e la
  preservazione di `R1`/`R3`-`R7`/`B`/`?V0`. Verifica inoltre che la mappa
  candidata non carichi moduli IAR, che quella di riferimento carichi i due
  moduli, che l'oggetto esporti i due simboli (`a8051 --dump-ubrof`) e che
  una mutazione di controllo (`INC R0` sostituito con `NOP` in
  `?MOVE_LONG8_XDATA_IDATA`) venga rilevata. I vettori sono suddivisi in
  blocchi da 600 per rispettare il limite di ~200.000 byte del simulatore.
  Esito: PASS con hash condiviso
  `a389ff8535c6ce28ac8d1a038c4252f95b5995a9e7a33b8b2a7bbc107b4bcbb2`.
- Comando: `python3 runtime/tests/runtime/move_long8_test.py`; le variabili
  `ICC8051_A8051`, `EXEC_XLINK` ed `EXEC_CLIB` sovrascrivono i percorsi degli
  strumenti; `MOVE_LONG8_WORK` sceglie la directory di lavoro (altrimenti
  viene creata una `mktemp -d` in `/tmp` e rimossa alla fine).
- Il modulo candidato coincide byte per byte con i moduli IAR per entrambi gli
  entry point (13 e 33 byte). Come per i gruppi precedenti l'ABI fissata e le
  operazioni elementari lasciano uno spazio di implementazione minimo; la
  coincidenza va registrata esplicitamente e resta la questione di licenza
  già annotata nel piano.

## Switch

Il modulo `runtime/src/switch_dispatch.s51` implementa i quattro entry point
del dispatch a tabella:

- `?US_SWITCH_DENSE` (switch dense a 16 bit);
- `?UC_SWITCH_SPARSE` (switch sparse a 8 bit);
- `?UC_JMP_IF_IN_RANGE` e `?UC_JMP_IF_VALUE` (passo interno del precedente,
  pubblicati perché la CLib li separa in moduli propri).

**Cosa emette il nostro `icc8051`.** Il compilatore pubblicato genera tabelle
solo per gli switch su un selettore a 8 bit (`?UC_SWITCH_SPARSE`); gli switch
a 16 bit vengono ancora compilati come catene di confronti e non emettono né
`?US_SWITCH_DENSE` né i due `?UC_JMP_IF_*`. I quattro simboli restano comunque
obbligatori perché oggetti TI precompilati con IAR li riferiscono: per esempio
`NLME_IsAddressBroadcast` nel modulo `nwk` di `Router-Pro.lib` chiama
`?US_SWITCH_DENSE`. I formati qui sotto sono stati letti disassemblando i moduli
IAR della CLib (in `/tmp`, fuori dal repository) e verificati contro le liste
`.s51` generate da IAR nei progetti Z-Stack (una tabella dense in
`zcl_general.s51`, una sparse in `zcl_sampleapps_ui.s51`); nessun testo o
commento IAR è stato copiato.

**`?US_SWITCH_DENSE`.** Ingresso: `R0` punta al selettore in IDATA (due byte,
prima il basso); il selettore non è in un registro e può quindi vivere in
qualsiasi cella IDATA, compreso `?V0`/`?V1`. `R1` è preservato: la routine lo
salva e lo ripristina. Il return address della `LCALL` punta alla tabella
inline che segue la chiamata; la routine lo estrae in `DPTR` e da lì legge i
byte con `MOVC`. Layout della tabella, in ordine:

1. `DW base` — valore minimo dei case, little endian;
2. `DB span` — `max - min` (non il numero di case);
3. `DW fuori_intervallo` — target per selettore `< base` o `> base + span`;
4. `DW caso[0] … DW caso[span]` — `span + 1` target, uno per ogni valore
   `base + i`.

Il calcolo è: `lowdiff = selettore_basso - base_bassa`, `highdiff =
selettore_alto - base_alta - prestito`; se `highdiff != 0` si usa l'entry 0,
altrimenti `idx = (lowdiff + 1) & 0xFF` se `span >= lowdiff`, altrimenti 0.
Il target è la word a `tabella + 3 + 2*idx`, quindi l'entry 0 è il caso fuori
intervallo e l'indice 1 è il valore `base`. La routine salta direttamente al
target con `RET` (non torna al chiamante) e non restituisce valori. Distrugge
`A`, `B`, `DPTR`, incrementa `R0` di uno e altera i flag di `PSW`; preserva
`R1`-`R7`, `SP`, `?V0`. Consumo di stack: i due byte del return address della
`LCALL` vengono rimossi e i target vengono spinti/letti con `PUSH`/`RET`; al
momento del salto `SP` è quello di ingresso alla `LCALL`.

Limite misurato: con `span = 255` l'ultimo valore `base + 255` produce
`idx = 0` e finisce sull'entry fuori intervallo, perché l'indice è a 8 bit.
Il compilatore IAR non sembra emettere questo caso (lo span massimo
rappresentabile senza perdere l'ultimo case è 254); il nostro test usa
`span = 254`. Un `span = 0` è una tabella a un solo case più l'entry fuori
intervallo.

**`?UC_SWITCH_SPARSE`.** Ingresso: selettore a 8 bit in `A`; il return address
punta alla tabella inline. `R4` è usato come copia del selettore ma viene
salvato e ripristinato. Layout:

1. `DB nranges`;
2. per ogni range: `DB first`, `DB last`, `DW target` (4 byte, `first` e
   `last` inclusi; `first > last` non può mai corrispondere);
3. `DB nsingle`;
4. per ogni valore singolo: `DB value`, `DW target` (3 byte);
5. `DW default`.

La routine scandisce prima tutti i range e poi tutti i singoli con i due
helper; se nessuno corrisponde salta al target di default. I target devono
essere in ordine crescente di valore/range (è l'ordine prodotto dal
compilatore). Il salto è diretto al case con `RET`, dopo aver rimosso il
return address della propria `LCALL`; nessun valore di ritorno. Distrugge `A`,
`DPTR` e i flag di `PSW`; preserva `R0`-`R3`, `R4`, `R5`-`R7`, `B`, `SP`,
`?V0`. Anche qui il consumo netto di stack è nullo; il massimo temporaneo è
la copia di `R4` più i due byte del target (e, durante il match, i due byte
del return address e il contatore degli helper).

**`?UC_JMP_IF_IN_RANGE`.** Ingresso: `A` = numero di range ancora da
scandire, `R4` = selettore, `DPTR` punta a `first, last, target`. Se il
selettore è fuori da `[first, last]` avanza `DPTR` di 4 byte e ritorna con `A`
inalterato; se è dentro, scarta il return address dello sparse, ripristina
`R4` e salta al tail comune che legge il target. Distrugge i flag di `PSW`;
`A` è il contatore in uscita solo sul ramo di mancata corrispondenza.

**`?UC_JMP_IF_VALUE`.** Ingresso: `A` = numero di singoli ancora da scandire,
`R4` = selettore, `DPTR` punta a `value, target`. Se `value != selettore`
avanza `DPTR` di 3 byte e ritorna con `A` inalterato; se coincide salta al
tail comune. Distrugge i flag di `PSW`; stesso discorso di `A` del precedente.

**Verifica sintetica.** `runtime/tests/runtime/switch_dispatch_test.py` (con
`switch_dispatch_test.s51` e `switch_dispatch_sim.rs`) costruisce a mano 14
forme di tabella: 7 dense (base 0x0000, 0x00FE, 0xFF00 con 32 case, 0x8000 con
un solo case, 0x1234, 0x0100 e 0xFF00 con 255 case e span 254) e 7 sparse
(range e singoli, solo singoli, solo range, tabella vuota, range degenere
`first == last`, range 0…255, singolo 0xFF). Per ogni selettore esegue tutte
le 14 tabelle; il caso eseguito viene scritto in un record di 17 byte con
`A`, `PSW`, `R0`-`R7`, `B`, `DPL`, `DPH`, `SP` e `?V0`. Sono usati 548
selettori diretti (tutti i valori 0…255, i bordi di ogni tabella, `min-1`,
`max+1`, 0x7FFF/0x8000/0xFFFE/0xFFFF) più 10.000 selettori pseudo-casuali
(`splitmix64`, seed `0x5EED5A17C0DE1234`). Il test confronta l'intero record
fra immagine di riferimento (CLib IAR) e candidata (solo
`switch_dispatch.s51`), verifica in Python il target atteso di ogni chiamata,
la preservazione di `R1`/`R2`-`R7` (dense) o `R0`-`R3`/`R4`/`R5`-`R7`/`B`
(sparse), `SP == 0x07`, `?V0 == 0xA5` e il banco di registri, controlla che
la mappa candidata non carichi moduli IAR, che quella di riferimento carichi
i moduli dense/sparse, che l'oggetto esporti i quattro simboli
(`a8051 --dump-ubrof`) e che una mutazione di controllo (`JC` → `JNC` nel
ramo fuori intervallo) venga rilevata. I vettori sono divisi in blocchi da
420 per il limite di ~200.000 byte del simulatore. Esito: PASS, 147.672
dispatch, hash condiviso
`fbfb5f3654dfc01d992c1716dc2136d7007490c0754b96bf9ea8f356ca9ad165`.

**Verifica sul codice C compilato.** `runtime/tests/runtime/switch_dispatch_c_test.py`
compila `switch_dispatch_cases.c` con gli stessi flag di produzione di
`build.sh` (`--code_model banked --data_model large --calling_convention
xdata_reentrant --core=plain --dptr=16,1 --place_constants=data_rom
--nr_virtual_regs 16 -Ohz -e`). Il file contiene cinque funzioni con switch
pesanti: 20 singoli sparsi, nove gruppi di range adiacenti, uno switch misto,
uno con fallthrough e uno su `unsigned int` (quest'ultimo resta una catena di
confronti, senza runtime). Le funzioni sono marcate `__near_func` e le due
immagini usano stub di test per `?FUNC_ENTER_XDATA`/`?FUNC_LEAVE_XDATA`,
`?V0` e `__INIT_XDATA_Z`: lo stack xdata/banked non è ancora implementato nel
runtime libero e non deve entrare nella prova; la tabella emessa dal
compilatore è la stessa di una funzione banked. Il riferimento linka la CLib
IAR e carica solo i moduli `?UC_SWITCH_SPARSE`, `?UC_JMP_IF_IN_RANGE` e
`?UC_JMP_IF_VALUE` (tutti gli altri simboli sono risolti dagli stub); il
candidato linka `switch_dispatch.s51` e gli stub e non carica alcun modulo
IAR. Sono usati 269 selettori diretti più 10.000 pseudo-casuali
(`splitmix64`, seed `0xC0DE5A17C0FFEE42`), per 51.345 chiamate; per ognuna
si confrontano fra le due immagini il record completo di 24 byte (case
eseguito, valore di ritorno e i 15 byte di stato post-chiamata: `A`, `PSW`,
`R0`-`R7`, `B`, `DPL`, `DPH`, `SP`, `?V0`) e con il valore atteso calcolato in
Python il case eseguito (byte scritti in `out[]`) e il valore di ritorno (byte
in `R1`, oppure `R2`/`R3` per `unsigned int`). È inclusa una mutazione di
controllo (`XRL A,R4` → `ORL A,R4`) e il controllo dei quattro simboli
esportati. Esito: PASS, hash condiviso
`e6e55a025918e79b09615f3d42dafa48288d5a290d6ac790568316b258693d1e`.

**Comandi.**

- `python3 runtime/tests/runtime/switch_dispatch_test.py`
- `python3 runtime/tests/runtime/switch_dispatch_c_test.py`

`ICC8051_A8051`, `EXEC_XLINK`, `EXEC_CLIB` sovrascrivono i percorsi degli
strumenti; `SWITCH_DISPATCH_WORK` e `SWITCH_DISPATCH_C_WORK` scelgono la
directory di lavoro (altrimenti `mktemp -d` in `/tmp`, rimossa alla fine).

**Coincidenza con IAR.** I quattro routine, linkate allo stesso indirizzo dei
moduli IAR, sono byte per byte identiche ai rispettivi moduli della CLib
(confronto su `?US_SWITCH_DENSE` 0x2C…0x71, `?UC_SWITCH_SPARSE` 0x72…0x9B,
`?UC_JMP_IF_IN_RANGE` 0x9C…0xBA, `?UC_JMP_IF_VALUE` 0xBB…0xD0). La coincidenza
è ammessa dalla decisione del 2026-12-07; il codice è stato scritto dal
contratto misurato, con etichette e commenti propri.

## Chiamate fra banchi e frame xdata

`runtime/src/banked_cc2530.s51` implementa il supporto al code model `banked`
del CC2530: la chiamata a una funzione che vive in un'altra banca di codice, il
ritorno, il relay di dispatch e l'ingresso/uscita dal frame xdata di una
funzione banked. I tre helper di chiamata (`?BCALL`, `?BRET`, `?BDISPATCH`)
stanno nella banca radice, segmento `CSTART:CODE`; le due routine di frame
(`?BANKED_ENTER_XDATA`, `?BANKED_LEAVE_XDATA`) stanno in `RCODE:CODE`. Il
registro di banca è `?CBANK`, cioè `FMAP` del CC2530, fornito dal linker con
`-D?CBANK=0x9F`; la build usa `-D?CBANK_MASK=FF`, quindi non applica maschere.

`?BCALL` e `?BDISPATCH` condividono lo stesso modello: spingono la banca del
chiamante, cambiano `?CBANK` e trasferiscono il controllo al callee senza
chiamarlo, così il callee trova sul stack un contesto di ritorno di tre byte
con la banca salvata sopra l'indirizzo a 16 bit. Il callee esce con `?BRET`,
che ripristina la banca e ritorna. Le due routine di frame spostano quel
contesto dentro il frame xdata, lo rimuovono dallo stack idata e lo ricostruiscono
all'uscita.

| Simbolo | Ingressi | Uscita | Distrutti | Preservati | Stack |
|---|---|---|---|---|---|
| `?BCALL` | `A` = byte di pagina (banca) del callee, `DPTR` = indirizzo a 16 bit nella banca | salta (non chiama); il callee vede il contesto di ritorno a tre byte (banca del chiamante sopra l'indirizzo); `A = 0`, `DPTR` invariato | `A` (azzerato), `?CBANK` (portato alla banca del callee) | `DPTR`, `R0`-`R7`, `B`, `PSW`, `?V0` | +1 byte (`PUSH ?CBANK`), che resta come contesto di ritorno e viene rimosso da `?BRET` |
| `?BRET` | entrata per salto, mai per chiamata; banca del chiamante in cima al contesto di ritorno | ritorna al chiamante della funzione banked; `?CBANK` ripristinato | `?CBANK` (ripristinato), `SP` (consuma banca e indirizzo di ritorno) | `A`, `DPTR`, `R0`-`R7`, `B`, `PSW`, `?V0` | −3 byte: −1 (`POP ?CBANK`) e −2 (indirizzo di ritorno consumato dal `RET`) |
| `?BDISPATCH` | nessun registro; il return address della `LCALL` punta ai tre byte `DC24` del relay (low, high, page) | salta nel callee; `A` = byte di pagina, `DPTR` = indirizzo dei dati del relay; contesto di ritorno a tre byte (banca corrente, poi low e high dell'indirizzo del callee) | `A`, `DPTR`, `?CBANK`, `SP` | `R0`-`R7`, `B`, `PSW`, `?V0` | −2 (return address della `LCALL`) +3 (banca, low, high); il `RET` ne consuma 2: resta la banca |
| `?BANKED_ENTER_XDATA` | `A` = dimensione frame negativa (`|A| = 8 + nv`); stack con il return address della `LCALL` e, sotto, il contesto di ritorno banked | ritorna all'istruzione dopo la `LCALL` con `SP` cinque byte sotto il valore d'ingresso; contesto banked copiato nel frame xdata; `?XSP` aggiornato; `A` = byte alto del return address della `LCALL`, `R0` = byte basso, `R6` = byte alto | `A`, `R0`, `R6`, `DPTR`, `?XSP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.P` (segue `A`); `SP` | `R1`-`R5`, `R7`, `?VB`, `?V0`..`?V(nv-1)`, `?CBANK`, bit `0xAF` | netto −5 byte rispetto all'ingresso: −2 della `LCALL` e −3 del contesto banked, spostati nel frame |
| `?BANKED_LEAVE_XDATA` | `R7` = nv, `?XSP` punta al frame; entrata per `LJMP` | ripristina `R6`, `?VB`, `?V0`..`?V(nv-1)`, `R7` dal frame, spinge i cinque byte di ritorno, ripristina `?XSP`, carica i due byte di riempimento in `DPTR` e salta a `?BRET` | `A`, `DPTR`, `R0`, `R6`, `R7` (sovrascritti con i valori del frame), `?XSP`; bit `0xAF` temporaneo | `R1`-`R5`, `B`, `PSW` (flag), `?VB`, `?V0`..`?V(nv-1)`, `?CBANK` (via `?BRET`) | netto 0: spinge 5 byte, poi 2 finiscono in `DPTR`, 1 in `?BRET` e 2 nel `RET` |

Note:

- **Contesto di ritorno.** `?BCALL` e `?BDISPATCH` lasciano sul stack idata la
  banca del chiamante sopra l'indirizzo a 16 bit del callee. Il callee non
  esegue mai una `RET` diretta: esce con `?BRET`, che fa `POP ?CBANK` e poi
  `RET` verso l'indirizzo sottostante. Per questo `?BRET` va raggiunto solo per
  salto, mai con una `LCALL`; il suo ingresso presuppone che la banca sia in
  cima al contesto.
- **Relay e ordine del `DC24`.** Per ogni funzione banked il compilatore emette
  `??<function>::?relay` con `LCALL ?BDISPATCH` seguito da `DC24 <indirizzo a
  24 bit>`; l'indirizzo del relay è anche l'indirizzo della funzione. I tre byte
  sono, nell'ordine, low, high e page: `?BDISPATCH` li legge con `MOVC` agli
  offset `0`, `1` e `2` (`CLR A`, `MOV A,#1`, `MOV A,#2`), spinge low e high,
  scrive page in `?CBANK` e con la `RET` salta nel callee. Al salto `A` contiene
  la pagina e `DPTR` punta all'inizio dei dati del relay, non al callee.
  L'ordine low/high/page è confermato end-to-end: `xlink` emette `DC24 target`
  come byte basso, byte alto e byte di pagina (misura: target a 0x0118 →
  `18 01 00`), esattamente i tre byte che `?BDISPATCH` legge agli offset `0`,
  `1` e `2`.
- **Frame.** `?XSP` è una word a 16 bit in DATA (0x18 nella baseline); lo stack
  xdata cresce verso indirizzi bassi e il chiamante passa la dimensione come
  byte negativo. La dimensione è `8 + nv`, dove `nv` è il numero di registri
  virtuali usati dalla funzione; `nv` si ricava come `|framesize| - 8` e diventa
  il contatore del ciclo `DJNZ` in `R6` (quindi `R6` è distrutto). Layout dal
  nuovo `?XSP` verso l'alto: `[0]` `R6` del chiamante, `[1]` `?VB`,
  `[2..2+nv-1]` `?V0`..`?V(nv-1)`, `[2+nv]` `R7` del chiamante,
  `[3+nv]` return address low, `[4+nv]` return address high, `[5+nv]` banca del
  chiamante, `[6+nv]` e `[7+nv]` i due byte di riempimento.
- **Copia e rimozione del contesto.** `?BANKED_ENTER_XDATA` legge cinque byte
  dello stack idata agli offset `[SP-6]`, `[SP-5]`, `[SP-4]`, salta `[SP-3]` e
  `[SP-2]`, poi `[SP-1]` e `[SP]` (con `SP` al valore che ha dopo i due `PUSH`
  del `DPTR`). Sono return low, return high, banca e i due byte di riempimento,
  e vengono scritti nel frame. Poi la
  sequenza `DEC SP`/`POP`/`DEC SP`/`PUSH`/`RET` riporta il controllo dopo la
  `LCALL` con `SP` cinque byte sotto l'ingresso: il contesto banked non è più
  sullo stack idata. Al ritorno `A` è il byte alto del return address della
  `LCALL`, `R0` il byte basso e `R6` ancora il byte alto.
- **Sezione critica EA sui due percorsi.** L'aggiornamento di `?XSP` è protetto
  dal bit `0xAF` (`IE.7`, abilitazione globale degli interrupt):
  l'istruzione `JBC 0xAF,enter_frame_ea` (byte `10 AF 08`) azzera EA e salta
  al percorso di ripristino solo se era attivo. I due percorsi salvano `?XSP`
  nello stesso ordine, prima `?XSP+1` e poi `?XSP`: se EA era attivo il salto
  porta a `MOV ?XSP+1,DPH` / `MOV ?XSP,DPL` / `SETB 0xAF`; se EA era già spento
  il `JBC` non salta e le stesse due `MOV` sono eseguite senza `SETB` (corretto,
  perché EA era già 0), quindi il percorso a EA spento non tocca EA. `R7` non
  viene mai modificato da `?BANKED_ENTER_XDATA`: viene solo letto e copiato nel
  frame; è `?BANKED_LEAVE_XDATA` a ripristinarlo. `?BANKED_LEAVE_XDATA`
  rispecchia la stessa guardia: `JBC 0xAF,leave_frame_ea`, poi `?XSP` è scritto
  da `DPTR` con `MOV ?XSP,DPL` seguito da `MOV ?XSP+1,DPH` (prima il byte
  basso), e `SETB 0xAF` compare solo nel percorso in cui il bit era attivo.
- **Byte di riempimento e `DPTR`.** All'ingresso `?BANKED_ENTER_XDATA` salva i
  due byte del `DPTR` con due `PUSH ACC`; sono essi a finire nel frame come
  `[6+nv]` e `[7+nv]` (visibile nel sorgente). `DPTR` non viene ripristinato:
  è distrutto e al ritorno punta appena sopra il frame. `?BANKED_LEAVE_XDATA`
  rispinge quei due byte e li consuma con `POP DPH`/`POP DPL`, quindi al
  ritorno `DPTR` vale quello che valeva all'ingresso di
  `?BANKED_ENTER_XDATA`, non necessariamente quello del chiamante della
  funzione banked. I due byte servono a mantenere speculare il percorso di
  uscita; il loro contenuto non ha altro ruolo.
- **Uscita dal frame.** `?BANKED_LEAVE_XDATA` è l'immagine speculare: legge dal
  frame `R6`, `?VB`, i registri virtuali con un ciclo `DJNZ R7` e infine `R7`,
  quindi spinge return low, return high, banca e i due byte di riempimento.
  Aggiorna `?XSP` con la stessa guardia su `0xAF`, carica i due byte di
  riempimento in `DPTR` e salta a `?BRET`, che ripristina la banca e ritorna al
  chiamante della funzione banked. Il saldo netto sullo stack idata è zero.
- **Caso `nv = 0`.** Con `framesize` 8 (`nv = 0`) i contatori sono zero e i
  cicli `DJNZ R6` di `?BANKED_ENTER_XDATA` e `DJNZ R7` di
  `?BANKED_LEAVE_XDATA` iterano 256 volte invece di zero. L'ingresso scrive
  quindi 256 byte di registri virtuali nel frame xdata oltre la sua dimensione;
  l'uscita ripristina 256 registri virtuali e sovrascrive tutta la IDATA,
  compresi i propri `R0`/`R7` e lo stack del chiamante. Il test differenziale
  copre `ENTER`, `?BCALL` e `?BDISPATCH` con `nv = 0` e copre `LEAVE` e la
  sequenza enter→leave solo per `nv = 1`…16: il comportamento a 256 iterazioni
  di `?BANKED_LEAVE_XDATA` con `nv = 0` non è quindi coperto dal test, ma si
  ricava dalla sequenza di istruzioni ed è identico per costruzione, perché il
  modulo candidato è byte per byte identico a quello IAR. La dimensione passata
  dal compilatore deve quindi essere almeno 9.
- **Chi li richiede.** Per ogni funzione banked il compilatore emette nel
  prologo `MOV A,#framesize` / `LCALL ?BANKED_ENTER_XDATA` / `MOV A,#n` /
  `LCALL ?ALLOC_XSTACK8` e nell'epilogo `MOV A,#n` / `LCALL ?DEALLOC_XSTACK8` /
  `MOV R7,#nv` / `LJMP ?BANKED_LEAVE_XDATA`; una funzione banked foglia che non
  ha bisogno di frame termina con `LJMP ?BRET`; le chiamate a funzioni banked
  passano per `LCALL ??<function>::?relay`. Servono quindi al compilatore
  `?BANKED_ENTER_XDATA`, `?BANKED_LEAVE_XDATA`, `?BDISPATCH` (attraverso i
  relay) e `?BRET`. Le librerie TI precompilate (`Router-Pro`,
  `EndDevice-Pro`, `Security`, `TIMAC-CC2530`) riferiscono
  `?BANKED_ENTER_XDATA`, `?BANKED_LEAVE_XDATA`, `?BDISPATCH` e `?BRET`; non
  riferiscono `?BCALL`. Nei call site descritti per il compilatore `?BCALL`
  non compare: resta pubblicato perché fa parte del gruppo e della CLib, ma il
  suo uso in questa baseline non è stato osservato (da confermare).
- **Dipendenze.** Il sorgente dichiara `EXTERN ?CBANK`, `?RESET_CODE_BANK`,
  `?XSP`, `?VB`, `?V0` e `REQUIRE ?RESET_CODE_BANK`. Misurato dalle tabelle
  della CLib: `?BANKED_ENTER_XDATA` ha extern `?V0`, `?VB`, `?XSP`;
  `?BANKED_LEAVE_XDATA` ha extern `?VB`, `?V0`, `?XSP` e `?BRET`;
  `?BANKED_CODE_SUPPORT` ha extern `?CBANK` e `?RESET_CODE_BANK` più `REQUIRE`
  su quest'ultimo. `?RESET_CODE_BANK` è definito da `chipcon_cstartup.s51` di
  Z-Stack. Il modulo candidato è un unico file con questi extern e un solo
  `REQUIRE ?RESET_CODE_BANK`, nei segmenti `CSTART` (i tre helper di chiamata)
  e `RCODE` (le due routine di frame); un link di prova candidato risolve tutti
  e cinque i simboli con zero external non definiti, senza alcun modulo
  `LIBRARY` nella mappa e senza menzioni di `cl-pli-blxd`. Le letture UBROF
  usate per gli extern sono state fatte con il dump di `xlink`
  (`xlink --dump-ubrof file.r51`); l'`a8051` IAR non offre un'opzione
  equivalente.
- **Varianti near e avvio.** I due frame near `?FUNC_ENTER_XDATA` e
  `?FUNC_LEAVE_XDATA` (dimensione `7 + nv`, nessuna banca nel contesto di
  ritorno) non sono in questo modulo: stanno nel modulo del gruppo 6,
  `runtime/src/xdata_stack.s51`, sezione «Stack xdata: allocatori,
  displacement, push, chiamata indiretta e frame». `__INIT_XDATA_Z`, usato
  anche come stub nel test di questo gruppo, non appartiene al gruppo 6: è una
  parte `CSTART` del modulo `?cmain` della CLib, implementata dal gruppo 8
  (`runtime/src/startup_cc2530.s51`, sezione «Avvio: ?cmain, inizializzazione
  dei segmenti e ?cexit»).

### Misura

- Il contratto è stato ricavato dall'immagine baseline IAR di GenericApp
  CoordinatorEB e dalle tabelle di moduli e simboli della CLib: disassemblando
  i cinque moduli per ingressi, uscite, registri distrutti e uso dello stack, e
  leggendo gli extern dai dump UBROF. Le dimensioni misurate sono 0x6C byte per
  `?BANKED_ENTER_XDATA`, 0x46 per `?BANKED_LEAVE_XDATA`, 21 per `?BDISPATCH`,
  6 per `?BCALL` e 3 per `?BRET`. Il sorgente candidato è stato scritto da
  questo contratto misurato, con etichette e commenti propri.
- Il registro di banca è misurato essere `FMAP` a 0x9F, fornito dal linker con
  `-D?CBANK=0x9F`. La build usa `-D?CBANK_MASK=FF`: il valore passa senza
  mascheramento e sono le varianti `FF` a essere in uso. Le altre varianti di
  maschera IAR (`30`, `03`, `07`) esistono nel modulo CLib
  `?BANKED_CODE_SUPPORT` ma non sono referenziate da questa build.
- Sono misurati dal disassemblaggio e verificati dal test differenziale e dal
  modello, dove il comportamento è osservabile: il contesto di ritorno a tre
  byte condiviso da `?BCALL` e `?BDISPATCH`; il layout del relay low/high/page
  e la lettura a offset 0/1/2; il layout del frame e il calcolo di `nv` come
  `|framesize| - 8`; la copia dei cinque byte idata, la rimozione del contesto
  e il saldo di `SP` a −5 per l'ingresso; la guardia su `0xAF` con i due
  percorsi che salvano `?XSP` nello stesso ordine e non toccano `R7`; il fatto
  che i due byte di riempimento finiscano in `DPTR` all'uscita; il saldo nullo
  di `?BANKED_LEAVE_XDATA`. Le dipendenze esterne e il `REQUIRE` su
  `?RESET_CODE_BANK` restano verificati dal link.
- Dal sorgente e confermato dal modello: che i due byte di riempimento siano i
  byte del `DPTR` salvati con i due `PUSH ACC` all'ingresso; il modello verifica
  che all'ingresso `frame[6+nv] = DPL` e `frame[7+nv] = DPH`. Resta dal
  sorgente, non da misura, che `?BCALL` non compaia nei call site del
  compilatore e non sia richiesto dalle librerie TI elencate: è un'assenza
  osservata nelle fonti sopra e va confermata dal test.
- **Dimensioni e identità dei byte.** In link di prova equivalenti (con lo
  stesso stub, gli stessi piazzamenti, `-D?CBANK=0x9F`; il riferimento è lo
  stub più la CLib con `-C`, `-e?BCALL_FF=?BCALL`, `-e?BRET_FF=?BRET` e
  `-e?BDISPATCH_FF=?BDISPATCH`, il candidato è lo stub più il modulo nuovo) le
  routine occupano `?BCALL` 6 byte a 0x0012, `?BRET` 3 byte a 0x0018,
  `?BDISPATCH` 21 byte a 0x001B, `?BANKED_ENTER_XDATA` 108 byte (0x6C) a
  0x0030 e `?BANKED_LEAVE_XDATA` 70 byte (0x46) a 0x009C: 208 byte di codice
  in tutto nei segmenti `CSTART` e `RCODE`. I byte di codice delle due immagini
  sono identici per tutte e cinque le routine e i due link riportano «Errors:
  none, Warnings: none»: l'identità byte per byte con i moduli IAR è quindi
  misurata, non solo attesa, come da decisione accettata sull'identità del codice macchina. Il riferimento di prova riproduce anche i byte di `GenericApp.hex`
  per `?BCALL_FF`, `?BRET_FF`, `?BDISPATCH_FF` e `?BANKED_ENTER_XDATA`; per
  `?BANKED_LEAVE_XDATA` differisce solo nell'operando assoluto traslato della
  sua `LJMP ?BRET`.
- **Differenziale.** `runtime/tests/runtime/banked_cc2530_test.py` passa:
  2.560 vettori diretti con `nv = 1`…16 su tutte e cinque le chiamate, 160
  vettori diretti `nv = 0` su `ENTER`/`?BCALL`/`?BDISPATCH`, 10.000 vettori
  pseudo-casuali su tutte e cinque le chiamate, 63.280 chiamate in tutto. Per
  ogni chiamata l'uscita del candidato è byte per byte identica a quella di
  riferimento della CLib IAR (finestra XDATA di 40 byte più 47 byte di stato
  post-chiamata, senza filtri); sha256 dell'uscita confrontata, concatenata:
  `c05ee0860bf19e398e153fc5ded6e2edeabc9a1f3406b086f8464c73f195d391`.
  Un'esecuzione precedente riportava `dc69a1f3…`; l'hash è cambiato perché il
  test è stato corretto: i tre byte `DC24` del relay sono ora letti con una
  ricarica di `DPTR` prima di ogni `MOVC`, e lo stub di `?BCALL` registra la
  banca che il callee vede davvero preservando `A` e `DPTR`. La mappa candidata
  non contiene moduli IAR e l'oggetto esporta tutti e cinque i simboli: il
  controllo usa `xlink --dump-ubrof <oggetto>` e verifica che i cinque nomi
  `?…` compaiano come record `t_scoped_name`.
- **Modello indipendente.** Il modello Python, applicato a ogni record di
  entrambe le immagini (candidata e riferimento IAR), esegue 3.417.120
  asserzioni di campo con 0 fallimenti. Ricalcola dal solo vettore la finestra
  di riempimento, i byte del frame, `?XSP`, `SP`, `DPTR`, `A`, `R0`-`R7`, `B`,
  `?VB`, `?V0`..`?V15`, `?CBANK`, il bit `EA`, il byte marcatore, i byte del
  relay e i byte significativi dello stack idata. Gli indirizzi dipendenti dal
  link non sono fissati nel codice: l'harness esporta `PUBLIC enter_return`,
  `leave_return`, `seq_return`, `bcall_return`, `bdispatch_return`,
  `bcall_target`, `dispatch_target`, `dispatch_relay_data` e `?V0`, e il driver
  li legge dalla mappa `xlink`; i byte del relay sono letti dall'immagine di
  codice emessa dal linker e incrociati con la mappa.
- **Campi non predicati.** Il modello non predice i flag `PSW` esatti dopo la
  chiamata (coperti dal confronto con il riferimento; solo il bit `EA` è
  controllato a parte), i byte di stack idata stantii lasciati dalle `LCALL`
  precedenti (`ENTER` indice 7, `LEAVE`/`SEQUENCE` 5-7, `BCALL` 3-7,
  `BDISPATCH` 5-7) e la finestra di `ENTER` con `nv = 0` da `base+2` in poi:
  con `nv = 0` il ciclo `DJNZ R6` riversa 256 byte letti da IDATA del test
  rimasti da chiamate precedenti, non ricavabili dal vettore. Restano
  verificati `window[0:6]`, tutti i registri, `?XSP`, `DPTR = base+264` e lo
  stack.
- **Mutazioni di controllo.** Due mutazioni sono applicate a una copia
  temporanea del modulo dentro la directory di lavoro, ciascuna assemblata,
  linkata come candidato e richiesta di differire dall'uscita di riferimento e
  di caricare il modulo mutato nella mappa, e entrambe sono rilevate:
  `MOV ?CBANK,A` → `NOP` in `?BCALL` e il primo `INC DPTR` del riempimento del
  frame di `?BANKED_ENTER_XDATA` → `NOP`. La prima è invisibile nello stato
  post-chiamata (perché `?BRET` ripristina `?CBANK`), ed è per questo che lo
  stub di `?BCALL` registra la banca che il callee vede.

## Stack xdata: allocatori, displacement, push, chiamata indiretta e frame

`runtime/src/xdata_stack.s51` (modulo `xdata_stack`, segmento `RCODE:CODE`)
implementa il supporto allo stack xdata del CC2530 per le funzioni near: gli
allocatori, gli helper di displacement, il push degli argomenti, la chiamata
indiretta e i frame di funzione e di interrupt. Pubblica 26 nomi: i 23 nomi
esportati dai corrispondenti moduli della CLib IAR più i tre alias interni
`?ADD_XSTACK_DISP8`, `?XSTACK_DISP8` e `?XSTACK_DISP8_RP`. Dipende da `?XSP`,
`?V0`, `?VB`, `?MOVE_LONG8_XDATA_IDATA` (sezione «Move di 8 byte») e
`?MOVE_LONG8_XDATA_XDATA`.

Lo stack xdata cresce verso indirizzi bassi e `?XSP` è una word a 16 bit in
DATA che punta al primo byte del blocco corrente (per un frame, il suo byte
`[0]`). Gli allocatori usano una dimensione biasata: per `n` byte il chiamante
passa `A = (256 − n) & 0xFF` e l'allocatore calcola
`?XSP_new = ?XSP_old + A − 256`; `A = 0` sottrae quindi 256 byte e non è un
no-op. La deallocazione è invece una vera somma. Ogni aggiornamento di `?XSP`
è protetto dal bit `0xAF` (`IE.7`, abilitazione globale degli interrupt) con
`JBC`/`SETB`, così `EA` viene ritrovato al valore d'ingresso sia che fosse 0
sia che fosse 1.

| Simbolo | Ingressi | Uscita | Distrutti | Preservati | Stack |
|---|---|---|---|---|---|
| `?ALLOC_XSTACK8` | `A` = dimensione biasata `(256 − n) & 0xFF` | `?XSP = ?XSP + A − 256`, cioè alloca `n` byte; `A = 0` sottrae 256 | `A`, `?XSP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.P` | `R0`-`R7`, `B`, `DPTR`, `?V0`, `?VB`, `SP`, `EA` | 0 |
| `?DEALLOC_XSTACK8` | `A` = `n` in 0..255 (vera addizione) | `?XSP = ?XSP + A`; `A = 0` è un no-op | `A`, `?XSP` | `R0`-`R7`, `B`, `DPTR`, `?V0`, `?VB`, `SP`, tutto `PSW` (`C`, `AC`, `OV`, `P`, `F0`, banco), `EA` | 2 byte temporanei (`PUSH PSW`/`POP PSW`) |
| `?ADD_XSTACK_DISP8`, `?ADD_XSTACK_DISP0_8` (stesso indirizzo) | `A` = dimensione biasata `(256 − n) & 0xFF` | `?XSP = ?XSP + A − 256`; `DPTR` = nuovo `?XSP`; `A` = byte basso del nuovo `?XSP`; `C` = riporto dell'`ADD` | `A`, `DPTR`, `?XSP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.P` | `R0`-`R7`, `B`, `?V0`, `?VB`, `SP`, `EA` | 0 |
| `?XSTACK_DISP0_8` (`?XSTACK_DISP8` interno) | `A` = displacement senza segno 0..255 | `DPTR = ?XSP + A` (non modifica `?XSP`); `A` = byte alto del risultato; `C` = riporto dell'`ADDC` alto | `A`, `DPTR`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.P` | `R0`-`R7`, `?XSP`, `B`, `?V0`, `?VB`, `SP`, `EA` | 0 |
| `?XSTACK_DISP100_8` (`?XSTACK_DISP8_RP` interno) | `A` = displacement 0..255 | `R0:R1 = ?XSP + A` (`R0` basso, `R1` alto); `A` = byte alto; `C` = riporto alto; `DPTR` intatto | `A`, `R0`, `R1`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.P` | `R2`-`R7`, `DPTR`, `?XSP`, `B`, `?V0`, `?VB`, `SP`, `EA` | 0 |
| `?XSTACK_DISP101_8` | `A` = displacement 0..255 | `R2:R3 = ?XSP + A`; `A` = byte alto; `C` = riporto alto; `DPTR` intatto | `A`, `R2`, `R3`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.P` | `R0`, `R1`, `R4`-`R7`, `DPTR`, `?XSP`, `B`, `?V0`, `?VB`, `SP`, `EA` | 0 |
| `?XSTACK_DISP102_8` | `A` = displacement 0..255 | `R4:R5 = ?XSP + A`; `A` = byte alto; `C` = riporto alto; `DPTR` intatto | `A`, `R4`, `R5`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.P` | `R0`-`R3`, `R6`, `R7`, `DPTR`, `?XSP`, `B`, `?V0`, `?VB`, `SP`, `EA` | 0 |
| `?XSTACK_DISP103_8` | `A` = displacement 0..255 | `R6:R7 = ?XSP + A`; `A` = byte alto; `C` = riporto alto; `DPTR` intatto | `A`, `R6`, `R7`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.P` | `R0`-`R5`, `DPTR`, `?XSP`, `B`, `?V0`, `?VB`, `SP`, `EA` | 0 |
| `?CALL_IND` | `DPTR` = indirizzo del target (near o relay di una funzione banked), `A` qualsiasi | salto a `DPTR` con `A = 0` e `DPTR` invariato; un target near ritorna con `RET` al chiamante | `A` | `DPTR`, `R0`-`R7`, `B`, `PSW`, `?V0`, `?VB`, `SP` | 0: la `RET` del target consuma il return address della `LCALL ?CALL_IND` |
| `?PUSH_XSTACK_I` (`_ONE`, `_TWO`, `_THREE`, `_FOUR` caricano 1..4) | `A` = numero di byte, `R0` = sorgente in IDATA | copia `A` byte da `@R0` a `[?XSP_new, ?XSP_old−1]`; `R0` e `DPTR` avanzati del conteggio (`DPTR = ?XSP_old`); `A` = valore che `R2` aveva all'ingresso | `A`, `R0`, `DPTR`, `?XSP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.P` | `R1`, `R2` (ripristinato), `R3`-`R7`, `B`, `?V0`, `?VB`, `SP`, `EA` | 1 byte (`PUSH` del conteggio), netto 0 |
| `?PUSH_XSTACK8_X` (`_ONE`, `_TWO`, `_THREE`, `_FOUR` caricano 1..4) | `A` = numero di byte, `DPTR` = sorgente in XDATA | copia `A` byte da `@DPTR` a `[?XSP_old−A, ?XSP_old−1]`; `DPTR` avanzato del conteggio; `A` = vecchio `R4` | `A`, `DPTR`, `?XSP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.P` | `R0`-`R7` (`R4` e `R5` salvati e ripristinati), `B`, `?V0`, `?VB`, `SP`, `EA` | 2 byte (vecchi `R4`, `R5`) più il return address della `LCALL` interna, tutti ripristinati |
| `?FUNC_ENTER_XDATA` | `A` = `(256 − (7+nv)) & 0xFF`; stack idata con il return address della `LCALL` sopra quello della funzione | ritorno dopo la `LCALL` con `SP` due byte sotto lo `SP` d'ingresso della funzione; `A` e `R6` = byte alto e `R0` = byte basso dell'indirizzo di continuazione; `DPTR = ?XSP_old` per `nv >= 1` (con `nv = 0`, `base + 263`); `?XSP = base = ?XSP_old − (7+nv)`, scritto prima il byte alto; frame `[0]` `R6` vecchio, `[1]` `?VB`, `[2..2+nv−1]` `?V0`..`?V(nv−1)`, `[2+nv]` `R7`, `[3+nv]`/`[4+nv]` return address della funzione, `[5+nv]`/`[6+nv]` `DPL`/`DPH` del chiamante | `A`, `R0`, `R6`, `DPTR`, `?XSP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.P` | `R1`-`R5`, `R7`, `B`, `?VB`, `?V0`..`?V(nv−1)`, `EA` | rimuove 4 byte (return address della `LCALL` e della funzione): il return address della funzione resta solo nel frame |
| `?FUNC_LEAVE_XDATA` | ingresso per `LJMP` (mai `LCALL`), `R7 = nv`, `?XSP` → frame | ripristina `R6`, `?VB`, `?V0`..`?V(nv−1)` e `R7`; spinge i quattro byte di coda; `?XSP = base + 7+nv`, scritto prima il byte basso; `POP DPH`/`POP DPL`/`RET` al return address della funzione; `DPTR` = `DPTR` del chiamante all'ingresso di ENTER; `R0 = ?V0+nv`; `A` = vecchio `DPH` | `A`, `DPTR`, `R0`, `R6`, `R7` (dal frame), `?XSP` | `R1`-`R5`, `B`, `PSW` (flag e banco), `?VB`, `?V0`..`?V(nv−1)`, `EA` | netto 0: spinge 4 byte, 2 finiscono in `DPTR` e 2 nella `RET` |
| `?INTERRUPT_ENTER_XSP` | `A` = `(256 − (13+nv)) & 0xFF`; stack con il return address della `LCALL` in cima, sotto l'`A` salvato dal prologo ISR e sotto il return address dell'interrupt | ritorno dopo la `LCALL` senza consumare né l'`A` salvato né il return address dell'interrupt (netto 0 rispetto a prima della `LCALL`); `A = B`, `R0 = 0`, `R1 = ?V0+nv`, `R2`-`R7` e `B` invariati; `DPTR = ?XSP_old` per `nv >= 1` (con `nv = 0`, `base + 269`); `?XSP = base = ?XSP_old − (13+nv)`, scritto prima il byte alto; frame `[0..3]` `R0`..`R3`, `[4..3+nv]` `?V0`..`?V(nv−1)`, `[4+nv..7+nv]` `R4`..`R7`, `[8+nv]` `DPH`, `[9+nv]` `DPL`, `[10+nv]` `PSW`, `[11+nv]` `?VB`, `[12+nv]` `B` | `A`, `R0`, `R1`, `DPTR`, `?XSP`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.P` (il `PSW` viene solo salvato, non ripristinato) | `R2`-`R7`, `B`, `?VB`, `?V0`..`?V(nv−1)`, `EA` | push temporanei (`PSW`, `DPL`, `DPH`) consumati nel frame; la `RET` consuma solo il return address della `LCALL` |
| `?INTERRUPT_LEAVE_XSP` | ingresso per `LJMP`, `R7 = nv`, l'`A` salvato dall'ISR in cima al return address dell'interrupt, `?XSP` → frame | ripristina `R0` (byte 0 del frame), `R1`-`R7`, `PSW`, `?VB`, `B` e `DPTR`; `?XSP = base + 13+nv`, scritto prima il byte alto; `RETI` con `A` = `A` salvato dall'ISR; `SP` esattamente alla posizione pre-interrupt | `A` (poi = `A` salvato dall'ISR), `?XSP` (aggiornato); `PSW`, `DPTR`, `R0`-`R7`, `B`, `?VB` riscritti con i valori del frame | `EA` (guardia su `0xAF`); il chiamante ritrova registri, `PSW`, `DPTR` e `?XSP` come prima dell'interrupt | consuma l'`A` salvato (`POP`) e il return address dell'interrupt (`RETI`): netto 0 |

Note:

- **Modulo e nomi.** Il modulo si chiama `xdata_stack`, vive in
  `RCODE:CODE` e ha 26 `PUBLIC`. I nomi dei moduli della CLib non sono simboli
  esportati: il modulo `?ADD_XSTACK_DISP8` esporta solo
  `?ADD_XSTACK_DISP0_8`; `?XSTACK_DISP8` esporta solo `?XSTACK_DISP0_8`;
  `?XSTACK_DISP8_RP` esporta `?XSTACK_DISP100_8`, `?XSTACK_DISP101_8`,
  `?XSTACK_DISP102_8` e `?XSTACK_DISP103_8`. Il nostro modulo tiene
  `?ADD_XSTACK_DISP8`, `?XSTACK_DISP8` e `?XSTACK_DISP8_RP` come alias
  `PUBLIC` interni agli stessi indirizzi, ma un link di riferimento contro la
  CLib deve usare i nomi esportati `…_DISP0_8`/`…_DISP100_8`…`…_DISP103_8`.
- **Simboli in più rispetto al piano.** Il modulo esporta anche
  `?PUSH_XSTACK8_X_ONE`, `?PUSH_XSTACK8_X_THREE` e `?XSTACK_DISP103_8`, che la
  CLib ha e che la lista del piano aveva omesso. Nessuno dei tre è riferito
  dalle tre baseline GenericApp né dalle librerie TI: esistono per completezza
  del rimpiazzo drop-in.
- **`__INIT_XDATA_Z` non appartiene al gruppo 6.** È un simbolo pubblico in
  CODE del modulo `?cmain` della CLib, in una parte `CSTART`, ed è implementato
  dal gruppo 8 (sezione «Avvio: ?cmain, inizializzazione dei segmenti e
  ?cexit»). È stato rimosso da questo modulo.
- **Aritmetica dell'allocazione.** `?ALLOC_XSTACK8` e `?ADD_XSTACK_DISP0_8`
  calcolano `?XSP_new = ?XSP_old + A − 256`: per `n` byte allocati il chiamante
  passa `A = (256 − n) & 0xFF`, e `A = 0` sottrae 256. `?DEALLOC_XSTACK8` è
  una vera addizione `?XSP_new = ?XSP_old + A` con `A = n` in 0..255, quindi
  `A = 0` è un no-op; inizia con un `NOP` e salva/ripristina l'intero `PSW`
  con `PUSH PSW`/`POP PSW`, così ogni flag e `EA` tornano invariati.
- **Displacement.** `?XSTACK_DISP0_8` e `?XSTACK_DISP100_8`…`?XSTACK_DISP103_8`
  calcolano `?XSP + A` con `A` spostamento senza segno 0..255 e non modificano
  `?XSP`. La variante `DISP0_8` restituisce `DPTR` (e `A` = byte alto del
  risultato, `C` = riporto dell'`ADDC` alto); le altre restituiscono `R0:R1`,
  `R2:R3`, `R4:R5` e `R6:R7` e non toccano `DPTR`.
- **`?ADD_XSTACK_DISP0_8` contro `?XSTACK_DISP0_8`.** I due nomi differiscono
  solo per il prefisso: il primo alloca davvero (applica il bias di 256 e
  aggiorna `?XSP`) e torna con il nuovo `?XSP` in `DPTR`; il secondo si limita
  a calcolare la somma senza modificare `?XSP`. Non vanno confusi: il push
  degli argomenti usa il primo.
- **`?CALL_IND`.** Sono due byte, `CLR A` / `JMP @A+DPTR`: il chiamante arriva
  con `LCALL ?CALL_IND`, al target `A = 0` e `DPTR` è invariato, e un target
  near ritorna con `RET`. Per un puntatore a funzione banked il chiamante mette
  in `DPTR` l'indirizzo del relay della funzione in banca radice
  (`LCALL ?BDISPATCH` seguito da `DC24 target`), mai l'indirizzo della funzione
  in banca: il relay costruisce il contesto di ritorno a tre byte e il target
  esce con `?BRET` (sezione «Chiamate fra banchi e frame xdata»).
- **`?PUSH_XSTACK_I`.** `A` è il conteggio (le varianti `_ONE`..`_FOUR`
  caricano 1..4), `R0` la sorgente in IDATA. Alloca il conteggio tramite
  `?ADD_XSTACK_DISP0_8` con il conteggio negato e copia il conteggio byte da
  IDATA a `R0` verso XDATA al nuovo `?XSP` tramite `?MOVE_LONG8_XDATA_IDATA`;
  `R0` e `DPTR` avanzano del conteggio, `R2` è preservato e `A` al ritorno è il
  valore che `R2` aveva all'ingresso. Con `A = 0` sottrae 256 byte e ne copia
  comunque 256, perché il contatore `DJNZ` della routine di move si avvolge.
- **`?PUSH_XSTACK8_X`.** `A` è il conteggio, `DPTR` la sorgente in XDATA.
  `?XSP − A` è calcolato direttamente, con `R4`/`R5` salvati e ripristinati;
  la copia legge XDATA a `DPTR` e scrive XDATA al nuovo `?XSP` tramite
  `?MOVE_LONG8_XDATA_XDATA`; `DPTR` avanza del conteggio; `R4`, `R5` e `R2`
  sono preservati e `A` al ritorno è il vecchio `R4`. Con `A = 0` `?XSP` resta
  invariato ma vengono copiati 256 byte.
- **Frame near.** La dimensione è `7 + nv` per `nv >= 1`, dove `nv` è il
  numero di registri virtuali; il frame parte da `base = ?XSP_old − (7+nv)` e
  il suo layout è
  `[0]` `R6` del chiamante, `[1]` `?VB`, `[2..2+nv−1]` `?V0`..`?V(nv−1)`,
  `[2+nv]` `R7`, `[3+nv]`/`[4+nv]` return address della funzione,
  `[5+nv]`/`[6+nv]` `DPL`/`DPH` del chiamante. All'ingresso di ENTER lo stack
  idata è `[SP]` = return high di ENTER, `[SP−1]` = return low di ENTER,
  `[SP−2]` = return high della funzione, `[SP−3]` = return low della funzione.
  ENTER ritorna all'istruzione dopo la `LCALL` con `SP` due byte sotto lo `SP`
  d'ingresso della funzione, quindi il return address della funzione esiste
  solo nel frame xdata. Le uscite misurate sono `A` e `R6` = byte alto e `R0` =
  byte basso dell'indirizzo di continuazione della `LCALL`: non sono zero e
  `R0` **non** è `?V0+nv` (questo corregge una lettura precedente). Restano
  invariati `R7`, `R1`-`R5`, `B`, `?VB`, `?V0`..`?V(nv−1)` e `EA`;
  `DPTR = ?XSP_old` e `?XSP = base`, scritto prima il byte alto. Le due
  formule valgono solo per `nv >= 1`: con `nv = 0` i cicli `DJNZ` di ENTER
  (`DJNZ R6` qui e `DJNZ R0` nel frame di interrupt) sono do-while, quindi un
  contatore nullo significa 256 iterazioni, l'ingombro reale del frame è
  `7 + 256 = 263` byte e `DPTR` finisce a `base + 263`, non a `?XSP_old`;
  `?XSP` resta comunque `base = ?XSP_old − 7`.
- **Uscita dal frame near.** `?FUNC_LEAVE_XDATA` si raggiunge solo per `LJMP`,
  con `R7 = nv`: ripristina `R6`, `?VB`, `?V0`..`?V(nv−1)` e `R7`, spinge i
  quattro byte di coda, aggiorna `?XSP` da `DPTR` (prima il byte basso), poi
  `POP DPH`/`POP DPL`/`RET` verso il return address della funzione conservato
  nel frame. `DPTR` finisce al `DPTR` del chiamante all'ingresso di ENTER, `R0`
  a `?V0+nv`, `A` al vecchio `DPH`; il saldo netto sullo stack idata è zero.
  Con `nv = 0` il ciclo `DJNZ R7` è do-while e gira 256 volte, come lo spill
  di ENTER descritto sopra.
- **Frame di interrupt.** La dimensione è `13 + nv` per `nv >= 1`;
  `base = ?XSP_old −
  (13+nv)` e il layout è `[0..3]` `R0`..`R3`, `[4..3+nv]` `?V0`..`?V(nv−1)`,
  `[4+nv..7+nv]` `R4`..`R7`, `[8+nv]` `DPH`, `[9+nv]` `DPL`, `[10+nv]` `PSW`,
  `[11+nv]` `?VB`, `[12+nv]` `B`. All'ingresso di ENTER lo stack idata è
  `[SP]` = return high di ENTER, `[SP−1]` = return low di ENTER, `[SP−2]` =
  l'`A` salvato dal prologo ISR, `[SP−3]`/`[SP−4]` = return address
  dell'interrupt; ENTER non consuma né l'`A` salvato né il return address
  dell'interrupt (netto 0 rispetto a prima della `LCALL`). Le uscite sono
  `A = B`, `R0 = 0`, `R1 = ?V0+nv`, `R2`-`R7` e `B` invariati,
  `DPTR = ?XSP_old` per `nv >= 1` (con `nv = 0`, `base + 269`), `EA`
  preservata; il `PSW` viene spinto per primo e
  finisce in `[10+nv]` (i tre `POP` lo estraggono per terzo), ma ENTER non lo
  ripristina: lo salva soltanto nel frame.
- **Uscita dal frame di interrupt.**
  `?INTERRUPT_LEAVE_XSP` si raggiunge per `LJMP` con `R7 = nv` e con l'`A`
  salvato in cima al return address dell'interrupt: ripristina `R0` (byte 0 del
  frame), `R1`-`R7`, `PSW`, `?VB`, `B` e `DPTR`, porta `?XSP` a
  `base + (13+nv)` e termina con `A` = l'`A` salvato dal prologo ISR e `RETI`
  verso il return address dell'interrupt, lasciando `SP` esattamente alla
  posizione pre-interrupt. Il `MOV PSW,A` ripristina i flag dal frame ma non
  `EA`, che vive in `IE` (bit `0xAF`) e non in `PSW`: dopo l'uscita `EA` è il
  valore che il vettore ha impostato, non quello che il `PSW` ripristinato
  contiene. Con `nv = 0` i cicli `DJNZ R0` e `DJNZ R7` girano 256 volte: le
  formule `13 + nv` e `DPTR = ?XSP_old` valgono solo per `nv >= 1`, mentre con
  `nv = 0` l'ingombro reale del frame è `13 + 256 = 269` byte e `DPTR`
  finisce a `base + 269` (`?XSP` resta `base = ?XSP_old − 13`).
- **Banco di registri dopo l'uscita.** L'harness esegue `capture_state` con
  `MOV PSW,#0`, che seleziona il banco 0, e il successivo `MOV PSW,A` di
  `?INTERRUPT_LEAVE_XSP` riporta il banco del frame: i registri visibili dopo
  un'uscita dipendono quindi dal banco attivo, ed è per questo che il modello
  tiene traccia del banco e non solo dei valori dei byte.
- **Ordine di scrittura di `?XSP`.** `?FUNC_ENTER_XDATA`,
  `?INTERRUPT_ENTER_XSP` e `?INTERRUPT_LEAVE_XSP` scrivono prima il byte alto
  (`MOV ?XSP+1,DPH` e poi `MOV ?XSP,DPL`); `?FUNC_LEAVE_XDATA` scrive invece
  prima il byte basso (`MOV ?XSP,DPL` e poi `MOV ?XSP+1,DPH`).
- **Call site del compilatore (flag di produzione).** Una funzione near con
  frame emette `MOV A,#-(7+nv)` / `LCALL ?FUNC_ENTER_XDATA` /
  `MOV A,#-autosize` / `LCALL ?ALLOC_XSTACK8` e, in epilogo,
  `MOV A,#autosize` / `LCALL ?DEALLOC_XSTACK8` / `MOV R7,#nv` /
  `LJMP ?FUNC_LEAVE_XDATA`. Un ISR emette `PUSH A` / `MOV A,#-(13+nv)` /
  `LCALL ?INTERRUPT_ENTER_XSP` / … / `MOV R7,#nv` /
  `LJMP ?INTERRUPT_LEAVE_XSP`. Gli argomenti sullo stack usano
  `MOV R0,#?Vn` + `LCALL ?PUSH_XSTACK_I_ONE`/`_TWO`/`_THREE`/`_FOUR`, oppure
  `MOV DPTR,#object` + `LCALL ?PUSH_XSTACK8_X_TWO`/`_FOUR`, oppure
  `MOV A,#-n` + `LCALL ?ALLOC_XSTACK8`. Una chiamata indiretta è
  `MOV DPL,<low>` / `MOV DPH,<high>` / `LCALL ?CALL_IND`. Le tre baseline
  GenericApp usano le varianti banked (gruppo 7) e quindi non caricano
  `?FUNC_*`.
- **Chi li richiede.** Le librerie TI precompilate riferiscono
  `?ALLOC_XSTACK8`, `?DEALLOC_XSTACK8`, `?XSTACK_DISP0_8`,
  `?XSTACK_DISP100_8`, `?XSTACK_DISP101_8`, `?XSTACK_DISP102_8`,
  `?CALL_IND`, `?PUSH_XSTACK_I_ONE`/`_TWO`/`_THREE`/`_FOUR`,
  `?PUSH_XSTACK8_X_TWO`/`_FOUR` e `__INIT_XDATA_Z`; non riferiscono
  `?ADD_XSTACK_DISP0_8`, `?FUNC_*`, `?INTERRUPT_*` né `?XSTACK_DISP103_8`.
- **Dipendenze.** Il sorgente dichiara `EXTERN ?XSP`, `?V0`, `?VB`,
  `?MOVE_LONG8_XDATA_IDATA` e `?MOVE_LONG8_XDATA_XDATA`. `?XSP`, `?V0` e
  `?VB` sono forniti dal link (avvio/registri virtuali), non da questo modulo.

### Misura

- **Identità con la CLib.** Ogni routine è byte per byte identica alla
  corrispondente routine della CLib IAR in link di prova equivalenti; le sole
  differenze sono gli operandi `LCALL` traslati dentro `?PUSH_XSTACK_I` (verso
  `?ADD_XSTACK_DISP0_8` e `?MOVE_LONG8_XDATA_IDATA`) e dentro
  `?PUSH_XSTACK8_X` (verso `?MOVE_LONG8_XDATA_XDATA`). L'identità è misurata,
  non solo attesa.
- **Allocatori, displacement, push e chiamata indiretta.**
  `runtime/tests/runtime/xdata_stack_test.py` (con `xdata_stack_test.s51` e
  `xdata_stack_sim.rs`) copre gli allocatori, gli helper di displacement, i
  due push e `?CALL_IND`: PASS con 6.810 vettori diretti più 10.000
  pseudo-casuali (16.810 vettori, 19.840 chiamate di primo livello); l'uscita
  del candidato è byte per byte identica a quella di riferimento della CLib
  IAR e sha256 dell'uscita confrontata è
  `ece2cbb95aea113f03ec6cff05a3792c1ed691bff0ad7efcd02846a25de1962a`. Il
  modello Python indipendente valuta 4.997.850 asserzioni su entrambe le
  immagini con 0 fallimenti; due mutazioni di controllo sono rilevate
  (`DEC ?XSP+1` → `NOP` in `?ALLOC_XSTACK8` e `CPL A` → `NOP` in
  `?PUSH_XSTACK_I`).
- **Frame.** `runtime/tests/runtime/xdata_frame_test.py` (con
  `xdata_frame_test.s51`, `xdata_frame_sim.rs` e la sonda estesa
  `runtime/tests/runtime/xdata_stack_callsites.c`) copre le due coppie di
  frame, frame annidati e misti, un interrupt sollevato mentre un frame è
  vivo, e una sonda compilata dal nostro `icc8051` (due funzioni near con
  frame che si chiamano fra loro più una funzione `__interrupt`): PASS con
  9.384 vettori diretti più 10.000 pseudo-casuali (19.384 vettori, 38.768
  record, 42.258 chiamate ai moduli) e sha256
  `72a64dcc30c7d867cb839537f7f852b8381d7163fab5c9054ef50fa6ed1a0759`,
  invariato.
- **Modello indipendente.** Il modello Python è implementato e passa: ricalcola
  ogni record di entrambe le immagini dal solo vettore e dalla mappa `xlink`
  (nessun indirizzo fissato nel codice) e copre tutti e dodici gli scenari
  (coppie enter/leave, annidamento, alloc/dealloc dentro un frame vivo, un
  interrupt sollevato mentre un frame è vivo e la sonda compilata), compresi i
  cambi di banco di registri, i clobber di `print_record` dell'harness, la
  sovrapposizione dei frame e `nv = 0`. Le asserzioni valutate sono 8.058.324
  (4.029.162 per immagine) con 0 fallimenti. La sonda C
  `runtime/tests/runtime/xdata_stack_callsites.c` è reimplementata in Python:
  sono predetti e verificati il suo ingresso, il valore, il bias, le uscite
  `xdata_probe_run` e `xdata_probe_isr`, insieme agli invarianti su `SP`,
  `?XSP = 0x3000` e `EA`.
- **Mutazioni di controllo.** Due mutazioni sono applicate a una copia del
  modulo dentro la directory di lavoro, ciascuna con il `FILE NAME` della mappa
  mutata che punta all'oggetto mutato e nessun modulo `LIBRARY`, e entrambe
  sono rilevate: (a) in `?FUNC_ENTER_XDATA` il primo `INC DPTR` dopo
  `xs_func_enter_save` sostituito da `NOP` — con 96 vettori `FUNC_ENTER`
  l'immagine mutata differisce dalla reference su 192 record su 192; (b) in
  `?INTERRUPT_LEAVE_XSP` `MOV PSW,A` sostituito da `NOP` — con 96 vettori
  `IRQ_SEQ` differisce su 84 record su 192. Un `IRQ_LEAVE` nudo non può
  mostrare la mutazione (b): l'harness precarica il byte `PSW` del frame con lo
  stesso `PSW` del vettore vivo all'ingresso e il `JBC` non tocca `CY`, quindi
  il `PSW` vivo è già uguale al byte del frame; è lo scenario `IRQ_SEQ` a
  entrare con flag contaminati da `ENTER` mentre il frame conserva il `PSW` del
  vettore, rendendo visibile il mancato ripristino.
- **Campi non predicati.** Il modello non predice i flag `PSW` grezzi e la
  parità di ogni stato contaminato da una routine `?*_ENTER` (il simulatore
  ricalcola `P` da `A`; `CY`/`AC`/`OV` sono residui di `ENTER`): il `PSW` è
  predetto solo dove è provatamente preservato (`?FUNC_LEAVE`) o ripristinato
  (`?INTERRUPT_LEAVE` e il primo record degli scenari `IRQ_SEQ`/`IRQ_NEST2`/
  `FUNC_IN_IRQ`). Per la sonda compilata non predice i registri della CPU,
  `DPL`/`DPH`, `B`, `?VB`, i registri virtuali e la sua finestra di frame di 64
  byte; restano fuori anche le celle di banco 0 sporcate dalla sonda, i byte 0 e
  1 dell'uscita di `xdata_probe_run` quando il vettore seleziona un banco
  diverso da 0, e i byte di spill di `ENTER` con `nv = 0` che corrispondono a
  DATA `0x33`..`0x3D` (stack idata vivo dell'harness e return address interni),
  mentre le celle derivabili `?V0`..`?V15`/`?VB`/`?XSP` sono predette.
- **Libreria.** `runtime/build.sh` elenca ora dodici moduli accettati
  (`string.c`, `long_compare.s51`, `long_addsub.s51`, `long_logic.s51`,
  `xload_xstore.s51`, `short_div_shift.s51`, `long_mul_div.s51`,
  `move_long8.s51`, `switch_dispatch.s51`, `banked_cc2530.s51`,
  `xdata_stack.s51`, `startup_cc2530.s51`) e `runtime/lib/clib-pli-blxd.r51` si
  ricostruisce con 12 moduli: un link di prova con
  `-C runtime/lib/clib-pli-blxd.r51` che riferisce i 40 simboli asm degli otto
  moduli assembler precedenti, i 5 simboli banked, i 26 pubblici di
  `xdata_stack` e i 18 di `startup_cc2530` riporta «Errors: none, Warnings:
  none» e risolve tutti gli 89, mentre lo stesso link senza la libreria
  fallisce con esattamente 89 extern non definiti; la mappa non contiene moduli
  IAR (gli unici `FILE NAME` sono l'oggetto della sonda e la libreria) e ogni
  modulo della libreria corrisponde uno-a-uno a un sorgente di `runtime/src`.
- **Call site.** Le sequenze elencate sopra sono state ricavate compilando la
  sonda con `icc8051` e gli stessi flag di produzione; la sonda è anche il
  secondo input del test dei frame. Per le tre baseline GenericApp vale quanto
  già osservato: usano le varianti banked, quindi `?FUNC_*` non compare nelle
  loro mappe, mentre le librerie TI forniscono i riferimenti elencati alla voce
  «Chi li richiede».
- Comandi: `python3 runtime/tests/runtime/xdata_stack_test.py` e
  `python3 runtime/tests/runtime/xdata_frame_test.py`.

## Avvio: ?cmain, inizializzazione dei segmenti e ?cexit

`runtime/src/startup_cc2530.s51` (modulo `startup_cc2530`, segmento
`CSTART:CODE`, nessuna parte `REORDER`, 18 nomi pubblici) fornisce la colla di
avvio che manca alla CLib quando si linka con il solo runtime libero: `?cmain`,
il gancio opzionale `__low_level_init_call`, le dodici routine di
inizializzazione dei segmenti e il piccolo ciclo di uscita (`exit`, `?C_EXIT`,
`?ROM_MONITOR_NOPS`). Le parti sono tutte `NOROOT` e il linker le concatena in
ordine di sorgente: l'esecuzione cade da `?cmain` in
`__low_level_init_call` (quando quella parte è collegata) e poi nelle dodici
routine fino a `?call_main`. Nessuna parte porta `REORDER`, perché l'ordine di
caduta fa parte del contratto.

Il runtime libero **non** deve definire `CSTARTUP`, `VIRTUAL_REGISTERS`,
`?V0`..`?V15`, `?XSP`, `?B0`, `?PSP` o `?VB`: `CSTARTUP` e
`VIRTUAL_REGISTERS` sono definiti da `chipcon_cstartup.s51` di Z-Stack, che è
già sulla linea di link, mentre `?VB` e `?CBANK` vengono dal linker
(`-D?VB=0x20`, `-D?CBANK=0x9F`). Questo corregge il piano, che assegnava
`CSTARTUP` e i registri virtuali al gruppo 8.

| Simbolo | Ingressi | Uscita | Distrutti | Preservati | Stack |
|---|---|---|---|---|---|
| `?cmain` | nessuno: si arriva con `LJMP ?cmain` dall'avvio | parte di dimensione zero, solo `REQUIRE ?call_main`; l'esecuzione prosegue nella prima parte inclusa che segue | — | — | 0 |
| `__low_level_init_call` | `R1` = valore restituito da `__low_level_init`; parte collegata solo se un oggetto dell'applicazione la riferisce | `R1 == 0` → `LJMP __skip_segment_init` (salta tutta la catena di init); `R1 != 0` → prosegue nella prima parte di init inclusa | `PSW.C` (dal `CJNE`) e gli altri registri come li lascia `__low_level_init` | `SP` (la coppia `LCALL`/`RET` è bilanciata), `EA` (nessuna delle due istruzioni lo tocca) | 0 netto (`LCALL`/`RET` di `__low_level_init`) |
| `__INIT_BDATA_Z`, `__INIT_DATA_Z`, `__INIT_IDATA_Z` | nessuno; `S = SFE − SFB` del segmento | `S` byte azzerati (esattamente `S`, nessuna scrittura se `S = 0`); `A = 0`, `R0 = 0`, `R1 = SFB+S`, `C = 0` | `A`, `R0`, `R1`, `PSW.C`, `PSW.P` | `R2`-`R7`, `B`, `DPTR`, `?V0`, `?VB`, `SP`, `EA`, `PSW.AC`, `PSW.OV`, `PSW.F0`, banco | 0 |
| `__INIT_PDATA_Z` | come sopra, con `R1 = LOW(SFB)` | `S` byte azzerati con `MOVX @R1,A`; `A = 0`, `R0 = 0`, `R1 = LOW(SFB)+S` (mod 256), `C = 0` | `A`, `R0`, `R1`, `PSW.C`, `PSW.P` | `R2`-`R7`, `B`, `DPTR`, `?V0`, `?VB`, `SP`, `EA`, `PSW.AC`, `PSW.OV`, `PSW.F0`, banco | 0 |
| `__INIT_XDATA_Z`, `__INIT_IXDATA_Z` | nessuno; `S = SFE − SFB` del segmento | `S` byte azzerati (`S = 0`: nessuna scrittura); `A = 0`, `DPTR = SFB+S`, `R0 = 0`, `R1 = 0` | `A`, `DPTR`, `R0`, `R1`, `PSW.P` | `R2`-`R7`, `B`, `?V0`, `?VB`, `SP`, `EA`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0`, banco | 0 |
| `__INIT_BDATA_I`, `__INIT_DATA_I`, `__INIT_IDATA_I` | nessuno; tabella in `BDATA_ID`/`DATA_ID`/`IDATA_ID` (CODE radice), `S = SFE − SFB` | `S` byte copiati dalla tabella al segmento; `A` = ultimo byte copiato, `R0 = SFB+S`, `R2 = 0`, `DPTR = SFB(tabella)+S` | `A`, `R0`, `R2`, `DPTR`, `PSW.C`, `PSW.P` | `R1`, `R3`-`R7`, `B`, `?V0`, `?VB`, `SP`, `EA`, `PSW.AC`, `PSW.OV`, `PSW.F0`, banco | 0 |
| `__INIT_PDATA_I` | come sopra, con `R0 = LOW(SFB)` e tabella `PDATA_ID` | `S` byte copiati con `MOVX @R0,A`; `A` = ultimo byte copiato, `R0 = LOW(SFB)+S` (mod 256), `R2 = 0`, `DPTR = SFB(tabella)+S` | `A`, `R0`, `R2`, `DPTR`, `PSW.C`, `PSW.P` | `R1`, `R3`-`R7`, `B`, `?V0`, `?VB`, `SP`, `EA`, `PSW.AC`, `PSW.OV`, `PSW.F0`, banco | 0 |
| `__INIT_XDATA_I`, `__INIT_IXDATA_I` | nessuno; tabella in `XDATA_ID`/`IXDATA_ID` (CODE radice) | `S` byte copiati; `A` = ultimo byte, `DPTR = SFB(tabella)+S`, `R2:R3 = SFB(dst)+S`, `R0 = 0`, `R1 = 0`, `R5`/`R6` = byte basso/alto di `DPTR` | `A`, `DPTR`, `R0`, `R1`, `R2`, `R3`, `R5`, `R6`, `PSW.P` | `R4`, `R7`, `B`, `?V0`, `?VB`, `SP`, `EA`, `PSW.C`, `PSW.AC`, `PSW.OV`, `PSW.F0`, banco | 0 |
| `?call_main` | nessuno; `__skip_segment_init` coincide con il suo primo byte | chiama `main` con `MOV DPL,#LOW(main)` / `MOV DPH,#HIGH(main)` / `MOV A,#BYTE3(main)` / `LCALL ?BCALL` e, se `main` ritorna, `exit` allo stesso modo; non ritorna mai | `A`, `DPTR`, `?CBANK` (via `?BCALL`) e quanto usano `main`/`exit` | prima del salto `?BCALL` non tocca `R0`-`R7`, `B`, `PSW` e `?V0`; la routine non ritorna al proprio chiamante | il return address della `LCALL ?BCALL` diventa il contesto di ritorno banked e viene consumato dal `?BRET`: nessun ritorno a `?call_main` |
| `exit`, `?C_EXIT`, `?ROM_MONITOR_NOPS` (stesso indirizzo) | raggiunto da `?call_main` via `?BCALL` o con un salto diretto | ciclo infinito `NOP` / `NOP` / `NOP` / `SJMP exit`; non ritorna e non usa lo stack | — | tutti i registri e i flag (le tre `NOP` e lo `SJMP` non modificano nulla) | 0 |

Note:

- **Avvio e vettore di reset.** Il modulo non contiene il vettore: a `0x0000`
  c'è `LJMP __program_start`, poi `MOV PSW,#(?REGISTER_BANK << 3)`,
  `?RESET_SP` (`MOV SP,#SFB(ISTACK)-1`), `?RESET_XSP` (`?XSP = SFE(XSTACK)`,
  byte basso poi alto), `?RESET_CODE_BANK` e infine `LJMP ?cmain`. Sono in
  `chipcon_cstartup.s51` di Z-Stack (o nel modulo `CSTARTUP` della CLib).
  `?RESET_CODE_BANK` è `MOV ?CBANK,#0` nella CLib IAR e un solo `NOP` in
  Z-Stack: la build libera conta quindi sul fatto che `FMAP` si azzeri al
  reset del CC2530, un'assunzione hardware. Non c'è un entry point esplicito
  del linker: né `-s` né start record; la CPU parte da `0x0000`.
- **`?cmain`.** È una parte di dimensione zero che fa solo
  `REQUIRE ?call_main`: così il percorso di uscita resta nel link anche quando
  nessuna parte di init è referenziata. Il suo indirizzo è l'indirizzo della
  prima parte inclusa che lo segue, cioè esattamente l'ingresso a cui salta
  l'avvio.
- **`__low_level_init_call`.** Sono 9 byte: `LCALL __low_level_init` /
  `CJNE R1,#0,$+6` / `LJMP __skip_segment_init`. `R1` è il `char` restituito da
  `__low_level_init`: zero salta l'intera catena di init, qualunque valore
  diverso da zero la esegue. Il target del `CJNE` è il relativo `$+6` (il byte
  dopo i tre byte della `LJMP`), cioè la prima parte di init inclusa: è questo
  che fa funzionare la catena di parti opzionali quando il linker scarta le
  parti non referenziate. La parte entra nel link solo se un oggetto
  dell'applicazione riferisce `__low_level_init_call`, riferimento che il
  nostro `icc8051` emette per un `__low_level_init` compilato con
  `#pragma location="CSTART"`.
- **Ordine delle inizializzazioni.** Le dodici routine sono, in quest'ordine,
  `BDATA_Z`, `DATA_Z`, `IDATA_Z`, `PDATA_Z`, `XDATA_Z`, `IXDATA_Z`,
  `BDATA_I`, `DATA_I`, `IDATA_I`, `PDATA_I`, `XDATA_I`, `IXDATA_I`:
  l'azzeramento di una classe precede la copia della stessa classe.
- **Classi a 8 bit.** La routine di zero (0x0E byte) esegue `CLR A` /
  `MOV R1,#SFB(seg)` / `MOV R0,#S` / `CJNE R0,#0,loop` / `SJMP end` /
  `loop: MOV @R1,A` (`MOVX @R1,A` per `PDATA_Z`, con `R1 = LOW(SFB)`) /
  `INC R1` / `DJNZ R0,loop`: scrive esattamente `S` byte, salta se `S = 0` e
  richiede `S <= 255`.
- **Classi a 16 bit.** La routine di zero (0x10 byte) esegue `CLR A` /
  `MOV DPTR,#SFB(seg)` / `MOV R0,#LOW(S+1)` / `MOV R1,#HIGH(S+0x100)` /
  `SJMP test` / `loop: MOVX @DPTR,A` / `INC DPTR` / `test: DJNZ R0,loop` /
  `DJNZ R1,loop`: scrive esattamente `S` byte, `S = 0` non scrive nulla.
  L'encoding `LOW(S+1)`/`HIGH(S+0x100)` è essenziale, perché il naive
  `LOW(S)+1` non linka quando il byte basso di `S` vale `0xFF`.
- **Copie.** La copia a 8 bit (0x13 byte) esegue `MOV R0,#SFB(dst)` /
  `MOV DPTR,#SFB(dst_ID)` / `MOV R2,#S` / `CJNE` / `loop: CLR A` /
  `MOVC A,@A+DPTR` / `INC DPTR` / `MOV @R0,A` (`MOVX @R0,A` per `PDATA_I`,
  con `R0 = LOW(SFB)`) / `INC R0` / `DJNZ R2,loop`; la tabella sta in
  `BDATA_ID`/`DATA_ID`/`IDATA_ID`/`PDATA_ID`, in CODE radice. La copia a 16
  bit (0x26 byte) tiene la destinazione in `R2:R3` e la tabella in `DPTR`,
  scambia i due puntatori a ogni byte e usa `R5`/`R6` come risparmio; la
  tabella sta in `XDATA_ID`/`IXDATA_ID`, in CODE radice. Non esiste una routine
  `__INIT_BIT_*`: `BIT_ID` esiste come nome di segmento nel file xcl ma
  nessuno lo consuma.
- **`?call_main` e uscita.** `?call_main` è 0x16 byte e `__skip_segment_init`
  è l'etichetta al suo primo byte. `main` è normalmente banked e ritorna con
  `?BRET`; `exit` non ritorna mai. `?cexit` sono 5 byte (`NOP`/`NOP`/`NOP`/
  `SJMP exit`) con `exit`, `?C_EXIT` e `?ROM_MONITOR_NOPS` allo stesso
  indirizzo: ciclo infinito, nessun uso dello stack, e le tre `NOP` rispettano
  la spaziatura richiesta dal ROM monitor.
- **Dipendenze.** Il sorgente dichiara `EXTERN main`, `EXTERN __low_level_init`
  e `EXTERN ?BCALL`; `?cmain` fa `REQUIRE ?call_main`. `?call_main` passa a
  `?BCALL` i tre byte `LOW`/`HIGH`/`BYTE3` di `main` e di `exit`.
- **Nomi dei segmenti.** `CSTART` deve corrispondere alla riga
  `-P(CODE)CSTART,BANK_RELAYS,RCODE,DIFUNCT,NEAR_CODE=...` di
  `f8w2530.xcl`; i segmenti bersaglio `BDATA_Z`/`BDATA_I`, `DATA_Z`/`DATA_I`,
  `IDATA_Z`/`IDATA_I`, `PDATA_Z`/`PDATA_I`, `XDATA_Z`/`XDATA_I`,
  `IXDATA_Z`/`IXDATA_I` e le tabelle `BDATA_ID`, `DATA_ID`, `IDATA_ID`,
  `PDATA_ID`, `XDATA_ID`, `IXDATA_ID` devono mantenere nome e classe (le
  tabelle in CODE radice, perché `MOVC` non può leggere un segmento di codice
  in banca). `PDATA_Z`/`PDATA_I`, `IXDATA_*` e `PSTACK` non hanno un
  piazzamento in `f8w2530.xcl` e `?PBANK` non è definito nella baseline: una
  build che li usa richiede righe `-Z`/`-P` aggiuntive e una definizione di
  `?PBANK`.
- **Dichiarazioni vuote per `SFB`/`SFE`.** Il nostro `a8051` risolve `SFB`/`SFE`
  solo fra i segmenti dichiarati nel modulo, quindi il modulo dichiara i
  segmenti bersaglio e le tabelle dell'applicazione come 18 parti vuote
  `NOROOT`: non contribuiscono byte e non entrano mai nella catena di caduta.
- **`__INIT_XDATA_Z` e il gruppo 6.** `__INIT_XDATA_Z` è una parte di questo
  modulo, ed è il simbolo di inizializzazione che le librerie TI riferiscono
  (sezione «Stack xdata: allocatori, displacement, push, chiamata indiretta e
  frame»).

### Misura

- **Identità con la CLib.** Ogni parte è byte per byte identica alla
  corrispondente parte della CLib IAR in link di prova equivalenti; le sole
  differenze sono l'operando `LJMP` traslato di `__low_level_init_call` e gli
  operandi di `exit` in `?call_main`. La dimensione totale del modulo
  assemblato è 276 byte, coerente con le dimensioni delle singole parti citate
  sopra (9 byte per `__low_level_init_call`, 0x0E/0x10 per lo zero a 8/16 bit,
  0x13/0x26 per le copie a 8/16 bit, 0x16 per `?call_main`, 5 per `?cexit`).
- **Test A e Test B.** `runtime/tests/runtime/startup_cc2530_test.py` (con
  `startup_cc2530_test.s51` e `startup_cc2530_sim.rs`) costruisce quattro link
  e li confronta. Il Test A isola il modulo, forzando `CSTARTUP` di Z-Stack su
  entrambi i lati con un oggetto iniziale che fa `EXTERN` e `REQUIRE` di
  `?RESET_XSP`; il Test B confronta la build libera reale (`CSTARTUP` della
  CLib più `?cmain`/`?cexit` della CLib) contro `CSTARTUP` di Z-Stack più il
  nostro modulo. Entrambi sono PASS: 44 vettori, 176 esecuzioni, sha256
  `a9e89359f488296343a45fcc79717c18a33ac05ae30af2d2ea77def40e006d11` per
  ciascuno dei due test.
- **Copertura.** Classi a 16 bit con `S = 0, 1, 0x00FF, 0x0100, 0x01FF, 0x0200`
  (`0x01FF` esercita l'encoding `LOW(S+1)`/`HIGH(S+0x100)`);
  `PDATA_Z`/`PDATA_I` con `S = 0, 1, 0x7F, 0xFF` (con `?PBANK=0x93` e
  `?PBANK_NUMBER=0x02`); `IDATA` con `S = 0, 1, 0x7F`; `BDATA`/`DATA` zero con
  `S = 0, 1, 0x40, 0x7E` e copy con `S = 0, 1, 0x40, 0x7D`; le varianti di
  catena «tutte e dodici le parti», «solo `__INIT_XDATA_I`», «solo `?cmain`»,
  «`__low_level_init_call` senza parti di init»; `__low_level_init` che
  ritorna 0, 1 e 0xFF con e senza la parte di chiamata collegata; i banchi di
  registri 0..3; `EA` 0 e 1; `main` che ritorna nel ciclo di uscita e una
  chiamata diretta a `exit`.
- **Cosa non è coperto, e perché.** `DATA`/`IDATA` con `S = 0x7F` o `0xFF` non
  si possono piazzare: un azzeramento o una copia a 8 bit su quel range
  sovrascrive per forza le celle `R0`/`R1` o `R0`/`R2` della routine stessa
  (e `DATA` è di soli 128 byte).
- **Simulatore e divergenza attesa.** Il wrapper del simulatore preimposta
  `FMAP` (SFR `0x9F`) a 0, il valore di reset hardware del CC2530, perché il
  simulatore condiviso lo riporta a 1. Nel Test B l'unica divergenza è il byte
  di codice di `?RESET_CODE_BANK` (`75 9F 00` contro `00`) e nessuno stato
  differisce.
- **Modello indipendente.** Il modello Python è implementato e passa: 176
  controlli (le quattro esecuzioni di ciascuno dei 44 vettori: Test A
  reference e candidato, Test B reference e candidato), 10.534 asserzioni, 0
  discrepanze. Predice lo stato di reset (`SP = SFB(ISTACK) − 1`,
  `?XSP = SFE(XSTACK)`, i bit di banco nel `PSW`, `EA` intatto, `?CBANK = 0`),
  quali parti di init girano per il vettore, i byte attesi esatti di ogni
  segmento bersaglio (zeri per le classi `*_Z`, i byte di tabella per le classi
  `*_I`) con la loro dimensione `S`, i contatori `LOW(S+1)`/`HIGH(S+0x100)`
  compresi `S = 0` e `S = 0x1FF = 511` per le routine candidate, che le tabelle
  `*_ID` restano invariate, che i byte fuori dai segmenti restano al
  precaricamento `0xAA`, lo stato a `main` (`SP` = SP di reset + 3, `?XSP`
  ancora `SFE(XSTACK)`, `?CBANK = 0`, il marcatore scritto da `main`) e il
  ciclo di uscita (byte `00 00 00 80 FB` con `SP` costante: reset + 3 nella
  modalità exit, reset + 5 nella modalità direct-exit).
- **Mutazioni di controllo.** Tre mutazioni sono implementate e tutte rilevate,
  ciascuna con il `FILE NAME` della mappa mutata che punta all'oggetto mutato:
  (a) in `__INIT_XDATA_I` l'`INC DPTR` che segue `MOVX @DPTR,A` sostituito da
  `NOP`, rilevata sul vettore `xdata16_00FF`; (b) in `__low_level_init_call`
  `CJNE R1,#0,$+6` cambiato in `$+3`, rilevata sul vettore `lli_01` — il salto
  è preso quando `R1` è diverso da zero, quindi con `R1 = 0` nessuna delle due
  forme salta e il vettore `lli_00` è byte-identico: la classe di rilevamento è
  quella dei vettori con ritorno diverso da zero; (c) nel ciclo di uscita
  `SJMP exit` sostituito da `RET`, rilevata sul vettore `exit_return`.
- **Campi non predicati.** Il modello non predice l'encoding interno dei
  contatori delle routine di init della CLib IAR (i byte bersaglio sono
  comunque modellati); nei quattro vettori `large_data_max` il banco di
  registri attivo (`0x00`-`0x07`) cade dentro lo slot bersaglio ed è cambiato
  da `main` e `?BCALL` dopo l'avvio; in `large_data_max` `?XSP` e i registri
  virtuali vivono nello spazio SFR `0x88`-`0x9A` e `signature_d` in
  `0xB0`-`0xB3`; nei vettori `large_data` `?VB = 0x20` cade dentro il bersaglio
  `0x08`-`0x47` ed è azzerato dall'init, quindi l'hook low-level è provato
  tramite `?V0`..`?V15`; i flag e i temporanei lasciati dalle routine restano
  coperti solo dal diff.
- **Libreria.** `runtime/build.sh` elenca ora dodici moduli accettati
  (`string.c`, `long_compare.s51`, `long_addsub.s51`, `long_logic.s51`,
  `xload_xstore.s51`, `short_div_shift.s51`, `long_mul_div.s51`,
  `move_long8.s51`, `switch_dispatch.s51`, `banked_cc2530.s51`,
  `xdata_stack.s51`, `startup_cc2530.s51`) e `runtime/lib/clib-pli-blxd.r51` si
  ricostruisce con 12 moduli: un link di prova con
  `-C runtime/lib/clib-pli-blxd.r51` che riferisce i 40 simboli asm degli otto
  moduli assembler precedenti, i 5 simboli banked, i 26 pubblici di
  `xdata_stack` e i 18 di `startup_cc2530` riporta «Errors: none, Warnings:
  none» e risolve tutti gli 89, mentre lo stesso link senza la libreria
  fallisce con esattamente 89 extern non definiti; la mappa non contiene moduli
  IAR (gli unici `FILE NAME` sono l'oggetto della sonda e la libreria) e ogni
  modulo della libreria corrisponde uno-a-uno a un sorgente di `runtime/src`.
- Comando: `python3 runtime/tests/runtime/startup_cc2530_test.py`.
