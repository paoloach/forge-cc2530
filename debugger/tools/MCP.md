# Server MCP locale per CC2530

`mcp_cc2530.py` espone su stdio una sessione di debug per firmware CC2530 e
tool espliciti di manutenzione flash. Il server non usa debugger esterni (il
supporto `sdcdb` è stato rimosso dal repository). Il normale percorso di debug
**non programma né cancella la flash**: queste operazioni avvengono solo tramite
`program_flash`, `update_firmware`, `write_flash` ed `erase_flash`, descritte sotto
e protette da conferma (tranne il dry-run dell'update). Il server legge
direttamente CDB e HEX e apre uno di questi backend:

- `S51Target`: un processo `s51` su una porta TCP libera;
- `ProbeTarget`: un worker che usa la SmartRF04EB tramite `cc2530_probe.c` e
  `cc2530_probe_io.py`.

I moduli `cc2530_cdb.py`, `cc2530_engine.py` e `cc2530_symbols.py` risolvono
rispettivamente metadati, esecuzione sorgente e accessi simbolici. Sono installati
soltanto i breakpoint richiesti e quelli temporanei necessari a `next`/`finish`,
non un breakpoint per ogni funzione del CDB.

All'apertura hardware vengono confrontati con la flash i soli byte presenti
nell'HEX, non i vuoti. HEX e CDB devono provenire dalla stessa build: il server
ne riporta gli SHA-256 e rifiuta modifiche ai file durante l'avvio, ma l'hash del
CDB non può dimostrare da solo la corrispondenza con il firmware.

## Installazione e configurazione

Da `debugger/`, con Python 3.10+:

```sh
python3 -m venv .venv-mcp
.venv-mcp/bin/pip install -r requirements-mcp.txt
```

Per il simulatore serve `s51`. Per la sonda serve la libreria condivisa:

```sh
cc -std=c11 -Wall -Wextra -Werror -fPIC -shared -O2 \
  -o /tmp/libcc2530_probe.so tools/cc2530_probe.c \
  $(pkg-config --cflags --libs libusb-1.0)
```

### Launcher globale

`tools/cc2530-mcp` automatizza build e avvio con il Python di `.venv-mcp`. Per
renderlo disponibile come comando globale, da `debugger/`:

```sh
mkdir -p "$HOME/.local/bin"
ln -s "$PWD/tools/cc2530-mcp" "$HOME/.local/bin/cc2530-mcp"
# In alternativa: cp "$PWD/tools/cc2530-mcp" "$HOME/.local/bin/cc2530-mcp"
```

Il launcher risolve i symlink. Una copia fuori dal checkout usa il percorso
assoluto del checkout corrente; per usarne uno diverso impostare
`CC2530_MCP_PROJECT`. Quando serve ricompilare verifica `cc`, `pkg-config` e
`libusb-1.0`, quindi aggiorna in modo atomico e sotto lock
`${XDG_CACHE_HOME:-$HOME/.cache}/cc2530-mcp/libcc2530_probe.so`, ma solo se
manca o è più vecchia di `cc2530_probe.c` o `cc2530_probe.h`. Tutti gli
argomenti arrivano al server; `--library` punta alla cache soltanto se non è già
stato passato dal chiamante.

Configurazione MCP equivalente all'esempio hardware successivo, senza libreria
manuale:

```json
{
  "command": "/home/utente/.local/bin/cc2530-mcp",
  "args": [
    "--backend", "hardware",
    "--program", "/tmp/ga-final/GenericApp",
    "--startup-timeout", "600",
    "--timeout", "30"
  ]
}
```

### Sessioni firmware persistenti

Senza `--program`, il server usa un archivio di coppie IHX/CDB identificate da
UUID. Configurazione globale minima:

```json
{
  "command": "/home/utente/.local/bin/cc2530-mcp",
  "args": ["--backend", "simulator"]
}
```

L'archivio predefinito è `~/.local/share/cc2530-mcp/sessions`; `--session-store
/percorso/sessions` lo sostituisce. Ogni record occupa una directory UUID con
`firmware.ihx`, `debug.cdb` e `manifest.json`. I file passati per path o
contenuto vengono **copiati**: spostare o modificare l'originale non cambia la
sessione archiviata.

`create_session` richiede entrambi gli artefatti. Per ciascuno si specifica
esattamente uno fra path e contenuto; è possibile usare un path per l'IHX e il
contenuto per il CDB. Il backend è `simulator` o `hardware`, con default uguale
a quello del server.

Esempio di argomenti da path:

```json
{
  "ihx_path": "/tmp/ga-final/GenericApp.ihx",
  "cdb_path": "/tmp/ga-final/GenericApp.cdb",
  "backend": "hardware"
}
```

Esempio da contenuto (i valori reali devono contenere tutto il testo ASCII dei
file, compresi i newline):

```json
{
  "ihx_content": "<intero contenuto ASCII di GenericApp.ihx>",
  "cdb_content": "<intero contenuto ASCII di GenericApp.cdb>"
}
```

La risposta contiene `session_id` (UUID4), backend, timestamp, dimensioni,
SHA-256 e path gestiti. Gli altri tool di registro sono:

- `get_session(session_id)`: metadati e path del record;
- `list_sessions()`: tutti i record, anche dopo un riavvio del server;
- `update_session_files(session_id, ...)`: sostituisce uno o entrambi gli
  artefatti con gli stessi argomenti path/contenuto della creazione;
- `delete_session(session_id)`: elimina record e copie gestite.

Contenuti e file devono essere ASCII e non superare 16 MiB ciascuno. Creazione e
update validano Intel HEX e CDB; l'update rivalida la coppia risultante e usa
lock, scrittura atomica e rollback. Prima va chiuso qualunque target aperto nel
processo: update e delete vengono altrimenti rifiutati.

Tutti i tool di debug elencati sotto accettano `session_id`. Sequenza tipica:

1. `create_session`, conservando l'UUID restituito;
2. `open_session(session_id=...)`;
3. `set_breakpoint(session_id=..., location="main")` e
   `run(session_id=...)`;
4. operazioni a CPU ferma e `close_session(session_id=...)`.

Resta aperta una sola sessione di debug per processo. Per selezionare un altro
UUID bisogna prima chiudere il target. `open_session` sul backend hardware
verifica l'HEX contro la flash ma non la programma, anche quando l'immagine
arriva dall'archivio; la programmazione richiede l'apposito tool esplicito.

### Compatibilità con `--program`

`--program` resta il percorso base legacy, senza estensione, di `.ihx` e `.cdb`.
Con questa opzione i tool di debug possono omettere `session_id`; senza di essa
l'UUID è obbligatorio. Esempio per un client MCP con backend `s51`:

```json
{
  "command": "/percorso/debugger/.venv-mcp/bin/python",
  "args": [
    "/percorso/debugger/tools/mcp_cc2530.py",
    "--backend", "simulator",
    "--program", "/percorso/fixture/main"
  ]
}
```

Per GenericApp sulla sonda:

```json
{
  "command": "/percorso/debugger/.venv-mcp/bin/python",
  "args": [
    "/percorso/debugger/tools/mcp_cc2530.py",
    "--backend", "hardware",
    "--library", "/tmp/libcc2530_probe.so",
    "--program", "/tmp/ga-final/GenericApp",
    "--startup-timeout", "600",
    "--timeout", "30"
  ]
}
```

Il client deve consentire circa 130 secondi per `open_session` con l'immagine
GenericApp da 220206 byte verificati. Apertura e chiusura hardware resettano il
target. La sonda è protetta da un lock esclusivo cooperativo
(`/tmp/cc2530-mcp-probe.lock`); strumenti esterni non sono vincolati dal lock e
non devono usarla contemporaneamente.

Opzioni principali:

- `--cc-tool`: eseguibile per lettura e programmazione completa, default `cc-tool`;
- `--session-store`: archivio UUID, default `~/.local/share/cc2530-mcp/sessions`;
- `--timeout`: timeout delle esecuzioni, default 30 s, massimo 600 s;
- `--startup-timeout`: default 600 s, massimo 1800 s;
- `--reserve-slots`: slot riservati ai passi, default 1 su hardware e 0 su `s51`;
- `--interrupt-on-timeout`: solo simulatore, ferma la CPU e conserva la sessione;
- `--directory`: accettato per compatibilità ma ignorato, i sorgenti non vengono
  letti o mostrati dal server;
- `--sdcdb`: rimosso e rifiutato con un messaggio esplicito.

## Configurazione di debug dopo il reset

Dopo un reset in debug il CC2530 ha la configurazione `0x26` (SWRU191, tabella
3-2), con `DMA_PAUSE`=1: il firmware lanciato dalla sonda si blocca in attesa
dell'AES e i registri DMA non devono essere acceduti. `reset_debug()` in
`cc2530_probe.c`, usata anche da `open_probe()`, scrive quindi `0x22`
(`WR_CONFIG`: soft power mode e timer sospesi, DMA attivo) e fallisce se
`RD_CONFIG` non restituisce lo stesso valore. Vale per server MCP, console, programmi di verifica e worker flash, la cui scrittura DMA richiede
`DMA_PAUSE`=0. Con la CPU ferma i trasferimenti DMA già armati dal firmware
possono quindi proseguire. Chi usa una libreria compilata a mano (per esempio
`/tmp/libcc2530_probe.so`) deve ricompilarla.

## Strumenti MCP

Sequenza tipica: `open_session`, `set_breakpoint`, `run`, operazioni a CPU ferma,
poi `close_session`.

- Registro firmware: `create_session`, `get_session`, `list_sessions`,
  `update_session_files`, `delete_session`.
- Flash hardware: `read_flash`, `program_flash`, `update_firmware`, `write_flash`,
  `erase_flash`.
- Sessione: `open_session`, `status`, `close_session`, `interrupt`.
- Breakpoint: `set_breakpoint`, `list_breakpoints`, `remove_breakpoint`.
- Esecuzione: `run`, `continue_execution`, `step`, `next`, `finish`,
  `step_instruction`.
- Stato e memoria: `registers`, `read_memory`.
- Simboli: `read_variable`, `read_array`, `read_pointer`, `read_struct`,
  `read_local` e le corrispondenti scritture `write_variable`, `write_array`,
  `write_pointer`, `write_struct_field`, `write_local`.

Le risposte includono contenuto strutturato e un campo `output` sintetizzato dal
server. A CPU ferma riportano, quando disponibili, funzione, file/riga, indirizzo
flash lineare, PC a 16 bit e banco. `bank` è `null` nella finestra comune.

### Programmazione, lettura e scrittura flash

Questi tool richiedono una sessione con `backend="hardware"` e nessun target di
debug aperto. Usano lo stesso lock esclusivo della sonda e il reset finale.
`read_flash`, `program_flash` ed `erase_flash` richiedono `cc-tool`;
`write_flash` e `update_firmware` usano invece la libreria della sonda
ricostruita dal launcher.

`read_flash(address, length, output_path=None)` legge l'intera flash tramite
`cc-tool` e restituisce il range richiesto. Senza `output_path`, fino a 64 KiB
sono restituiti in `data_hex`; per dump più grandi, `output_path` indica un file
locale del server. La risposta include SHA-256 del range e dell'intera flash.
La lettura non cancella né modifica la flash.

`program_flash(confirm=true, preserve_mac=true)` **cancella tutto il chip**,
programma l'IHX associato al `session_id` e verifica con readback. Cancella
quindi anche l'NVM applicativa. Il default preserva il MAC secondario quando
supportato da `cc-tool`; `preserve_mac=false` disabilita questa opzione. Senza
`confirm=true` il tool viene rifiutato prima di aprire la sonda.

```json
{
  "session_id": "UUID-DELLA-SESSIONE",
  "confirm": true,
  "preserve_mac": true
}
```

`update_firmware(confirm=true, dry_run=false)` aggiorna l'IHX della sessione
senza una cancellazione completa. Considera soltanto le pagine da 2 KiB che
contengono byte IHX, fonde quei byte con il contenuto attuale e cancella e
riscrive solo le pagine il cui risultato è diverso. I byte non presenti nell'IHX,
inclusi i gap nelle pagine modificate, e tutte le pagine fuori dall'immagine
restano invariati. Ogni pagina riscritta viene riletta e verificata.

Con `dry_run=true` esegue solo letture e confronto, senza richiedere `confirm`:
restituisce `pages_scanned`, `pages_would_update`, `pages_unchanged` e
`bytes_changed`; `pages_updated` resta vuoto. Senza dry-run serve
`confirm=true` e il risultato usa `pages_updated`. La risposta include anche
numero di byte e SHA-256 del file IHX.

```json
{
  "session_id": "UUID-DELLA-SESSIONE",
  "dry_run": true
}
```

```json
{
  "session_id": "UUID-DELLA-SESSIONE",
  "confirm": true,
  "dry_run": false
}
```

Questo non equivale a una programmazione da chip vuoto: se il nuovo firmware è
più piccolo o sposta sezioni, le pagine non più referenziate non vengono
ripulite. L'NVM viene preservata soltanto se non condivide una pagina che deve
essere aggiornata. Come `write_flash`, l'update rifiuta immagini che
indirizzano gli ultimi 24 byte protetti.

`erase_flash(confirm=true)` **cancella tutta la flash**, inclusi NVM, firmware e
MAC secondario, poi la rilegge interamente e verifica che tutti i 262144 byte
siano `0xff`. Senza conferma non apre la sonda. La risposta include
`erased=true`, `verified=true` e l'hash del dump verificato.

```json
{
  "session_id": "UUID-DELLA-SESSIONE",
  "confirm": true
}
```

`write_flash(address, data_hex, confirm=true, expected_sha256=None)` modifica un
byte o un intervallo arbitrario. Per ogni pagina da 2 KiB interessata legge il
contenuto originale, applica il patch, cancella **solo quella pagina**, la
riscrive tramite DMA e la rilegge per verifica. Le altre pagine non vengono
riscritte. Se i byte sono già uguali, la pagina non viene cancellata.

Esempio per scrivere un byte `0xa5` all'indirizzo `0x1000`:

```json
{
  "session_id": "UUID-DELLA-SESSIONE",
  "address": 4096,
  "data_hex": "a5",
  "confirm": true
}
```

`expected_sha256` può contenere l'hash restituito da una precedente `read_flash`
sullo stesso range: se il contenuto attuale non coincide, nessuna pagina viene
cancellata. Gli ultimi 24 byte della flash — 8 per il MAC secondario e 16 per
i lock — sono rifiutati da questo tool. Un errore USB o di verifica durante la
riscrittura può lasciare la pagina corrente parziale; ogni modifica consuma un
ciclo di cancellazione della pagina. L'IHX archiviato non viene aggiornato: dopo
un patch, `open_session` può quindi rifiutare giustamente la verifica firmware.

### Breakpoint ed esecuzione

`set_breakpoint(location=...)` accetta un nome di funzione oppure `file.c:riga`;
`module` distingue funzioni statiche omonime. Per le funzioni il default
`at="body"` usa la prima riga mappata dopo il prologo, `at="entry"` l'ingresso.
Una riga senza codice passa alla successiva con `moved=true`, salvo
`on_missing="error"`. Se una riga ha più indirizzi, `choose` deve selezionare
`lowest`, `highest`, `first`, `last`, `all` o un indirizzo; il default `unique`
rifiuta l'ambiguità.

Su CC2530 ci sono quattro slot hardware condivisi. Con il default restano tre
breakpoint utente; un quarto è disponibile per i breakpoint temporanei. Il
quarto breakpoint utente con uno slot riservato viene rifiutato senza modificare
la sonda. Ripartire da un PC con breakpoint esegue prima un passo per non
ricolpirlo immediatamente.

`step` entra nelle chiamate con metadati, `next` le esegue a piena velocità e
`step_instruction` esegue una sola istruzione. `finish` individua il ritorno dal
frame hardware o XDATA e installa un breakpoint temporaneo condizionato al frame;
può fermarsi a metà riga e non restituisce un valore, perché il CDB non descrive
i tipi di ritorno. Per gli interrupt è disponibile internamente il metodo sulle
uscite CDB, incompleto quando il codice di ritorno è condiviso.

Durante un'esecuzione `status` risponde `running`; gli altri strumenti, tranne
`interrupt`, falliscono subito con `execution in progress; call interrupt first`.
`interrupt` è supportato e verificato solo con
`s51`; su hardware è rifiutato. Senza interruzione, oppure sempre su hardware, il
timeout chiude la sessione e riporta l'esito della pulizia. `close_session`
restituisce `target_reset_confirmed` e `adapter_exit` per il worker sonda.

### Variabili e RAM

Sono accessibili globali pubbliche e `static` di file; `module` risolve le
omonimie. `read_variable` restituisce `value` testuale e `typed_value` numerico o
strutturato. Sono supportati interi signed/unsigned a 8/16/32 bit, array fino a
quattro dimensioni, puntatori a interi e struct di soli campi interi contigui.

- `read_array`: `indices` seleziona un elemento, oppure `start`/`count` una
  sezione linearizzata; gli indici CDB sono controllati.
- `read_pointer`: dereferenzia puntatori DATA, IDATA, XDATA e generici con tag 0
  (XDATA) o 1 (IDATA). Null, CODE (`0x80`), tag sconosciuti e mete fuori RAM sono
  rifiutati. La dimensione dell'oggetto puntato non è nota: `index` e `count`
  controllano i limiti RAM, non quelli dell'oggetto C.
- `read_local`: locali e parametri solo se il CDB ne descrive posizione e
  intervallo PC, in registri virtuali IDATA o frame `?XSP`; per il frame è
  richiesto anche un punto sorgente mappato.
- Le scritture accettano un solo intero o campo/elemento, controllano segno,
  dimensione e intervallo e rileggono sempre la RAM. Se il valore è già presente
  non viene riscritto (`changed=false`); una rilettura diversa è un errore.

Ogni accesso richiede CPU ferma e al massimo 64 byte. La RAM grezza leggibile con
`read_memory` è DATA `0..0x7f`, IDATA `0..0xff` e SRAM XDATA `0..0x1fff`; CODE,
flash, float, SFR e periferiche non sono esposti dagli strumenti simbolici. Le
scritture simboliche non raggiungono mai la flash; per la manutenzione flash
esistono solo i tool espliciti descritti sopra. Resta responsabilità dell'utente scegliere
valori coerenti col firmware, soprattutto attraverso un puntatore.

## Limiti dei metadati e dei backend

Le righe dei moduli ottimizzati sono best-effort: inlining, riordino e outlining
possono renderle approssimate; il codice condiviso dall'outliner e i relay bancati
possono non avere posizione sorgente. Dopo `finish` il chiamante può quindi
comparire alla successiva riga mappata. Locali e parametri restano disponibili
soprattutto nelle funzioni non ottimizzate; `const`, statiche di funzione e tipi
non rappresentabili possono mancare o apparire come byte grezzi.

`s51` non simula i banchi oltre 64 KiB e la RAM iniziale non è deterministica.
Su hardware `ProbeTarget` scrive solo IDATA e SRAM XDATA. L'arresto asincrono con
HALT non è esposto da MCP perché non è stato validato come percorso affidabile.
SIGTERM chiude i gruppi di processo; SIGKILL del server può lasciare `s51` orfano.
Firmware con interrupt e periferiche reali, banking oltre il banco 6 ed esecuzioni
concorrenti di più client non sono coperti dalle prove.

## Test offline

Eseguire i test uno alla volta, senza altre sessioni sulla sonda. I test `s51`
usano porte libere. Servono le variabili `ICC8051`, `ICC8051_A8051`, `XLINK` (o
`TOOLS_DIR`; di default i binari `release` del repository) e `ZSTACK_ROOT` (Z-Stack
3.0.2): senza, le prove che ne hanno bisogno risultano saltate.

```sh
.venv-mcp/bin/python tools/test_cc2530_flash.py
.venv-mcp/bin/python tools/test_cc2530_session_store.py
.venv-mcp/bin/python tools/test_cc2530_mcp_launcher.py
.venv-mcp/bin/python tools/test_cc2530_probe_io.py
.venv-mcp/bin/python tools/test_cc2530_cdb.py
.venv-mcp/bin/python tools/test_cc2530_target.py
.venv-mcp/bin/python tools/test_cc2530_engine.py
.venv-mcp/bin/python tools/test_cc2530_symbols.py
.venv-mcp/bin/python tools/test_mcp_cc2530_engine.py
.venv-mcp/bin/python tools/test_mcp_cc2530_failures.py
.venv-mcp/bin/python tools/test_mcp_no_sdcdb.py
```

`test_cc2530_cdb`, `_engine` e `_symbols` compilano GenericApp CoordinatorEB con il
CDB completo dai sorgenti correnti dell'SDK (circa 20 s ciascuno), oppure usano la
build indicata da `GENERICAPP_FULL_BUILD`. Indirizzi e intervalli attesi sono
ricavati da mappa, CDB e sorgenti, non da un'immagine fissata.

Test C della libreria sonda con libusb simulata (nessun accesso USB) e della
traduzione degli indirizzi:

```sh
for t in test_cc2530_debug_config test_cc2530_ram_write; do
  cc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -g -o /tmp/$t \
    tools/$t.c tools/cc2530_probe.c $(pkg-config --cflags --libs libusb-1.0) && /tmp/$t
done
cc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -g -o /tmp/test_cc2530_address \
  tools/test_cc2530_address.c tools/cc2530_address.c && /tmp/test_cc2530_address
```

Ulteriori regressioni end-to-end con client MCP reale e fixture. Questi script usano
i binari in `{icc8051-2,a8051,xlink}/app/target/release/` e, per i `test_project_cdb_*`,
il venv `debugger/.venv-mcp`:

```sh
python3 tools/build_cc2530_globals_fixture.py /tmp/cc2530-globals-fixture
.venv-mcp/bin/python tools/test_mcp_flash.py /tmp/cc2530-globals-fixture
.venv-mcp/bin/python tools/test_mcp_cc2530.py /tmp/cc2530-globals-fixture
.venv-mcp/bin/python tools/test_mcp_session_registry.py /tmp/cc2530-globals-fixture
.venv-mcp/bin/python tools/test_mcp_cc2530_interrupt.py /tmp/cc2530-globals-fixture
for t in compound frame parameters banked_return globals_only lines header globals; do
  .venv-mcp/bin/python tools/test_project_cdb_$t.py
done
.venv-mcp/bin/python tools/test_project_optimized_cdb.py
.venv-mcp/bin/python tools/test_cc2530_fixture_offline.py
.venv-mcp/bin/python tools/test_icc_debug_sidecar.py
python3 tools/build_cc2530_source_fixture.py /tmp/cc2530-source-fixture
python3 tools/test_cc2530_source_fixture_hw.py /tmp/cc2530-source-fixture --simulate
python3 tools/test_cc2530_registers.py /tmp/cc2530-source-fixture --simulate
python3 tools/test_cc2530_globals_fixture.py /tmp/cc2530-globals-fixture --simulate
python3 tools/build_cc2530_runtime_fixture.py /tmp/cc2530-runtime-fixture
.venv-mcp/bin/python tools/test_mcp_cc2530_hardware.py --simulate \
  --wide --generic --frame --params --program /tmp/cc2530-runtime-fixture/main
```

`test_cc2530_target.py` copre anche `ProbeTarget` con worker e sonda fittizi,
inclusi errori, timeout, slot, cleanup e assenza di API di programmazione.
`test_mcp_no_sdcdb.py` impedisce che il server torni a dipendere da `sdcdb`.

## Verifica hardware con GenericApp, 2026-12-05

Build `CoordinatorEB` con `CDB_SMOKE=ON -DCDB_FULL=ON` in `/tmp/ga-final`:

- HEX/ihx SHA-256 `cbd062914428c1738afc049b307114894da1e07d8a5c794c7cd4483e6763c696`;
- CDB SHA-256 `75bb59f5f50aac61a6b3aebeec0e15a741bbdb2820a372b0dc7a22504c2dc7a8`,
  11327 righe, 685 funzioni, 7948 record di riga in 53 file.

Questi hash sono quelli della build provata allora: una build successiva (altri
sorgenti SDK o altra toolchain) ne produce altri. I test leggono gli indirizzi dal
CDB accanto a `--program`.

Dopo programmazione e verifica esplicita con `cc-tool` (operazione non eseguita
dal server MCP), questi test usano un client MCP reale e non scrivono la flash:

```sh
.venv-mcp/bin/python tools/test_mcp_cc2530_hardware.py \
  --program /tmp/ga-final/GenericApp --globals --compound --writes
.venv-mcp/bin/python tools/test_mcp_cc2530_hardware_steps.py \
  --program /tmp/ga-final/GenericApp --scenario 1
.venv-mcp/bin/python tools/test_mcp_cc2530_hardware_steps.py \
  --program /tmp/ga-final/GenericApp --scenario 2
```

Per lettura e anteprima di aggiornamento non distruttive tramite i tool MCP:

```sh
.venv-mcp/bin/python tools/test_mcp_flash_hardware.py \
  --program /tmp/ga-final/GenericApp --address 0 --length 16 --update-dry-run
```

Il test usa `~/.cache/cc2530-mcp/libcc2530_probe.so`. Il 2026-12-06 la lettura
ha restituito `0209a402025fffffffffffffffffffff` e il dry-run ha esaminato 108
pagine, tutte diverse, con 209728 byte IHX differenti: il contenuto del chip non
coincide con quell'IHX. `pages_updated` era vuoto e non è stata eseguita alcuna
cancellazione o scrittura. Lo smoke test non chiama `program_flash`,
`write_flash`, l'update reale o `erase_flash`. I test con `cc-tool` e worker
fittizi restano in `test_cc2530_flash.py` e `test_mcp_flash.py`.

Il primo test (138 s) verifica 220206 byte, breakpoint e passo in `osalInitTasks`,
registri/IDATA, sei globali, locale `taskID`, array e puntatore `tasksEvents`.
Tutte le scritture RAM sono rilette e ripristinate. Gli scenari successivi (circa
144 s ciascuno, 30 e 27 chiamate) verificano funzioni e righe fuori da
`osalInitTasks`, banchi 1/3/4/5/6, `step`, `next`, `finish`, riga spostata e
rimozione/riuso dei breakpoint. Tutti terminano con exit 0 del worker e reset
normale confermato. Queste prove non verificano di per sé la formazione della
rete Zigbee. Nel test dedicato del 2026-12-06 la formazione BDB è riuscita dopo SW2 simulato tramite il backend,
ma non sono stati dimostrati cattura radio, stato applicativo `DEV_ZB_COORD` o
ripristino NVM dopo reset. La scrittura R0 usata per simulare il tasto non è
esposta come strumento MCP standard.

La fixture `fixtures/cc2530_runtime_smoke` resta disponibile per 32 bit, puntatori
generici, frame e parametri con le opzioni `--wide --generic --frame --params`
del test hardware, oppure con `--simulate` su `s51`. Non va confusa con
GenericApp: richiede il proprio HEX/CDB e, sul chip, una programmazione separata.
