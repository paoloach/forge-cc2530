use std::env;
use std::fs;
use std::io::{self, Write};

include!("../../../icc8051-2/app/tools/sim8051.rs");

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    if args.len() != 2 {
        eprintln!("usage: short_div_shift_sim CODE.hex XDATA.hex");
        std::process::exit(2);
    }
    let code = fs::read_to_string(&args[0]).expect("read CODE image");
    let xdata = fs::read_to_string(&args[1]).expect("read XDATA image");
    match run_hex(&code, &xdata) {
        Ok(output) => {
            io::stdout().write_all(output.as_bytes()).expect("write output");
        }
        Err(error) => {
            eprintln!("{}", error);
            std::process::exit(1);
        }
    }
}
