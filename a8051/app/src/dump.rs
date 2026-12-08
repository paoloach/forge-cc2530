//! A small UBROF reader used for testing: prints one line per record.
//! It only knows the record kinds this assembler writes.

pub fn dump(bytes: &[u8]) -> Result<String, String> {
    let mut out = String::new();
    let mut p = 0usize;
    let rd_leb = |p: &mut usize| -> Result<u64, String> {
        let mut v: u64 = 0;
        let mut sh = 0;
        loop {
            let b = *bytes.get(*p).ok_or("eof in number")?;
            *p += 1;
            v |= ((b & 0x7f) as u64) << sh;
            sh += 7;
            if b & 0x80 == 0 {
                break;
            }
        }
        Ok(v)
    };
    let take = |p: &mut usize, n: usize| -> Result<Vec<u8>, String> {
        if *p + n > bytes.len() {
            return Err(format!("eof at {:X}", *p));
        }
        let v = bytes[*p..*p + n].to_vec();
        *p += n;
        Ok(v)
    };
    let hex = |v: &[u8]| v.iter().map(|b| format!("{:02X}", b)).collect::<Vec<_>>().join(" ");
    while p < bytes.len() {
        let start = p;
        let tag = bytes[p];
        p += 1;
        let (name, body): (&str, String) = match tag {
            0x52 => ("debug", hex(&take(&mut p, 1)?)),
            0xB9 => {
                let i = take(&mut p, 2)?;
                let l = take(&mut p, 2)?;
                let n = ((l[0] as usize) << 8) | l[1] as usize;
                let s = take(&mut p, n)?;
                let t = take(&mut p, 6)?;
                ("file_ref", format!("{} '{}' {}", hex(&i), String::from_utf8_lossy(&s), hex(&t)))
            }
            0x4E => {
                let n = take(&mut p, 1)?[0] as usize;
                let s = take(&mut p, n)?;
                let f = take(&mut p, 1)?;
                let n2 = take(&mut p, 1)?[0] as usize;
                let v = take(&mut p, n2)?;
                ("macro", format!("'{}' {} '{}'", String::from_utf8_lossy(&s), hex(&f), String::from_utf8_lossy(&v)))
            }
            0xBA => ("new_file", hex(&take(&mut p, 2)?)),
            0x47 => ("src_stat", hex(&take(&mut p, 9)?)),
            0x99 => ("get_byte", hex(&take(&mut p, 4)?)),
            0xC8 => {
                let n = rd_leb(&mut p)?;
                let o = take(&mut p, 4)?;
                let crc = take(&mut p, 2)?;
                ("end_rel1", format!("({:04X}) {} crc {}", n, hex(&o), hex(&crc)))
            }
            0x3D => {
                let o = take(&mut p, 4)?;
                let crc = take(&mut p, 2)?;
                ("end_abs", format!("{} crc {}", hex(&o), hex(&crc)))
            }
            0x00 | 0x01 => {
                let h = take(&mut p, 6)?;
                let n = take(&mut p, 1)?[0] as usize;
                let s = take(&mut p, n)?;
                (if tag == 0 { "beg_lib" } else { "beg_pgm" }, format!("{} '{}'", hex(&h), String::from_utf8_lossy(&s)))
            }
            0xBD => ("version", hex(&take(&mut p, 4)?)),
            0x53 => ("aux", hex(&take(&mut p, 2)?)),
            0x54 => {
                let h = take(&mut p, 2)?;
                let n = take(&mut p, 1)?[0] as usize;
                let s = take(&mut p, n)?;
                ("aux_1", format!("{} '{}'", hex(&h), String::from_utf8_lossy(&s)))
            }
            0xC9 | 0xCD | 0xCE => {
                let l = u32::from_be_bytes(take(&mut p, 4)?.try_into().unwrap()) as usize;
                let nm = match tag {
                    0xC9 => "key_value",
                    0xCD => "scoped_name",
                    _ => "symbol_def2",
                };
                (nm, hex(&take(&mut p, l)?))
            }
            0x4A => ("type", hex(&take(&mut p, 7)?)),
            0x4B => {
                let spa = take(&mut p, 1)?[0];
                let seg = rd_leb(&mut p)?;
                let ty = take(&mut p, 1)?[0];
                let n = take(&mut p, 1)?[0] as usize;
                let s = take(&mut p, n)?;
                ("seg", format!("{:02X} ({:04X}) {:02X} '{}'", spa, seg, ty, String::from_utf8_lossy(&s)))
            }
            0xC5 => {
                let seg = rd_leb(&mut p)?;
                let ty = take(&mut p, 1)?[0];
                let a = take(&mut p, 4)?;
                let n = take(&mut p, 1)?[0] as usize;
                let s = take(&mut p, n)?;
                ("seg_abs", format!("({:04X}) {:02X} {} '{}'", seg, ty, hex(&a), String::from_utf8_lossy(&s)))
            }
            0xB0 => ("sub_def_func", hex(&take(&mut p, 12)?)),
            0xB1 => ("sub_def_xfunc", hex(&take(&mut p, 6)?)),
            0xCB => ("src_call", hex(&take(&mut p, 6)?)),
            0xC4 => ("count", hex(&take(&mut p, 4)?)),
            0xCA => ("sub_def_frame_size", hex(&take(&mut p, 7)?)),
            0xC7 | 0x5D | 0x5E | 0x5F | 0x60 => {
                let n = rd_leb(&mut p)?;
                let o = take(&mut p, 4)?;
                let nm = match tag {
                    0xC7 => "org_rel1",
                    0x5D => "push_ext",
                    0x5E => "push_rel",
                    0x5F => "push_sfb",
                    _ => "push_sfe",
                };
                (nm, format!("({:04X}) {}", n, hex(&o)))
            }
            0xD4 => {
                let l = rd_leb(&mut p)? as usize;
                ("call_frame_info", hex(&take(&mut p, l)?))
            }
            0xDE => ("asm_mode_change", hex(&take(&mut p, 1)?)),
            0x36 => ("abs_8", hex(&take(&mut p, 1)?)),
            0x37 => ("abs_16", hex(&take(&mut p, 2)?)),
            0x38 => ("abs_32", hex(&take(&mut p, 4)?)),
            0x9D => {
                let n = take(&mut p, 1)?[0] as usize;
                let s = take(&mut p, n)?;
                ("stack_error", format!("{:?}", String::from_utf8_lossy(&s)))
            }
            0x73 => ("check", hex(&take(&mut p, 8)?)),
            0x6E => ("lsr", hex(&take(&mut p, 4)?)),
            0x6D => ("lsl", hex(&take(&mut p, 4)?)),
            0x61 => ("push_abs", hex(&take(&mut p, 4)?)),
            0x62 => ("push_pcr", hex(&take(&mut p, 4)?)),
            0x71 => ("load_ind", hex(&take(&mut p, 4)?)),
            0x70 => ("copy", String::new()),
            0x5A => ("pop_8", String::new()),
            0x5B => ("pop_16", String::new()),
            0x5C => ("pop_32", String::new()),
            0xA4 => ("pop_24", String::new()),
            0x9C => ("delete_tos", String::new()),
            0x63 => ("plus", String::new()),
            0x64 => ("minus", String::new()),
            0x65 => ("mul", String::new()),
            0x66 => ("div", String::new()),
            0x67 => ("mod", String::new()),
            0x68 => ("and", String::new()),
            0x69 => ("ior", String::new()),
            0x6A => ("xor", String::new()),
            0x6B => ("neg", String::new()),
            0x6C => ("not", String::new()),
            0x6F => ("swap", String::new()),
            0x91 => ("QUEST", hex(&take(&mut p, 8)?)),
            0x82..=0x90 | 0x92 | 0xAA | 0xAB | 0x99 | 0x9A | 0x9B => {
                let n = [
                    "GT", "UGT", "GE", "UGE", "LT", "ULT", "LE", "ULE", "EQ", "NE", "BNOT", "LTEST", "LAND", "LOR",
                    "LXOR", "QUEST", "QUEST_VAR",
                ];
                let nm = match tag {
                    0xAA => "SHR",
                    0xAB => "SHL",
                    0x99 => "get_byte",
                    0x9A => "LWRD",
                    0x9B => "HWRD",
                    t => n[(t - 0x82) as usize],
                };
                (nm, String::new())
            }
            0x3F => ("end", hex(&take(&mut p, 2)?)),
            0xFF => ("eof", String::new()),
            _ => {
                return Err(format!(
                    "{}unknown tag {:02X} at {:X}: {}",
                    out,
                    tag,
                    start,
                    hex(&bytes[start..(start + 32).min(bytes.len())])
                ))
            }
        };
        out.push_str(&format!("{:06X} {:<20} {}\n", start, name, body));
    }
    Ok(out)
}
