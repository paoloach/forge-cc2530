# Fixture runtime CC2530 (32 bit, puntatori generici, frame XDATA, parametri)

Firmware minimo (`main.c`) compilato come GenericApp: `--code_model banked
--data_model large --calling_convention xdata_reentrant`, `-On --debug
--no_inline --no_cross_call`, collegato con `f8w2530.xcl`, `chipcon_cstartup.s51`
di TI, `iar_banked_code_support.s51` e la libreria `cl-pli-blxd-1e16x01.r51`.
`?XSTORE_R2345`, `?XSTACK_DISP0_8`, `?BANKED_ENTER_XDATA` sono i moduli reali e
`?XSP` è inizializzato da `?RESET_XSP` (`sfe(XSTACK)` = `0x0401`). Nessuna
periferica. Termina in `callee` con `for(;;)`.

```sh
python3 tools/build_cc2530_runtime_fixture.py /tmp/cc2530-runtime-fixture
```

`build/` contiene l'ultima build programmata (HEX SHA-256
`3b3b944d091bc03d6e7ee94de34bf63740c6c9c8fcdff1b39d65bf550868eb49`, CDB
`ac7841d22963f7fdb05b893b7dbde72aeefaf52eaca3a49071605a04d759fcd4`) e il log
della prova hardware.

Prova (s51 con `--simulate`, hardware senza):

```sh
.venv-mcp/bin/python tools/test_mcp_cc2530_hardware.py --wide --generic --frame --params \
  --program /tmp/cc2530-runtime-fixture/main [--simulate | --library /tmp/libcc2530_probe.so]
```

Programmazione (verificata): `cc-tool -n CC2530 -e -w main.hex -v read`
(copia `.hex` di `main.ihx`), poi lettura intera con `-r` e
`tools/check_cc2530_fixture_flash.py main.hex dump.bin`.

Limiti: l'esecuzione sul chip non prova `interrupt`, interrupt/periferiche né
l'ottimizzazione; scope dei locali solo ai punti sorgente mappati.
