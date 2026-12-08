/*
 * ioCC2530.h - register definitions for the Texas Instruments CC2530:
 * an 8051-based system-on-chip with a 2.4 GHz IEEE 802.15.4 radio and up to
 * 256 kB of flash.
 *
 * GENERATED FILE - do not edit it by hand.
 * Written by runtime/tools/gen_iocc2530.py from runtime/tools/cc2530_regs.json;
 * regenerate with:  python3 runtime/tools/gen_iocc2530.py
 *
 * Names, addresses and bit positions come from the CC2530 datasheet (SWRU191D)
 * as recorded in the JSON, which also carries the symbol spelling expected by
 * existing CC2530 sources.  The comments are the descriptions stored in the
 * JSON.  Declaration forms are the ones icc8051 accepts; see
 * runtime/tools/io_syntax_notes.md.
 */

#ifndef IOCC2530_H
#define IOCC2530_H

/* XDATA register access: an index into a null __xdata pointer, and
 * a pointer to a register block.  The two shapes generate different
 * instruction sequences and are not interchangeable. */
#define XREG(addr)   ((unsigned char volatile __xdata *) 0)[addr]
#define PXREG(addr)  ((unsigned char volatile __xdata *) (addr))

/* Interrupt vectors: the address the vector table entry points to. */
#define RFERR_VECTOR 0x03  /* interrupt 0 */
#define ADC_VECTOR   0x0B  /* interrupt 1 */
#define URX0_VECTOR  0x13  /* interrupt 2 */
#define URX1_VECTOR  0x1B  /* interrupt 3 */
#define ENC_VECTOR   0x23  /* interrupt 4 */
#define ST_VECTOR    0x2B  /* interrupt 5 */
#define P2INT_VECTOR 0x33  /* interrupt 6 */
#define UTX0_VECTOR  0x3B  /* interrupt 7 */
#define DMA_VECTOR   0x43  /* interrupt 8 */
#define T1_VECTOR    0x4B  /* interrupt 9 */
#define T2_VECTOR    0x53  /* interrupt 10 */
#define T3_VECTOR    0x5B  /* interrupt 11 */
#define T4_VECTOR    0x63  /* interrupt 12 */
#define P0INT_VECTOR 0x6B  /* interrupt 13 */
#define UTX1_VECTOR  0x73  /* interrupt 14 */
#define P1INT_VECTOR 0x7B  /* interrupt 15 */
#define RF_VECTOR    0x83  /* interrupt 16 */
#define WDT_VECTOR   0x8B  /* interrupt 17 */

/* Special function registers, direct addresses 0x80-0xFF. */
__sfr __no_init volatile unsigned char SP        @ 0x81;  /* puntatore di stack */
__sfr __no_init volatile unsigned char DPL0      @ 0x82;  /* puntatore dati 0, byte basso */
__sfr __no_init volatile unsigned char DPH0      @ 0x83;  /* puntatore dati 0, byte alto */
__sfr __no_init volatile unsigned char DPL1      @ 0x84;  /* puntatore dati 1, byte basso */
__sfr __no_init volatile unsigned char DPH1      @ 0x85;  /* puntatore dati 1, byte alto */
__sfr __no_init volatile unsigned char U0CSR     @ 0x86;  /* controllo e stato della USART 0 */
__sfr __no_init volatile unsigned char PCON      @ 0x87;  /* controllo delle modalita' di alimentazione */
__sfr __no_init volatile unsigned char P0IFG     @ 0x89;  /* flag di interrupt della porta 0 */
__sfr __no_init volatile unsigned char P1IFG     @ 0x8A;  /* flag di interrupt della porta 1 */
__sfr __no_init volatile unsigned char P2IFG     @ 0x8B;  /* flag di interrupt della porta 2 */
__sfr __no_init volatile unsigned char PICTL     @ 0x8C;  /* maschera e fronte degli interrupt di porta */
__sfr __no_init volatile unsigned char P1IEN     @ 0x8D;  /* maschera interrupt della porta 1 */
__sfr __no_init volatile unsigned char _SFR8E    @ 0x8E;  /* indirizzo riservato (nome di comodo, non nel datasheet) */
__sfr __no_init volatile unsigned char P0INP     @ 0x8F;  /* modalita' di ingresso della porta 0 */
__sfr __no_init volatile unsigned char RFIRQF1   @ 0x91;  /* flag di interrupt radio, parte alta */
__sfr __no_init volatile unsigned char DPS       @ 0x92;  /* selezione del puntatore dati */
__sfr __no_init volatile unsigned char MPAGE     @ 0x93;  /* pagina di memoria per MOVX @Ri */
__sfr __no_init volatile unsigned char T2CTRL    @ 0x94;  /* controllo del timer 2 */
__sfr __no_init volatile unsigned char ST0       @ 0x95;  /* sleep timer, byte 0 */
__sfr __no_init volatile unsigned char ST1       @ 0x96;  /* sleep timer, byte 1 */
__sfr __no_init volatile unsigned char ST2       @ 0x97;  /* sleep timer, byte 2 */
__sfr __no_init volatile unsigned char _SFR99    @ 0x99;  /* indirizzo riservato (nome di comodo, non nel datasheet) */
__sfr __no_init volatile unsigned char IEN2      @ 0x9A;  /* abilitazione interrupt 2 */
__sfr __no_init volatile unsigned char S1CON     @ 0x9B;  /* flag di interrupt 3 */
__sfr __no_init volatile unsigned char T2CSPCFG  @ 0x9C;  /* nome legacy di T2EVTCFG (non nel datasheet) */
__sfr __no_init volatile unsigned char T2EVTCFG  @ 0x9C;  /* configurazione degli eventi del timer 2 */
__sfr __no_init volatile unsigned char SLEEPSTA  @ 0x9D;  /* stato della modalita' sleep */
__sfr __no_init volatile unsigned char CLKCONSTA @ 0x9E;  /* stato del clock di sistema */
__sfr __no_init volatile unsigned char FMAP      @ 0x9F;  /* mappatura del banco di flash */
__sfr __no_init volatile unsigned char T2IRQF    @ 0xA1;  /* flag di interrupt del timer 2 */
__sfr __no_init volatile unsigned char T2M0      @ 0xA2;  /* registro multiplexato 0 del timer 2 */
__sfr __no_init volatile unsigned char T2M1      @ 0xA3;  /* registro multiplexato 1 del timer 2 */
__sfr __no_init volatile unsigned char T2MOVF0   @ 0xA4;  /* registro di overflow multiplexato 0 del timer 2 */
__sfr __no_init volatile unsigned char T2MOVF1   @ 0xA5;  /* registro di overflow multiplexato 1 del timer 2 */
__sfr __no_init volatile unsigned char T2MOVF2   @ 0xA6;  /* registro di overflow multiplexato 2 del timer 2 */
__sfr __no_init volatile unsigned char T2IRQM    @ 0xA7;  /* maschera interrupt del timer 2 */
__sfr __no_init volatile unsigned char IP0       @ 0xA9;  /* priorita' interrupt 0 */
__sfr __no_init volatile unsigned char _SFRAA    @ 0xAA;  /* indirizzo riservato (nome di comodo, non nel datasheet) */
__sfr __no_init volatile unsigned char P0IEN     @ 0xAB;  /* maschera interrupt della porta 0 */
__sfr __no_init volatile unsigned char P2IEN     @ 0xAC;  /* maschera interrupt della porta 2 */
__sfr __no_init volatile unsigned char STLOAD    @ 0xAD;  /* stato di caricamento dello sleep timer */
__sfr __no_init volatile unsigned char PMUX      @ 0xAE;  /* mux del segnale di power-down */
__sfr __no_init volatile unsigned char T1STAT    @ 0xAF;  /* stato del timer 1 */
__sfr __no_init volatile unsigned char _SFRB0    @ 0xB0;  /* indirizzo riservato (nome di comodo, non nel datasheet) */
__sfr __no_init volatile unsigned char ENCDI     @ 0xB1;  /* dato in ingresso al coprocessore AES */
__sfr __no_init volatile unsigned char ENCDO     @ 0xB2;  /* dato in uscita dal coprocessore AES */
__sfr __no_init volatile unsigned char ENCCS     @ 0xB3;  /* controllo e stato del coprocessore AES */
__sfr __no_init volatile unsigned char ADCCON1   @ 0xB4;  /* controllo ADC 1 */
__sfr __no_init volatile unsigned char ADCCON2   @ 0xB5;  /* controllo ADC 2 */
__sfr __no_init volatile unsigned char ADCCON3   @ 0xB6;  /* controllo ADC 3 */
__sfr __no_init volatile unsigned char _SFRB7    @ 0xB7;  /* indirizzo riservato (nome di comodo, non nel datasheet) */
__sfr __no_init volatile unsigned char IP1       @ 0xB9;  /* priorita' interrupt 1 */
__sfr __no_init volatile unsigned char ADCL      @ 0xBA;  /* dato ADC, byte basso */
__sfr __no_init volatile unsigned char ADCH      @ 0xBB;  /* dato ADC, byte alto */
__sfr __no_init volatile unsigned char RNDL      @ 0xBC;  /* generatore di numeri casuali, byte basso */
__sfr __no_init volatile unsigned char RNDH      @ 0xBD;  /* generatore di numeri casuali, byte alto */
__sfr __no_init volatile unsigned char SLEEPCMD  @ 0xBE;  /* comando della modalita' sleep */
__sfr __no_init volatile unsigned char RFERRF    @ 0xBF;  /* flag di errore della radio */
__sfr __no_init volatile unsigned char U0DBUF    @ 0xC1;  /* buffer dati della USART 0 */
__sfr __no_init volatile unsigned char U0BAUD    @ 0xC2;  /* controllo del baud rate della USART 0 */
__sfr __no_init volatile unsigned char T2MSEL    @ 0xC3;  /* selezione del multiplexer del timer 2 */
__sfr __no_init volatile unsigned char U0UCR     @ 0xC4;  /* controllo UART della USART 0 */
__sfr __no_init volatile unsigned char U0GCR     @ 0xC5;  /* controllo generico della USART 0 */
__sfr __no_init volatile unsigned char CLKCONCMD @ 0xC6;  /* comando del clock di sistema */
__sfr __no_init volatile unsigned char MEMCTR    @ 0xC7;  /* controllo del sistema di memoria */
__sfr __no_init volatile unsigned char _SFRC8    @ 0xC8;  /* indirizzo riservato (nome di comodo, non nel datasheet) */
__sfr __no_init volatile unsigned char WDCTL     @ 0xC9;  /* controllo del watchdog */
__sfr __no_init volatile unsigned char T3CNT     @ 0xCA;  /* contatore del timer 3 */
__sfr __no_init volatile unsigned char T3CTL     @ 0xCB;  /* controllo del timer 3 */
__sfr __no_init volatile unsigned char T3CCTL0   @ 0xCC;  /* controllo del canale 0 del timer 3 */
__sfr __no_init volatile unsigned char T3CC0     @ 0xCD;  /* valore di compare canale 0 del timer 3 */
__sfr __no_init volatile unsigned char T3CCTL1   @ 0xCE;  /* controllo del canale 1 del timer 3 */
__sfr __no_init volatile unsigned char T3CC1     @ 0xCF;  /* valore di compare canale 1 del timer 3 */
__sfr __no_init volatile unsigned char DMAIRQ    @ 0xD1;  /* flag di interrupt DMA */
__sfr __no_init volatile unsigned char DMA1CFGL  @ 0xD2;  /* indirizzo di configurazione DMA canali 1-4, byte basso */
__sfr __no_init volatile unsigned char DMA1CFGH  @ 0xD3;  /* indirizzo di configurazione DMA canali 1-4, byte alto */
__sfr __no_init volatile unsigned char DMA0CFGL  @ 0xD4;  /* indirizzo di configurazione DMA canale 0, byte basso */
__sfr __no_init volatile unsigned char DMA0CFGH  @ 0xD5;  /* indirizzo di configurazione DMA canale 0, byte alto */
__sfr __no_init volatile unsigned char DMAARM    @ 0xD6;  /* armamento dei canali DMA */
__sfr __no_init volatile unsigned char DMAREQ    @ 0xD7;  /* richiesta e stato di avvio DMA */
__sfr __no_init volatile unsigned char RFD       @ 0xD9;  /* dato radio, accesso alle FIFO */
__sfr __no_init volatile unsigned char T1CC0L    @ 0xDA;  /* valore capture/compare canale 0 del timer 1, byte basso */
__sfr __no_init volatile unsigned char T1CC0H    @ 0xDB;  /* valore capture/compare canale 0 del timer 1, byte alto */
__sfr __no_init volatile unsigned char T1CC1L    @ 0xDC;  /* valore capture/compare canale 1 del timer 1, byte basso */
__sfr __no_init volatile unsigned char T1CC1H    @ 0xDD;  /* valore capture/compare canale 1 del timer 1, byte alto */
__sfr __no_init volatile unsigned char T1CC2L    @ 0xDE;  /* valore capture/compare canale 2 del timer 1, byte basso */
__sfr __no_init volatile unsigned char T1CC2H    @ 0xDF;  /* valore capture/compare canale 2 del timer 1, byte alto */
__sfr __no_init volatile unsigned char ACC       @ 0xE0;  /* accumulatore */
__sfr __no_init volatile unsigned char RFST      @ 0xE1;  /* comando strobe della radio */
__sfr __no_init volatile unsigned char T1CNTL    @ 0xE2;  /* contatore del timer 1, byte basso */
__sfr __no_init volatile unsigned char T1CNTH    @ 0xE3;  /* contatore del timer 1, byte alto */
__sfr __no_init volatile unsigned char T1CTL     @ 0xE4;  /* controllo e stato del timer 1 */
__sfr __no_init volatile unsigned char T1CCTL0   @ 0xE5;  /* controllo capture/compare canale 0 del timer 1 */
__sfr __no_init volatile unsigned char T1CCTL1   @ 0xE6;  /* controllo capture/compare canale 1 del timer 1 */
__sfr __no_init volatile unsigned char T1CCTL2   @ 0xE7;  /* controllo capture/compare canale 2 del timer 1 */
__sfr __no_init volatile unsigned char RFIRQF0   @ 0xE9;  /* flag di interrupt radio, parte bassa */
__sfr __no_init volatile unsigned char T4CNT     @ 0xEA;  /* contatore del timer 4 */
__sfr __no_init volatile unsigned char T4CTL     @ 0xEB;  /* controllo del timer 4 */
__sfr __no_init volatile unsigned char T4CCTL0   @ 0xEC;  /* controllo del canale 0 del timer 4 */
__sfr __no_init volatile unsigned char T4CC0     @ 0xED;  /* valore di compare canale 0 del timer 4 */
__sfr __no_init volatile unsigned char T4CCTL1   @ 0xEE;  /* controllo del canale 1 del timer 4 */
__sfr __no_init volatile unsigned char T4CC1     @ 0xEF;  /* valore di compare canale 1 del timer 4 */
__sfr __no_init volatile unsigned char B         @ 0xF0;  /* registro B */
__sfr __no_init volatile unsigned char PERCFG    @ 0xF1;  /* controllo dell'I/O delle periferiche */
__sfr __no_init volatile unsigned char ADCCFG    @ 0xF2;  /* nome legacy di APCFG (non nel datasheet) */
__sfr __no_init volatile unsigned char APCFG     @ 0xF2;  /* configurazione dei pin analogici */
__sfr __no_init volatile unsigned char P0SEL     @ 0xF3;  /* selezione funzione della porta 0 */
__sfr __no_init volatile unsigned char P1SEL     @ 0xF4;  /* selezione funzione della porta 1 */
__sfr __no_init volatile unsigned char P2SEL     @ 0xF5;  /* selezione funzione della porta 2 */
__sfr __no_init volatile unsigned char P1INP     @ 0xF6;  /* modalita' di ingresso della porta 1 */
__sfr __no_init volatile unsigned char P2INP     @ 0xF7;  /* modalita' di ingresso della porta 2 */
__sfr __no_init volatile unsigned char U1DBUF    @ 0xF9;  /* buffer dati della USART 1 */
__sfr __no_init volatile unsigned char U1BAUD    @ 0xFA;  /* controllo del baud rate della USART 1 */
__sfr __no_init volatile unsigned char U1UCR     @ 0xFB;  /* controllo UART della USART 1 */
__sfr __no_init volatile unsigned char U1GCR     @ 0xFC;  /* controllo generico della USART 1 */
__sfr __no_init volatile unsigned char P0DIR     @ 0xFD;  /* direzione della porta 0 */
__sfr __no_init volatile unsigned char P1DIR     @ 0xFE;  /* direzione della porta 1 */
__sfr __no_init volatile unsigned char P2DIR     @ 0xFF;  /* direzione della porta 2 */

/* Bit-addressable SFRs: the byte view comes first so that the
 * assembler symbol of the object is derived from the register
 * name, then one one-bit field per bit, bit 0 first.  Every
 * member is a global identifier, hence the unique names. */
__sfr __no_init volatile union {
  unsigned char P0;
  struct {
    unsigned char P0_0 : 1;
    unsigned char P0_1 : 1;
    unsigned char P0_2 : 1;
    unsigned char P0_3 : 1;
    unsigned char P0_4 : 1;
    unsigned char P0_5 : 1;
    unsigned char P0_6 : 1;
    unsigned char P0_7 : 1;
  };
} @ 0x80;  /* porta 0 */
__sfr __no_init volatile union {
  unsigned char TCON;
  struct {
    unsigned char IT0 : 1;
    unsigned char RFERRIF : 1;
    unsigned char IT1 : 1;
    unsigned char URX0IF : 1;
    unsigned char _TCON4 : 1;
    unsigned char ADCIF : 1;
    unsigned char _TCON6 : 1;
    unsigned char URX1IF : 1;
  };
} @ 0x88;  /* flag di interrupt */
__sfr __no_init volatile union {
  unsigned char P1;
  struct {
    unsigned char P1_0 : 1;
    unsigned char P1_1 : 1;
    unsigned char P1_2 : 1;
    unsigned char P1_3 : 1;
    unsigned char P1_4 : 1;
    unsigned char P1_5 : 1;
    unsigned char P1_6 : 1;
    unsigned char P1_7 : 1;
  };
} @ 0x90;  /* porta 1 */
__sfr __no_init volatile union {
  unsigned char S0CON;
  struct {
    unsigned char ENCIF_0 : 1;
    unsigned char ENCIF_1 : 1;
    unsigned char _S0CON2 : 1;
    unsigned char _S0CON3 : 1;
    unsigned char _S0CON4 : 1;
    unsigned char _S0CON5 : 1;
    unsigned char _S0CON6 : 1;
    unsigned char _S0CON7 : 1;
  };
} @ 0x98;  /* flag di interrupt 2 */
__sfr __no_init volatile union {
  unsigned char P2;
  struct {
    unsigned char P2_0 : 1;
    unsigned char P2_1 : 1;
    unsigned char P2_2 : 1;
    unsigned char P2_3 : 1;
    unsigned char P2_4 : 1;
    unsigned char _P2_5 : 1;
    unsigned char _P2_6 : 1;
    unsigned char _P2_7 : 1;
  };
} @ 0xA0;  /* porta 2 (cinque pin) */
__sfr __no_init volatile union {
  unsigned char IEN0;
  struct {
    unsigned char RFERRIE : 1;
    unsigned char ADCIE : 1;
    unsigned char URX0IE : 1;
    unsigned char URX1IE : 1;
    unsigned char ENCIE : 1;
    unsigned char STIE : 1;
    unsigned char _IEN06 : 1;
    unsigned char EA : 1;
  };
} @ 0xA8;  /* abilitazione interrupt 0 */
__sfr __no_init volatile union {
  unsigned char IEN1;
  struct {
    unsigned char DMAIE : 1;
    unsigned char T1IE : 1;
    unsigned char T2IE : 1;
    unsigned char T3IE : 1;
    unsigned char T4IE : 1;
    unsigned char P0IE : 1;
    unsigned char _IEN16 : 1;
    unsigned char _IEN17 : 1;
  };
} @ 0xB8;  /* abilitazione interrupt 1 */
__sfr __no_init volatile union {
  unsigned char IRCON;
  struct {
    unsigned char DMAIF : 1;
    unsigned char T1IF : 1;
    unsigned char T2IF : 1;
    unsigned char T3IF : 1;
    unsigned char T4IF : 1;
    unsigned char P0IF : 1;
    unsigned char _IRCON6 : 1;
    unsigned char STIF : 1;
  };
} @ 0xC0;  /* flag di interrupt 4 */
__sfr __no_init volatile union {
  unsigned char PSW;
  struct {
    unsigned char P : 1;
    unsigned char F1 : 1;
    unsigned char OV : 1;
    unsigned char RS0 : 1;
    unsigned char RS1 : 1;
    unsigned char F0 : 1;
    unsigned char AC : 1;
    unsigned char CY : 1;
  };
} @ 0xD0;  /* parola di stato del programma */
__sfr __no_init volatile union {
  unsigned char TIMIF;
  struct {
    unsigned char T3OVFIF : 1;
    unsigned char T3CH0IF : 1;
    unsigned char T3CH1IF : 1;
    unsigned char T4OVFIF : 1;
    unsigned char T4CH0IF : 1;
    unsigned char T4CH1IF : 1;
    unsigned char T1OVFIM : 1;
    unsigned char _TIMIF7 : 1;
  };
} @ 0xD8;  /* maschera e flag di interrupt dei timer 1/3/4 */
__sfr __no_init volatile union {
  unsigned char IRCON2;
  struct {
    unsigned char P2IF : 1;
    unsigned char UTX0IF : 1;
    unsigned char UTX1IF : 1;
    unsigned char P1IF : 1;
    unsigned char WDTIF : 1;
    unsigned char _IRCON25 : 1;
    unsigned char _IRCON26 : 1;
    unsigned char _IRCON27 : 1;
  };
} @ 0xE8;  /* flag di interrupt 5 */
__sfr __no_init volatile union {
  unsigned char U1CSR;
  struct {
    unsigned char U1ACTIVE : 1;
    unsigned char U1TX_BYTE : 1;
    unsigned char U1RX_BYTE : 1;
    unsigned char U1ERR : 1;
    unsigned char U1FE : 1;
    unsigned char U1SLAVE : 1;
    unsigned char U1RE : 1;
    unsigned char U1MODE : 1;
  };
} @ 0xF8;  /* controllo e stato della USART 1 */

/* Registers mapped only in XDATA (0x6000-0x7FFF). */
#define SRCRESMASK0     XREG(0x6160)  /* maschera del risultato del source matching, byte 0 */
#define SRCRESMASK1     XREG(0x6161)  /* maschera del risultato del source matching, byte 1 */
#define SRCRESMASK2     XREG(0x6162)  /* maschera del risultato del source matching, byte 2 */
#define SRCRESINDEX     XREG(0x6163)  /* indice del risultato del source matching */
#define SRCEXTPENDEN0   XREG(0x6164)  /* pending automatico per indirizzi estesi, byte 0 */
#define SRCEXTPENDEN1   XREG(0x6165)  /* pending automatico per indirizzi estesi, byte 1 */
#define SRCEXTPENDEN2   XREG(0x6166)  /* pending automatico per indirizzi estesi, byte 2 */
#define SRCSHORTPENDEN0 XREG(0x6167)  /* pending automatico per indirizzi brevi, byte 0 */
#define SRCSHORTPENDEN1 XREG(0x6168)  /* pending automatico per indirizzi brevi, byte 1 */
#define SRCSHORTPENDEN2 XREG(0x6169)  /* pending automatico per indirizzi brevi, byte 2 */
#define EXT_ADDR0       XREG(0x616A)  /* indirizzo IEEE esteso locale, byte 0 */
#define EXT_ADDR1       XREG(0x616B)  /* indirizzo IEEE esteso locale, byte 1 */
#define EXT_ADDR2       XREG(0x616C)  /* indirizzo IEEE esteso locale, byte 2 */
#define EXT_ADDR3       XREG(0x616D)  /* indirizzo IEEE esteso locale, byte 3 */
#define EXT_ADDR4       XREG(0x616E)  /* indirizzo IEEE esteso locale, byte 4 */
#define EXT_ADDR5       XREG(0x616F)  /* indirizzo IEEE esteso locale, byte 5 */
#define EXT_ADDR6       XREG(0x6170)  /* indirizzo IEEE esteso locale, byte 6 */
#define EXT_ADDR7       XREG(0x6171)  /* indirizzo IEEE esteso locale, byte 7 */
#define PAN_ID0         XREG(0x6172)  /* PAN ID locale, byte 0 */
#define PAN_ID1         XREG(0x6173)  /* PAN ID locale, byte 1 */
#define SHORT_ADDR0     XREG(0x6174)  /* indirizzo breve locale, byte 0 */
#define SHORT_ADDR1     XREG(0x6175)  /* indirizzo breve locale, byte 1 */
#define FRMFILT0        XREG(0x6180)  /* filtraggio dei frame 0 */
#define FRMFILT1        XREG(0x6181)  /* filtraggio dei frame 1 */
#define SRCMATCH        XREG(0x6182)  /* controllo del source address matching */
#define SRCSHORTEN0     XREG(0x6183)  /* abilitazione delle voci con indirizzo breve, byte 0 */
#define SRCSHORTEN1     XREG(0x6184)  /* abilitazione delle voci con indirizzo breve, byte 1 */
#define SRCSHORTEN2     XREG(0x6185)  /* abilitazione delle voci con indirizzo breve, byte 2 */
#define SRCEXTEN0       XREG(0x6186)  /* abilitazione delle voci con indirizzo esteso, byte 0 */
#define SRCEXTEN1       XREG(0x6187)  /* abilitazione delle voci con indirizzo esteso, byte 1 */
#define SRCEXTEN2       XREG(0x6188)  /* abilitazione delle voci con indirizzo esteso, byte 2 */
#define FRMCTRL0        XREG(0x6189)  /* controllo del frame 0 */
#define FRMCTRL1        XREG(0x618A)  /* controllo del frame 1 */
#define RXENABLE        XREG(0x618B)  /* abilitazione del ricevitore */
#define RXMASKSET       XREG(0x618C)  /* imposta la maschera di ricezione */
#define RXMASKCLR       XREG(0x618D)  /* azzera la maschera di ricezione */
#define FREQTUNE        XREG(0x618E)  /* regolazione fine della frequenza */
#define FREQCTRL        XREG(0x618F)  /* controllo della frequenza */
#define TXPOWER         XREG(0x6190)  /* potenza di trasmissione */
#define TXCTRL          XREG(0x6191)  /* controllo del trasmettitore */
#define FSMSTAT0        XREG(0x6192)  /* stato della macchina a stati 0 */
#define FSMSTAT1        XREG(0x6193)  /* stato della macchina a stati 1 */
#define FIFOPCTRL       XREG(0x6194)  /* controllo della soglia FIFOP */
#define FSMCTRL         XREG(0x6195)  /* controllo della macchina a stati */
#define CCACTRL0        XREG(0x6196)  /* controllo del clear channel assessment 0 */
#define CCACTRL1        XREG(0x6197)  /* controllo del clear channel assessment 1 */
#define RSSI            XREG(0x6198)  /* valore di potenza del segnale ricevuto */
#define RSSISTAT        XREG(0x6199)  /* stato della misura RSSI */
#define RXFIRST         XREG(0x619A)  /* primo byte valido della FIFO di ricezione */
#define RXFIFOCNT       XREG(0x619B)  /* byte presenti nella FIFO di ricezione */
#define TXFIFOCNT       XREG(0x619C)  /* byte presenti nella FIFO di trasmissione */
#define RXFIRST_PTR     XREG(0x619D)  /* puntatore al primo byte di ricezione */
#define RXLAST_PTR      XREG(0x619E)  /* puntatore all'ultimo byte di ricezione */
#define RXP1_PTR        XREG(0x619F)  /* puntatore al byte di ricezione P1 */
#define TXFIRST_PTR     XREG(0x61A1)  /* puntatore al primo byte di trasmissione */
#define TXLAST_PTR      XREG(0x61A2)  /* puntatore all'ultimo byte di trasmissione */
#define RFIRQM0         XREG(0x61A3)  /* maschera degli interrupt radio 0 */
#define RFIRQM1         XREG(0x61A4)  /* maschera degli interrupt radio 1 */
#define RFERRM          XREG(0x61A5)  /* maschera degli errori radio */
#define OPAMPMC         XREG(0x61A6)  /* modalita' dell'amplificatore operazionale */
#define RFRND           XREG(0x61A7)  /* numero casuale generato dalla radio */
#define MDMCTRL0        XREG(0x61A8)  /* controllo del modem 0 */
#define MDMCTRL1        XREG(0x61A9)  /* controllo del modem 1 */
#define FREQEST         XREG(0x61AA)  /* stima della frequenza */
#define RXCTRL          XREG(0x61AB)  /* controllo del ricevitore */
#define FSCTRL          XREG(0x61AC)  /* controllo del sintetizzatore */
#define FSCAL0          XREG(0x61AD)  /* calibrazione del sintetizzatore 0 (indirizzo non documentato nel datasheet) */
#define FSCAL1          XREG(0x61AE)  /* calibrazione del sintetizzatore 1 */
#define FSCAL2          XREG(0x61AF)  /* calibrazione del sintetizzatore 2 */
#define FSCAL3          XREG(0x61B0)  /* calibrazione del sintetizzatore 3 */
#define AGCCTRL0        XREG(0x61B1)  /* controllo del guadagno automatico 0 */
#define AGCCTRL1        XREG(0x61B2)  /* controllo del guadagno automatico 1 */
#define AGCCTRL2        XREG(0x61B3)  /* controllo del guadagno automatico 2 */
#define AGCCTRL3        XREG(0x61B4)  /* controllo del guadagno automatico 3 */
#define ADCTEST0        XREG(0x61B5)  /* test del convertitore ADC 0 */
#define ADCTEST1        XREG(0x61B6)  /* test del convertitore ADC 1 */
#define ADCTEST2        XREG(0x61B7)  /* test del convertitore ADC 2 */
#define MDMTEST0        XREG(0x61B8)  /* test del modem 0 */
#define MDMTEST1        XREG(0x61B9)  /* test del modem 1 */
#define DACTEST0        XREG(0x61BA)  /* test del convertitore DAC 0 */
#define DACTEST1        XREG(0x61BB)  /* test del convertitore DAC 1 */
#define DACTEST2        XREG(0x61BC)  /* test del convertitore DAC 2 */
#define ATEST           XREG(0x61BD)  /* test analogico */
#define PTEST0          XREG(0x61BE)  /* test di potenza 0 */
#define PTEST1          XREG(0x61BF)  /* test di potenza 1 */
#define CSPPROG0        XREG(0x61C0)  /* memoria programma del CSP, byte 0 */
#define CSPPROG1        XREG(0x61C1)  /* memoria programma del CSP, byte 1 */
#define CSPPROG2        XREG(0x61C2)  /* memoria programma del CSP, byte 2 */
#define CSPPROG3        XREG(0x61C3)  /* memoria programma del CSP, byte 3 */
#define CSPPROG4        XREG(0x61C4)  /* memoria programma del CSP, byte 4 */
#define CSPPROG5        XREG(0x61C5)  /* memoria programma del CSP, byte 5 */
#define CSPPROG6        XREG(0x61C6)  /* memoria programma del CSP, byte 6 */
#define CSPPROG7        XREG(0x61C7)  /* memoria programma del CSP, byte 7 */
#define CSPPROG8        XREG(0x61C8)  /* memoria programma del CSP, byte 8 */
#define CSPPROG9        XREG(0x61C9)  /* memoria programma del CSP, byte 9 */
#define CSPPROG10       XREG(0x61CA)  /* memoria programma del CSP, byte 10 */
#define CSPPROG11       XREG(0x61CB)  /* memoria programma del CSP, byte 11 */
#define CSPPROG12       XREG(0x61CC)  /* memoria programma del CSP, byte 12 */
#define CSPPROG13       XREG(0x61CD)  /* memoria programma del CSP, byte 13 */
#define CSPPROG14       XREG(0x61CE)  /* memoria programma del CSP, byte 14 */
#define CSPPROG15       XREG(0x61CF)  /* memoria programma del CSP, byte 15 */
#define CSPPROG16       XREG(0x61D0)  /* memoria programma del CSP, byte 16 */
#define CSPPROG17       XREG(0x61D1)  /* memoria programma del CSP, byte 17 */
#define CSPPROG18       XREG(0x61D2)  /* memoria programma del CSP, byte 18 */
#define CSPPROG19       XREG(0x61D3)  /* memoria programma del CSP, byte 19 */
#define CSPPROG20       XREG(0x61D4)  /* memoria programma del CSP, byte 20 */
#define CSPPROG21       XREG(0x61D5)  /* memoria programma del CSP, byte 21 */
#define CSPPROG22       XREG(0x61D6)  /* memoria programma del CSP, byte 22 */
#define CSPPROG23       XREG(0x61D7)  /* memoria programma del CSP, byte 23 */
#define CSPCTRL         XREG(0x61E0)  /* controllo del processore CSP */
#define CSPSTAT         XREG(0x61E1)  /* stato del processore CSP */
#define CSPX            XREG(0x61E2)  /* registro X del processore CSP */
#define CSPY            XREG(0x61E3)  /* registro Y del processore CSP */
#define CSPZ            XREG(0x61E4)  /* registro Z del processore CSP */
#define CSPT            XREG(0x61E5)  /* registro T del processore CSP */
#define RFC_OBS_CTRL0   XREG(0x61EB)  /* controllo dell'osservazione radio 0 */
#define RFC_OBS_CTRL1   XREG(0x61EC)  /* controllo dell'osservazione radio 1 */
#define RFC_OBS_CTRL2   XREG(0x61ED)  /* controllo dell'osservazione radio 2 */
#define TXFILTCFG       XREG(0x61FA)  /* configurazione del filtro di trasmissione */
#define OBSSEL0         XREG(0x6243)  /* selezione dell'uscita di osservazione 0 */
#define OBSSEL1         XREG(0x6244)  /* selezione dell'uscita di osservazione 1 */
#define OBSSEL2         XREG(0x6245)  /* selezione dell'uscita di osservazione 2 */
#define OBSSEL3         XREG(0x6246)  /* selezione dell'uscita di osservazione 3 */
#define OBSSEL4         XREG(0x6247)  /* selezione dell'uscita di osservazione 4 */
#define OBSSEL5         XREG(0x6248)  /* selezione dell'uscita di osservazione 5 */
#define CHVER           XREG(0x6249)  /* versione del chip */
#define CHIPID          XREG(0x624A)  /* identificativo del chip */
#define TR0             XREG(0x624B)  /* registro di test 0 */
#define DBGDATA         XREG(0x6260)  /* dato dell'interfaccia di debug */
#define FCTL            XREG(0x6270)  /* controllo della flash */
#define FADDRL          XREG(0x6271)  /* indirizzo di flash, byte basso */
#define FADDRH          XREG(0x6272)  /* indirizzo di flash, byte alto */
#define FWDATA          XREG(0x6273)  /* dato di scrittura della flash */
#define CHIPINFO0       XREG(0x6276)  /* informazioni sul chip, byte 0 */
#define CHIPINFO1       XREG(0x6277)  /* informazioni sul chip, byte 1 */
#define IRCTL           XREG(0x6281)  /* controllo della generazione di segnali IR */
#define CLD             XREG(0x6290)  /* rilevatore di perdita del clock */
#define XX_T1CCTL0      XREG(0x62A0)  /* mappatura XREG aggiuntiva dell'SFR T1CCTL0 */
#define XX_T1CCTL1      XREG(0x62A1)  /* mappatura XREG aggiuntiva dell'SFR T1CCTL1 */
#define XX_T1CCTL2      XREG(0x62A2)  /* mappatura XREG aggiuntiva dell'SFR T1CCTL2 */
#define T1CCTL3         XREG(0x62A3)  /* controllo capture/compare canale 3 del timer 1 (solo XREG) */
#define XX_T1CCTL3      XREG(0x62A3)  /* alias di T1CCTL3, stesso indirizzo XREG */
#define T1CCTL4         XREG(0x62A4)  /* controllo capture/compare canale 4 del timer 1 (solo XREG) */
#define XX_T1CCTL4      XREG(0x62A4)  /* alias di T1CCTL4, stesso indirizzo XREG */
#define XX_T1CC0L       XREG(0x62A6)  /* mappatura XREG aggiuntiva dell'SFR T1CC0L */
#define XX_T1CC0H       XREG(0x62A7)  /* mappatura XREG aggiuntiva dell'SFR T1CC0H */
#define XX_T1CC1L       XREG(0x62A8)  /* mappatura XREG aggiuntiva dell'SFR T1CC1L */
#define XX_T1CC1H       XREG(0x62A9)  /* mappatura XREG aggiuntiva dell'SFR T1CC1H */
#define XX_T1CC2L       XREG(0x62AA)  /* mappatura XREG aggiuntiva dell'SFR T1CC2L */
#define XX_T1CC2H       XREG(0x62AB)  /* mappatura XREG aggiuntiva dell'SFR T1CC2H */
#define T1CC3L          XREG(0x62AC)  /* valore capture/compare canale 3 del timer 1, byte basso (solo XREG) */
#define XX_T1CC3L       XREG(0x62AC)  /* alias di T1CC3L, stesso indirizzo XREG */
#define T1CC3H          XREG(0x62AD)  /* valore capture/compare canale 3 del timer 1, byte alto (solo XREG) */
#define XX_T1CC3H       XREG(0x62AD)  /* alias di T1CC3H, stesso indirizzo XREG */
#define T1CC4L          XREG(0x62AE)  /* valore capture/compare canale 4 del timer 1, byte basso (solo XREG) */
#define XX_T1CC4L       XREG(0x62AE)  /* alias di T1CC4L, stesso indirizzo XREG */
#define T1CC4H          XREG(0x62AF)  /* valore capture/compare canale 4 del timer 1, byte alto (solo XREG) */
#define XX_T1CC4H       XREG(0x62AF)  /* alias di T1CC4H, stesso indirizzo XREG */
#define STCC            XREG(0x62B0)  /* controllo della cattura dello sleep timer */
#define STCS            XREG(0x62B1)  /* stato della cattura dello sleep timer */
#define STCV0           XREG(0x62B2)  /* valore catturato dallo sleep timer, byte 0 */
#define STCV1           XREG(0x62B3)  /* valore catturato dallo sleep timer, byte 1 */
#define STCV2           XREG(0x62B4)  /* valore catturato dallo sleep timer, byte 2 */
#define OPAMPC          XREG(0x62C0)  /* controllo dell'amplificatore operazionale */
#define OPAMPS          XREG(0x62C1)  /* stato dell'amplificatore operazionale */
#define CMPCTL          XREG(0x62D0)  /* controllo del comparatore analogico */
#define X_P0            XREG(0x7080)  /* mirror in XDATA dell'SFR P0 (sola lettura) */
#define X_U0CSR         XREG(0x7086)  /* mirror in XDATA dell'SFR U0CSR */
#define X_P0IFG         XREG(0x7089)  /* mirror in XDATA dell'SFR P0IFG */
#define X_P1IFG         XREG(0x708A)  /* mirror in XDATA dell'SFR P1IFG */
#define X_P2IFG         XREG(0x708B)  /* mirror in XDATA dell'SFR P2IFG */
#define X_PICTL         XREG(0x708C)  /* mirror in XDATA dell'SFR PICTL */
#define X_P1IEN         XREG(0x708D)  /* mirror in XDATA dell'SFR P1IEN */
#define X_P0INP         XREG(0x708F)  /* mirror in XDATA dell'SFR P0INP */
#define X_P1            XREG(0x7090)  /* mirror in XDATA dell'SFR P1 (sola lettura) */
#define X_RFIRQF1       XREG(0x7091)  /* mirror in XDATA dell'SFR RFIRQF1 */
#define X_MPAGE         XREG(0x7093)  /* mirror in XDATA dell'SFR MPAGE */
#define X_T2CTRL        XREG(0x7094)  /* mirror in XDATA dell'SFR T2CTRL */
#define X_ST0           XREG(0x7095)  /* mirror in XDATA dell'SFR ST0 */
#define X_ST1           XREG(0x7096)  /* mirror in XDATA dell'SFR ST1 */
#define X_ST2           XREG(0x7097)  /* mirror in XDATA dell'SFR ST2 */
#define X_T2CSPCFG      XREG(0x709C)  /* mirror in XDATA dell'SFR T2CSPCFG */
#define X_T2EVTCFG      XREG(0x709C)  /* mirror in XDATA dell'SFR T2EVTCFG */
#define X_SLEEPSTA      XREG(0x709D)  /* mirror in XDATA dell'SFR SLEEPSTA */
#define X_CLKCONSTA     XREG(0x709E)  /* mirror in XDATA dell'SFR CLKCONSTA */
#define X_FMAP          XREG(0x709F)  /* mirror in XDATA dell'SFR FMAP */
#define X_P2            XREG(0x70A0)  /* mirror in XDATA dell'SFR P2 (sola lettura) */
#define X_T2IRQF        XREG(0x70A1)  /* mirror in XDATA dell'SFR T2IRQF */
#define X_T2M0          XREG(0x70A2)  /* mirror in XDATA dell'SFR T2M0 */
#define X_T2M1          XREG(0x70A3)  /* mirror in XDATA dell'SFR T2M1 */
#define X_T2MOVF0       XREG(0x70A4)  /* mirror in XDATA dell'SFR T2MOVF0 */
#define X_T2MOVF1       XREG(0x70A5)  /* mirror in XDATA dell'SFR T2MOVF1 */
#define X_T2MOVF2       XREG(0x70A6)  /* mirror in XDATA dell'SFR T2MOVF2 */
#define X_T2IRQM        XREG(0x70A7)  /* mirror in XDATA dell'SFR T2IRQM */
#define X_P0IEN         XREG(0x70AB)  /* mirror in XDATA dell'SFR P0IEN */
#define X_P2IEN         XREG(0x70AC)  /* mirror in XDATA dell'SFR P2IEN */
#define X_STLOAD        XREG(0x70AD)  /* mirror in XDATA dell'SFR STLOAD */
#define X_PMUX          XREG(0x70AE)  /* mirror in XDATA dell'SFR PMUX */
#define X_T1STAT        XREG(0x70AF)  /* mirror in XDATA dell'SFR T1STAT */
#define X_ENCDI         XREG(0x70B1)  /* mirror in XDATA dell'SFR ENCDI */
#define X_ENCDO         XREG(0x70B2)  /* mirror in XDATA dell'SFR ENCDO */
#define X_ENCCS         XREG(0x70B3)  /* mirror in XDATA dell'SFR ENCCS */
#define X_ADCCON1       XREG(0x70B4)  /* mirror in XDATA dell'SFR ADCCON1 */
#define X_ADCCON2       XREG(0x70B5)  /* mirror in XDATA dell'SFR ADCCON2 */
#define X_ADCCON3       XREG(0x70B6)  /* mirror in XDATA dell'SFR ADCCON3 */
#define X_ADCL          XREG(0x70BA)  /* mirror in XDATA dell'SFR ADCL */
#define X_ADCH          XREG(0x70BB)  /* mirror in XDATA dell'SFR ADCH */
#define X_RNDL          XREG(0x70BC)  /* mirror in XDATA dell'SFR RNDL */
#define X_RNDH          XREG(0x70BD)  /* mirror in XDATA dell'SFR RNDH */
#define X_SLEEPCMD      XREG(0x70BE)  /* mirror in XDATA dell'SFR SLEEPCMD */
#define X_RFERRF        XREG(0x70BF)  /* mirror in XDATA dell'SFR RFERRF */
#define X_U0DBUF        XREG(0x70C1)  /* mirror in XDATA dell'SFR U0DBUF */
#define X_U0BAUD        XREG(0x70C2)  /* mirror in XDATA dell'SFR U0BAUD */
#define X_T2MSEL        XREG(0x70C3)  /* mirror in XDATA dell'SFR T2MSEL */
#define X_U0UCR         XREG(0x70C4)  /* mirror in XDATA dell'SFR U0UCR */
#define X_U0GCR         XREG(0x70C5)  /* mirror in XDATA dell'SFR U0GCR */
#define X_CLKCONCMD     XREG(0x70C6)  /* mirror in XDATA dell'SFR CLKCONCMD */
#define X_MEMCTR        XREG(0x70C7)  /* mirror in XDATA dell'SFR MEMCTR */
#define X_WDCTL         XREG(0x70C9)  /* mirror in XDATA dell'SFR WDCTL */
#define X_T3CNT         XREG(0x70CA)  /* mirror in XDATA dell'SFR T3CNT */
#define X_T3CTL         XREG(0x70CB)  /* mirror in XDATA dell'SFR T3CTL */
#define X_T3CCTL0       XREG(0x70CC)  /* mirror in XDATA dell'SFR T3CCTL0 */
#define X_T3CC0         XREG(0x70CD)  /* mirror in XDATA dell'SFR T3CC0 */
#define X_T3CCTL1       XREG(0x70CE)  /* mirror in XDATA dell'SFR T3CCTL1 */
#define X_T3CC1         XREG(0x70CF)  /* mirror in XDATA dell'SFR T3CC1 */
#define X_DMAIRQ        XREG(0x70D1)  /* mirror in XDATA dell'SFR DMAIRQ */
#define X_DMA1CFGL      XREG(0x70D2)  /* mirror in XDATA dell'SFR DMA1CFGL */
#define X_DMA1CFGH      XREG(0x70D3)  /* mirror in XDATA dell'SFR DMA1CFGH */
#define X_DMA0CFGL      XREG(0x70D4)  /* mirror in XDATA dell'SFR DMA0CFGL */
#define X_DMA0CFGH      XREG(0x70D5)  /* mirror in XDATA dell'SFR DMA0CFGH */
#define X_DMAARM        XREG(0x70D6)  /* mirror in XDATA dell'SFR DMAARM */
#define X_DMAREQ        XREG(0x70D7)  /* mirror in XDATA dell'SFR DMAREQ */
#define X_TIMIF         XREG(0x70D8)  /* mirror in XDATA dell'SFR TIMIF */
#define X_RFD           XREG(0x70D9)  /* mirror in XDATA dell'SFR RFD */
#define X_T1CC0L        XREG(0x70DA)  /* mirror in XDATA dell'SFR T1CC0L */
#define X_T1CC0H        XREG(0x70DB)  /* mirror in XDATA dell'SFR T1CC0H */
#define X_T1CC1L        XREG(0x70DC)  /* mirror in XDATA dell'SFR T1CC1L */
#define X_T1CC1H        XREG(0x70DD)  /* mirror in XDATA dell'SFR T1CC1H */
#define X_T1CC2L        XREG(0x70DE)  /* mirror in XDATA dell'SFR T1CC2L */
#define X_T1CC2H        XREG(0x70DF)  /* mirror in XDATA dell'SFR T1CC2H */
#define X_RFST          XREG(0x70E1)  /* mirror in XDATA dell'SFR RFST */
#define X_T1CNTL        XREG(0x70E2)  /* mirror in XDATA dell'SFR T1CNTL */
#define X_T1CNTH        XREG(0x70E3)  /* mirror in XDATA dell'SFR T1CNTH */
#define X_T1CTL         XREG(0x70E4)  /* mirror in XDATA dell'SFR T1CTL */
#define X_T1CCTL0       XREG(0x70E5)  /* mirror in XDATA dell'SFR T1CCTL0 */
#define X_T1CCTL1       XREG(0x70E6)  /* mirror in XDATA dell'SFR T1CCTL1 */
#define X_T1CCTL2       XREG(0x70E7)  /* mirror in XDATA dell'SFR T1CCTL2 */
#define X_RFIRQF0       XREG(0x70E9)  /* mirror in XDATA dell'SFR RFIRQF0 */
#define X_T4CNT         XREG(0x70EA)  /* mirror in XDATA dell'SFR T4CNT */
#define X_T4CTL         XREG(0x70EB)  /* mirror in XDATA dell'SFR T4CTL */
#define X_T4CCTL0       XREG(0x70EC)  /* mirror in XDATA dell'SFR T4CCTL0 */
#define X_T4CC0         XREG(0x70ED)  /* mirror in XDATA dell'SFR T4CC0 */
#define X_T4CCTL1       XREG(0x70EE)  /* mirror in XDATA dell'SFR T4CCTL1 */
#define X_T4CC1         XREG(0x70EF)  /* mirror in XDATA dell'SFR T4CC1 */
#define X_PERCFG        XREG(0x70F1)  /* mirror in XDATA dell'SFR PERCFG */
#define X_ADCCFG        XREG(0x70F2)  /* mirror in XDATA dell'SFR ADCCFG */
#define X_APCFG         XREG(0x70F2)  /* mirror in XDATA dell'SFR APCFG */
#define X_P0SEL         XREG(0x70F3)  /* mirror in XDATA dell'SFR P0SEL */
#define X_P1SEL         XREG(0x70F4)  /* mirror in XDATA dell'SFR P1SEL */
#define X_P2SEL         XREG(0x70F5)  /* mirror in XDATA dell'SFR P2SEL */
#define X_P1INP         XREG(0x70F6)  /* mirror in XDATA dell'SFR P1INP */
#define X_P2INP         XREG(0x70F7)  /* mirror in XDATA dell'SFR P2INP */
#define X_U1CSR         XREG(0x70F8)  /* mirror in XDATA dell'SFR U1CSR */
#define X_U1DBUF        XREG(0x70F9)  /* mirror in XDATA dell'SFR U1DBUF */
#define X_U1BAUD        XREG(0x70FA)  /* mirror in XDATA dell'SFR U1BAUD */
#define X_U1UCR         XREG(0x70FB)  /* mirror in XDATA dell'SFR U1UCR */
#define X_U1GCR         XREG(0x70FC)  /* mirror in XDATA dell'SFR U1GCR */
#define X_P0DIR         XREG(0x70FD)  /* mirror in XDATA dell'SFR P0DIR */
#define X_P1DIR         XREG(0x70FE)  /* mirror in XDATA dell'SFR P1DIR */
#define X_P2DIR         XREG(0x70FF)  /* mirror in XDATA dell'SFR P2DIR */

/* Pointers to XDATA register blocks. */
#define RFCORE_RAM     PXREG(0x6000)  /* RAM del core radio, 384 byte (0x6000-0x617F) */
#define RXFIFO         PXREG(0x6000)  /* FIFO di ricezione, 128 byte (0x6000-0x607F) */
#define TXFIFO         PXREG(0x6080)  /* FIFO di trasmissione, 128 byte (0x6080-0x60FF) */
#define FRMF_SRCM_RAM  PXREG(0x6100)  /* RAM di filtraggio frame e source matching, 128 byte */
#define SRC_ADDR_TABLE PXREG(0x6100)  /* tabella degli indirizzi sorgente, 96 byte (24 voci brevi x 4) */
#define P_T1CCTL       PXREG(0x62A0)  /* array dei cinque registri T1CCTL (0x62A0-0x62A4) */
#define P_T1CC         PXREG(0x62A6)  /* array dei cinque valori T1CC a 16 bit (0x62A6-0x62AF) */
#define P_INFOPAGE     PXREG(0x7800)  /* pagina di informazioni della flash (0x7800-0x7FFF) */
#define P_XBANK        PXREG(0x8000)  /* finestra del banco di flash selezionabile (0x8000-0xFFFF) */

/* Size in bytes of the blocks behind the pointers above. */
#define FRMF_SRCM_RAM_SZ  128
#define RFCORE_RAM_SZ     384
#define RXFIFO_SZ         128
#define SRC_ADDR_TABLE_SZ 96
#define TXFIFO_SZ         128

/* CPU-internal SFRs with no XDATA mirror.  The addresses are the
 * XDATA image of the SFR page; the names say they must not be used. */
#define _NA_SP     XREG(0x7081)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_DPL0   XREG(0x7082)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_DPH0   XREG(0x7083)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_DPL1   XREG(0x7084)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_DPH1   XREG(0x7085)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_PCON   XREG(0x7087)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_TCON   XREG(0x7088)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_SFR8E  XREG(0x708E)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_DPS    XREG(0x7092)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_S0CON  XREG(0x7098)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_SFR99  XREG(0x7099)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_IEN2   XREG(0x709A)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_S1CON  XREG(0x709B)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_IEN0   XREG(0x70A8)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_IP0    XREG(0x70A9)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_SFRAA  XREG(0x70AA)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_SFRB0  XREG(0x70B0)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_SFRB7  XREG(0x70B7)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_IEN1   XREG(0x70B8)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_IP1    XREG(0x70B9)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_IRCON  XREG(0x70C0)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_SFRC8  XREG(0x70C8)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_PSW    XREG(0x70D0)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_ACC    XREG(0x70E0)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_IRCON2 XREG(0x70E8)  /* SFR interno alla CPU: non mappato in XDATA */
#define _NA_B      XREG(0x70F0)  /* SFR interno alla CPU: non mappato in XDATA */

#endif /* IOCC2530_H */
