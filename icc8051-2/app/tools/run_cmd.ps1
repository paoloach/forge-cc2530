# Run the rebuilt compiler (or the original with -Orig) on an IDE command file, redirecting the
# list/object outputs into app/ref/<Name>. Usage:
#   powershell -ExecutionPolicy Bypass -File tools/run_cmd.ps1 <command file> <Name> [-Orig]
param([string]$Cmd, [string]$Name, [switch]$Orig)
$B = Join-Path $PSScriptRoot '..\ref' | Resolve-Path
if ($Orig) {
  $bin = 'C:\Program Files (x86)\IAR Systems\Embedded Workbench 8.0\8051\bin'
  # The original is the 16 MB IAR program, whatever name it has now.
  $exe = Get-ChildItem $bin -Filter 'icc8051*.exe' | Where-Object { $_.Length -gt 15MB } | Select-Object -First 1 -ExpandProperty FullName
}
else { $exe = (Join-Path $PSScriptRoot '..\target\debug\icc8051.exe' | Resolve-Path).Path }
$src = Get-Content -Raw -Encoding Default $Cmd
$o = "$B\$Name"
New-Item -ItemType Directory -Force "$o\List","$o\Obj" | Out-Null
$t = [regex]::Replace($src, '"-lC" "[^"]*"', { param($m) "`"-lC`" `"$o\List`"" })
$t = [regex]::Replace($t, '"-lA" "[^"]*"', { param($m) "`"-lA`" `"$o\List`"" })
$t = [regex]::Replace($t, '"-o" "[^"]*"', { param($m) "`"-o`" `"$o\Obj`"" })
[IO.File]::WriteAllText("$B\$Name.tmp", $t, [Text.Encoding]::GetEncoding(1252))
$p = Start-Process -FilePath $exe -ArgumentList @('--IDE2','-f',"`"$B\$Name.tmp`"") -NoNewWindow -Wait -PassThru -RedirectStandardOutput "$B\$Name.stdout" -RedirectStandardError "$B\$Name.stderr"
"exit = $($p.ExitCode)"
