# Assembles chipcon_cstartup.s51 with the IDE's options (-r, -D, -I, several modules, #include)
# with both the original and the Rust assembler, and compares the objects byte for byte.
$root = Split-Path $PSScriptRoot
$orig = "C:\Program Files (x86)\IAR Systems\Embedded Workbench 8.0\8051\bin\a8051.exe"
$src = "C:\Texas Instruments\Z-Stack 3.0.2\Projects\zstack\ZMain\TI2530DB\chipcon_cstartup.s51"
$opts = '"-v0" "-D__CORE__=1" "-D__CODE_MODEL__=2" "-D__DATA_MODEL__=2" "-D__CALLING_CONVENTION__=4" "-D__NUMBER_OF_DPTRS__=1" "-s+" "-M<>" "-r" "-w+" "-IC:\Program Files (x86)\IAR Systems\Embedded Workbench 8.0\8051\SRC\LIB"\'
Remove-Item Env:A8051_DATE -ErrorAction SilentlyContinue
foreach ($d in "ref", "ours") { New-Item -ItemType Directory -Force "$root\tests\startup\$d" | Out-Null }
[IO.File]::WriteAllText("$root\tests\startup\ref\o.xcl", "`"$src`" $opts `"-O$root\tests\startup\ref`"")
[IO.File]::WriteAllText("$root\tests\startup\ours\o.xcl", "`"$src`" $opts `"-O$root\tests\startup\ours`"")
& $orig -f "$root\tests\startup\ref\o.xcl" -S
& "$root\target\debug\a8051.exe" -f "$root\tests\startup\ours\o.xcl" -S
$a = [IO.File]::ReadAllBytes("$root\tests\startup\ref\chipcon_cstartup.r51")
$b = [IO.File]::ReadAllBytes("$root\tests\startup\ours\chipcon_cstartup.r51")
if ([Convert]::ToBase64String($a) -eq [Convert]::ToBase64String($b)) { "startup: identical ($($a.Length) bytes)" } else { "startup: DIFFERENT (ref $($a.Length), ours $($b.Length))" }
