use std::env;
use std::fs;
use std::io::{self, Write};

include!("../../../icc8051-2/app/tools/sim8051.rs");

// Differential observation wrapper for the startup test.
//
// The shared simulator starts with FMAP (SFR 0x9F) = 1, but the CC2530 resets
// it to 0.  This wrapper builds the Cpu itself, prefills the whole IDATA and
// XDATA with 0xAA, loads the two images, and then sets FMAP = 0 (and the
// requested initial EA) before the first step.  It runs from PC = 0.
//
// It stops at the address of main (read from the link map and passed in the
// spec file), dumps a snapshot of the requested spaces, and keeps running.
// The program may then stop itself through XDATA 0x7001 (capture mode) or
// enter the five byte exit loop, which the wrapper detects and reports.

struct Range {
    space: u8,
    start: usize,
    len: usize,
    label: String,
}

struct Spec {
    break_at: Option<u16>,
    break2_at: Option<u16>,
    exit: Option<(u16, u16)>,
    ea: bool,
    ranges: Vec<Range>,
    reset_ranges: Vec<Range>,
    final_ranges: Vec<Range>,
}

fn parse_hex(text: &str) -> Result<u16, String> {
    u16::from_str_radix(text.trim_start_matches("0x"), 16)
        .map_err(|_| format!("bad hex value {:?}", text))
}

fn read_spec(path: &str) -> Result<Spec, String> {
    let text = fs::read_to_string(path).map_err(|e| format!("read spec: {}", e))?;
    let mut spec = Spec {
        break_at: None,
        break2_at: None,
        exit: None,
        ea: false,
        ranges: Vec::new(),
        reset_ranges: Vec::new(),
        final_ranges: Vec::new(),
    };
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let fields: Vec<&str> = line.split_whitespace().collect();
        match fields[0] {
            "BREAK" => spec.break_at = Some(parse_hex(fields[1])?),
            "BREAK2" => spec.break2_at = Some(parse_hex(fields[1])?),
            "EXIT" => {
                spec.exit = Some((parse_hex(fields[1])?, parse_hex(fields[2])?));
            }
            "EA" => spec.ea = fields[1] != "0",
            "R" | "RR" | "FR" => {
                if fields.len() != 5 {
                    return Err(format!("bad range line {:?}", line));
                }
                let range = Range {
                    space: fields[1].as_bytes()[0],
                    start: parse_hex(fields[2])? as usize,
                    len: parse_hex(fields[3])? as usize,
                    label: fields[4].to_string(),
                };
                if fields[0] == "R" {
                    spec.ranges.push(range);
                } else if fields[0] == "RR" {
                    spec.reset_ranges.push(range);
                } else {
                    spec.final_ranges.push(range);
                }
            }
            other => return Err(format!("unknown spec directive {:?}", other)),
        }
    }
    Ok(spec)
}

fn append_hex(out: &mut String, bytes: &[u8]) {
    const DIGITS: &[u8; 16] = b"0123456789ABCDEF";
    for &byte in bytes {
        out.push(DIGITS[(byte >> 4) as usize] as char);
        out.push(DIGITS[(byte & 15) as usize] as char);
    }
}

fn snapshot(cpu: &Cpu, ranges: &[Range], tag: &str, out: &mut String) {
    for range in ranges {
        out.push_str(tag);
        out.push(' ');
        out.push(range.space as char);
        out.push(' ');
        out.push_str(&range.label);
        out.push(' ');
        let bytes: &[u8] = match range.space {
            b'R' => &cpu.ram[range.start..range.start + range.len],
            b'S' => &cpu.sfr[range.start..range.start + range.len],
            b'X' => &cpu.x[range.start..range.start + range.len],
            b'C' => &cpu.code[range.start..range.start + range.len],
            other => panic!("unknown space {}", other as char),
        };
        append_hex(out, bytes);
        out.push('\n');
    }
}

fn run(code_text: &str, xdata_text: &str, spec: &Spec) -> Result<String, String> {
    let mut cpu = Cpu {
        code: vec![0; 1 << 21],
        x: vec![0xAA; 65536],
        ram: [0xAA; 256],
        sfr: [0; 256],
        pc: 0,
        out: Vec::new(),
        stop: false,
        irq: 0,
        in_service: false,
    };
    load_hex(code_text, &mut cpu.code);
    load_hex(xdata_text, &mut cpu.x);
    cpu.sfr[SP] = 7;
    cpu.sfr[0x9F] = 0; // CC2530 hardware reset value of FMAP, not the shared sim's 1
    if spec.ea {
        cpu.sfr[0xA8] |= 0x80;
    }

    let limit: u64 = env::var("SIM_STEPS")
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(200_000_000);
    let loop_target: u64 = env::var("SIM_LOOP_STEPS")
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(1000);

    let mut snap = String::new();
    let mut final_snap = String::new();
    let mut snapshot_done = false;
    let mut reset_snapshot_done = false;
    let mut loop_entered = false;
    let mut loop_steps = 0u64;
    let mut loop_min = u16::MAX;
    let mut loop_max = 0u16;
    let mut loop_sp_min = 0xFFu8;
    let mut loop_sp_max = 0u8;

    for step in 0..limit {
        if let Some(break2_at) = spec.break2_at {
            if !reset_snapshot_done && cpu.pc == break2_at {
                let reset_ranges = if spec.reset_ranges.is_empty() {
                    &spec.ranges
                } else {
                    &spec.reset_ranges
                };
                snapshot(&cpu, reset_ranges, "RESET", &mut snap);
                reset_snapshot_done = true;
            }
        }
        if let Some(break_at) = spec.break_at {
            if !snapshot_done && cpu.pc == break_at {
                snapshot(&cpu, &spec.ranges, "SNAP", &mut snap);
                snapshot_done = true;
            }
        } else if !snapshot_done {
            snapshot(&cpu, &spec.ranges, "SNAP", &mut snap);
            snapshot_done = true;
        }

        if let Some((exit_start, exit_len)) = spec.exit {
            if cpu.pc >= exit_start && cpu.pc < exit_start + exit_len {
                loop_entered = true;
                loop_steps += 1;
                loop_min = loop_min.min(cpu.pc);
                loop_max = loop_max.max(cpu.pc);
                loop_sp_min = loop_sp_min.min(cpu.sfr[SP]);
                loop_sp_max = loop_sp_max.max(cpu.sfr[SP]);
                if loop_steps >= loop_target {
                    let final_ranges = if spec.final_ranges.is_empty() {
                        &spec.ranges
                    } else {
                        &spec.final_ranges
                    };
                    snapshot(&cpu, final_ranges, "FINAL", &mut final_snap);
                    let mut status = String::new();
                    status.push_str(&format!(
                        "LOOP steps {} minoff {} maxoff {} spmin {:02X} spmax {:02X}\n",
                        loop_steps,
                        loop_min - exit_start,
                        loop_max - exit_start,
                        loop_sp_min,
                        loop_sp_max
                    ));
                    return Ok(format!("{}{}{}", snap, String::from_utf8_lossy(&cpu.out), final_snap + &status));
                }
            } else if loop_entered {
                return Err(format!(
                    "execution left the exit loop: pc {:04X}, loop {:04X}+{}",
                    cpu.pc, exit_start, exit_len
                ));
            }
        }

        cpu.step().map_err(|e| format!("step {}: {}", step, e))?;
        if cpu.stop {
            if !snapshot_done {
                return Err("program stopped before main was reached".into());
            }
            let final_ranges = if spec.final_ranges.is_empty() {
                &spec.ranges
            } else {
                &spec.final_ranges
            };
            snapshot(&cpu, final_ranges, "FINAL", &mut final_snap);
            return Ok(format!(
                "{}{}{}",
                snap,
                String::from_utf8_lossy(&cpu.out),
                final_snap
            ));
        }
    }
    Err(format!(
        "did not stop within {} steps (pc {:04X}, sp {:02X})",
        limit, cpu.pc, cpu.sfr[SP]
    ))
}

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    if args.len() != 3 {
        eprintln!("usage: startup_cc2530_sim CODE.hex XDATA.hex SPEC");
        std::process::exit(2);
    }
    let code = fs::read_to_string(&args[0]).expect("read CODE image");
    let xdata = fs::read_to_string(&args[1]).expect("read XDATA image");
    let spec = match read_spec(&args[2]) {
        Ok(spec) => spec,
        Err(error) => {
            eprintln!("{}", error);
            std::process::exit(2);
        }
    };
    match run(&code, &xdata, &spec) {
        Ok(output) => {
            io::stdout().write_all(output.as_bytes()).expect("write output");
        }
        Err(error) => {
            eprintln!("{}", error);
            std::process::exit(1);
        }
    }
}
