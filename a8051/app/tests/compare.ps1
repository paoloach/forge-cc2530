param([string]$only = "", [switch]$release)
# Assembles every reference source with the Rust assembler and compares with the original's objects.
$src = "C:\Texas Instruments\Z-Stack 3.0.2\Projects\zstack\HomeAutomation\GenericApp\CC2530DB\CoordinatorEB\List_orig"
$root = Split-Path $PSScriptRoot
$exe = if ($release) { "$root\target\release\a8051.exe" } else { "$root\target\debug\a8051.exe" }
$env:A8051_DATE = "29/11/2026"
New-Item -ItemType Directory -Force "$root\tests\out" | Out-Null
$same = 0; $diff = 0; $fail = 0
foreach ($f in Get-ChildItem "$src\*.s51") {
  if ($only -and $f.BaseName -notlike $only) { continue }
  $o = "$root\tests\out\$($f.BaseName).r51"
  Remove-Item $o -ErrorAction SilentlyContinue
  $msg = & $exe $f.FullName -o $o -S 2>&1
  if (-not (Test-Path $o)) { $fail++; "FAIL $($f.BaseName): $($msg | Select -Last 4)"; continue }
  $a = [IO.File]::ReadAllBytes("$root\tests\ref\$($f.BaseName).r51")
  $b = [IO.File]::ReadAllBytes($o)
  $n = [Math]::Min($a.Length, $b.Length); $i = 0
  while ($i -lt $n -and $a[$i] -eq $b[$i]) { $i++ }
  if ($i -eq $n -and $a.Length -eq $b.Length) { $same++ } else { $diff++; "DIFF $($f.BaseName) at 0x{0:X} (ref {1} bytes, ours {2})" -f $i, $a.Length, $b.Length }
}
Remove-Item Env:A8051_DATE -ErrorAction SilentlyContinue
"same=$same diff=$diff fail=$fail"
