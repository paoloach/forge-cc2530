// Compile every module of the Z-Stack GenericApp CoordinatorEB project with a compiler and add
// up the code sizes it reports. The options come from a command file saved from the IDE.
//
//   zsize COMPILER WORKDIR [LEVEL [list]]   (WORKDIR holds zs_template.xcl and zs_modules.txt in its parent)
//
// Writes WORKDIR/sizes.txt (module, HUGECODE, CODE) and prints the totals.

use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;
use std::{env, fs, path::PathBuf, process::Command};

const TEMPLATE_SOURCE: &str = r"C:\Texas Instruments\Z-Stack 3.0.2\Components\hal\target\CC2530EB\hal_key.c";
const PROJECT: &str = r"C:\Texas Instruments\Z-Stack 3.0.2\Projects\zstack\HomeAutomation\GenericApp\CC2530DB\CoordinatorEB";

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    let (cc, work) = (PathBuf::from(&args[0]), PathBuf::from(&args[1]));
    fs::create_dir_all(&work).unwrap();
    let base = work.parent().unwrap();
    let mut tpl = fs::read_to_string(base.join("zs_template.xcl")).unwrap();
    // No list files: drop `"-lC" "dir"` and `"-lA" "dir"`.
    // With "list" as the fourth argument the assembler listings go to WORKDIR.
    let listing = args.get(3).is_some_and(|a| a == "list");
    if let Some(level) = args.get(2) {
        tpl = tpl.replace("\"-Ohz\"", &format!("\"{}\"", level));
    }
    if listing {
        tpl = tpl.replace(&format!("{}\\List", PROJECT), &work.display().to_string());
    }
    for opt in ["\"-lC\" ", if listing { "\"-lC\" " } else { "\"-lA\" " }] {
        while let Some(i) = tpl.find(opt) {
            let rest = i + opt.len() + 1;
            let end = rest + tpl[rest..].find("\" ").unwrap() + 2;
            tpl.replace_range(i..end, "");
        }
    }
    tpl = tpl.replace(&format!("{}\\Obj", PROJECT), &work.display().to_string());
    let modules: Vec<String> = fs::read_to_string(base.join("zs_modules.txt")).unwrap().lines().filter(|l| l.ends_with(".c")).map(String::from).collect();
    let next = AtomicUsize::new(0);
    let done = Mutex::new(Vec::new());
    std::thread::scope(|sc| {
        for _ in 0..4 {
            sc.spawn(|| loop {
                let i = next.fetch_add(1, Ordering::SeqCst);
                let Some(src) = modules.get(i) else { break };
                let name = PathBuf::from(src).file_stem().unwrap().to_string_lossy().into_owned();
                let cmd = work.join(format!("{}.xcl", name));
                fs::write(&cmd, tpl.replace(TEMPLATE_SOURCE, src)).unwrap();
                // Output to a file, so a compiler that loops can be killed.
                let log = work.join(format!("{}.log", name));
                let file = fs::File::create(&log).unwrap();
                let mut child = Command::new(&cc).arg("-f").arg(&cmd).stdin(std::process::Stdio::null()).stdout(file.try_clone().unwrap()).stderr(file).spawn().expect("compiler");
                let start = std::time::Instant::now();
                let status = loop {
                    if let Some(s) = child.try_wait().unwrap() {
                        break s.code().unwrap_or(9);
                    }
                    if start.elapsed().as_secs() >= 60 {
                        let _ = child.kill();
                        let _ = child.wait();
                        break 99;
                    }
                    std::thread::sleep(std::time::Duration::from_millis(20));
                };
                if start.elapsed().as_secs() >= 5 {
                    println!("SLOW {}: {:.0} s", name, start.elapsed().as_secs_f32());
                }
                let text = String::from_utf8_lossy(&fs::read(&log).unwrap_or_default()).into_owned();
                let (mut huge, mut code) = (0u64, 0u64);
                for l in text.lines() {
                    let Some((n, rest)) = l.split_once(" byte") else { continue };
                    let Ok(n) = n.replace([' ', '\u{a0}'], "").parse::<u64>() else { continue };
                    if rest.contains("of HUGECODE") {
                        huge += n;
                    } else if rest.contains("of CODE ") {
                        code += n;
                    }
                }
                let error = if status >= 2 { Some(text.lines().find(|l| l.contains("rror")).unwrap_or("timeout or crash").to_string()) } else { None };
                done.lock().unwrap().push((name, huge, code, error));
            });
        }
    });
    let mut rows = done.into_inner().unwrap();
    rows.sort();
    let list: String = rows.iter().map(|r| format!("{} {} {}\n", r.0, r.1, r.2)).collect();
    fs::write(work.join("sizes.txt"), list).unwrap();
    let failed: Vec<_> = rows.iter().filter(|r| r.3.is_some()).collect();
    for r in failed.iter().take(5) {
        println!("FAIL {}: {}", r.0, r.3.as_ref().unwrap());
    }
    println!("modules {} failed {} HUGECODE {} CODE {}", rows.len(), failed.len(), rows.iter().map(|r| r.1).sum::<u64>(), rows.iter().map(|r| r.2).sum::<u64>());
}