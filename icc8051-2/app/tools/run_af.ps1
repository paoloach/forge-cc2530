# Compile Z-Stack AF.c with the rebuilt compiler, writing into app/ref/mine (the original's
# runs are in app/ref/run1 and app/ref/run2). Usage: powershell -File tools/run_af.ps1
$B = Join-Path $PSScriptRoot '..\ref' | Resolve-Path
$exe = Join-Path $PSScriptRoot '..\target\debug\icc8051.exe' | Resolve-Path
$src = Get-Content -Raw -Encoding Default "$env:LOCALAPPDATA\icctest\EW957A.tmp"
$o = "$B\mine"
New-Item -ItemType Directory -Force "$o\List","$o\Obj" | Out-Null
$t = [regex]::Replace($src, '"-lC" "[^"]*"', { param($m) "`"-lC`" `"$o\List`"" })
$t = [regex]::Replace($t, '"-lA" "[^"]*"', { param($m) "`"-lA`" `"$o\List`"" })
$t = [regex]::Replace($t, '"-o" "[^"]*"', { param($m) "`"-o`" `"$o\Obj`"" })
[IO.File]::WriteAllText("$B\mine.tmp", $t, [Text.Encoding]::GetEncoding(1252))
$p = Start-Process -FilePath $exe -ArgumentList @('--IDE2','-f',"`"$B\mine.tmp`"") -NoNewWindow -Wait -PassThru -RedirectStandardOutput "$B\mine.stdout" -RedirectStandardError "$B\mine.stderr"
"exit = $($p.ExitCode)"
