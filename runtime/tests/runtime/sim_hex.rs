use std::env;
use std::fs;
use std::process;

include!("../../../icc8051-2/app/tools/sim8051.rs");

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    if args.len() != 2 {
        process::exit(2);
    }
    let code = fs::read_to_string(&args[0]).unwrap();
    let xdata = fs::read_to_string(&args[1]).unwrap();
    match run_hex(&code, &xdata) {
        Ok(output) => print!("{}", output),
        Err(error) => {
            eprintln!("{}", error);
            process::exit(1);
        }
    }
}
